# Copyright (c) 2025 Mortal004
# All rights reserved.
# This software is provided for non-commercial use only.
# For more information, see the LICENSE file in the root directory of this project.
"""章节测验 / 作业自动答题（V6 识别修复版）

修复点
------
1. 不再依赖固定层数的 `switch_to.frame(self.frame)` + `frame_content`：
   使用 `task.tool.frames.enter_question_document()` 递归下钻，兼容
   studentstudy -> knowledge/cards -> work -> frame_content 的任意层数；
2. 题目选择器从 `[class="singleQuesId"]` 改为 `[class*="singleQuesId"]`，
   兼容第一题带额外 class 的模板（例如 `singleQuesId questionLi`）；
3. 识别前先滚动整页触发懒渲染，再回到顶部等待题目数量稳定，
   避免“只识别到第 2 题 / 第一题丢失”；
4. 题型解析支持 `【单选题】`、`[单选题]`、`(单选题)`、`（单选题）` 以及
   `typename` 属性；题型无法识别时不再错位跳过，而是保留占位并记录日志；
5. 答案解析支持选项字母（A/B/C...）与选项文本两种形式；
6. 所有关键步骤写入结构化运行日志，GUI 可实时查看。
"""
import ast
import os
import random
import re
import time
import traceback

from core.pw_shim import By

from task.tool.common import turn_page, Common
from task.tool.no_secret import DecodeSecret
from task.tool import color
from task.tool.DeepSeekAsk import DeepSeekAsk
from task.tool.send_wx import send_error
from task.tool.frames import (
    QUESTION_SELECTOR,
    enter_question_document,
    find_question_elements,
    has_questions,
    no_implicit_wait,
    reset,
)
from core.run_log import log_event, log_exception, log_action
from core.pause_control import wait_if_paused


def _quiz_pause_log(msg):
    print(color.yellow(msg), flush=True)


# 将阅读理解等「一个 .TiMu 大容器内含 (1)(2)(3) 多个子题」拆成独立子题块。
# 注意：pw_shim 会把脚本包进 () => { ... } 执行，因此必须使用顶层 return。
_SPLIT_SUBQ_JS = r"""
var old = document.querySelectorAll('[data-xt-qitem]');
for (var o = 0; o < old.length; o++) old[o].removeAttribute('data-xt-qitem');
var TYPE_RE = /[【\[（(]\s*(单选题|多选题|判断题)\s*[】\]）)]/;
var all = document.querySelectorAll('div, span, p, a, li');
var headers = [];
for (var i = 0; i < all.length; i++) {
  var el = all[i];
  var t = (el.innerText || '').trim();
  if (t.length > 400 || !TYPE_RE.test(t)) continue;
  var cs = el.querySelectorAll('div, span, p, a, li');
  var childHas = false;
  for (var c = 0; c < cs.length; c++) {
    if (TYPE_RE.test((cs[c].innerText || '').trim())) { childHas = true; break; }
  }
  if (!childHas) headers.push(el);
}
var containers = [];
for (var h = 0; h < headers.length; h++) {
  var node = headers[h];
  var chosen = null;
  for (var up = 0; up < 8 && node; up++) {
    if (node.querySelectorAll('li').length >= 2) { chosen = node; break; }
    node = node.parentElement;
  }
  if (chosen && containers.indexOf(chosen) === -1) containers.push(chosen);
}
containers.sort(function(a, b) {
  var pos = a.compareDocumentPosition(b);
  return (pos & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1;
});
for (var k = 0; k < containers.length; k++) {
  containers[k].setAttribute('data-xt-qitem', String(k));
}
return containers.length;
"""


def _clean_answers(value):
    """把 AI 返回的 '[]'、'无'、None 等无效答案过滤掉。"""
    if isinstance(value, str):
        try:
            value = ast.literal_eval(value)
        except Exception:
            value = [value]
    if isinstance(value, (str, int, float)):
        value = [value]
    result = []
    for item in (value or []):
        t = str(item).strip()
        if not t or t in ("[]", "[ ]", "无", "None", "null", "NoneType"):
            continue
        result.append(item)
    return result


def _short(text, n=60):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:n] + ("…" if len(text) > n else "")


TYPE_PATTERN = re.compile(
    r"[【\[\(（]\s*(单选题|多选题|判断题|填空题|简答题|论述题|名词解释|计算题|连线题|排序题|其他)\s*[】\]\)）]"
)
SUPPORTED_TYPES = {"单选题", "多选题", "判断题", "简答题", "论述题", "填空题", "名词解释"}

_TITLE_SELECTORS = (
    '[class="clearfix font-cxsecret fontLabel"]',
    '[class*="fontLabel"]',
    '[class*="mark_name"]',
    '[class*="question-title"]',
    '[class*="TiMu"]',
    '[class*="Zy_TItle"]',
)


class Answer:
    def __init__(self, driver, test_frame, course_name, api, work_choice,
                 after_finish_question, times=0):
        self.driver = driver
        self.frame = test_frame
        self.decodeSecret = None
        self.questionList0 = []
        self.questions = {}          # index -> 元数据（V6）
        self.no_answer_dit = {}
        self.answer_list = []
        self.course_name = course_name
        self.API_KEY = api
        self.work_choice = work_choice
        self.turn_page = turn_page
        match = re.search(r"(\d+)%", after_finish_question or "")
        if match:
            self.after_finish_question = int(match.group(1)) / 100
        else:
            self.after_finish_question = after_finish_question

        self.ans_rate = 0
        self.all_title_dit = {}
        self.num_option_dit = {}
        self.questionType_list = []
        self.all_title = ""
        self.num_answer_dit = {}
        self.only_title_text = []
        self.reword_time = 0
        self.all_optionWebElementList = []
        self.times = times
        if self.work_choice is not None:
            self.main()

    # ------------------------------------------------------------------ main
    def main(self):
        log_event("INFO", "quiz", f"开始章节测验《{self.course_name}》",
                  course=self.course_name, choice=self.work_choice,
                  after_finish=self.after_finish_question)
        try:
            wait_if_paused(log=_quiz_pause_log)
            if not self.get_title_option():
                log_event("WARN", "quiz", "未识别到题目，结束本次测验",
                          course=self.course_name)
                return
            wait_if_paused(log=_quiz_pause_log)
            # 根据设置选择 DeepSeek AI 答题或随机答题
            if self.work_choice == 'DeepSeek AI':
                self.deepseek_answer()
            else:
                self.random_answer()

            # 搜索答案期间可能发生页面重渲染/窗口切换，答题前重新进入题目文档
            if not self._ensure_question_context():
                log_event("ERROR", "quiz", "答题前无法回到题目文档，跳过本次测验")
                return
            wait_if_paused(log=_quiz_pause_log)
            print(color.green("开始答题"), flush=True)
            log_event("INFO", "quiz", "开始逐题作答",
                      question_count=len(self.questionList0))
            for title_num in sorted(self.num_answer_dit.keys()):
                wait_if_paused(log=_quiz_pause_log)
                if self.finish_title(title_num):
                    self.reword_time += 1
                time.sleep(0.6)
            total = max(1, len(self.questionList0))
            self.ans_rate = self.reword_time / total
            print(f"{self.reword_time} / {len(self.questionList0)}", flush=True)
            log_event("INFO", "quiz", "答题完成",
                      answered=self.reword_time, total=len(self.questionList0),
                      rate=f"{self.ans_rate:.0%}")
            wait_if_paused(log=_quiz_pause_log)
            ok = self.submit()
            if not ok and self.times < 3:
                log_event("WARN", "quiz", f"提交失败，开始第 {self.times + 1} 次重做")
                self.driver.switch_to.default_content()
                Answer(self.driver, self.frame, self.course_name, self.API_KEY,
                       self.work_choice, self.after_finish_question, self.times + 1)
            elif self.times >= 3:
                log_event("ERROR", "quiz", "测试答题失败，已重试3次")
                print(color.red("测试答题失败，已重试3次"), flush=True)
        except Exception as e:
            log_exception("quiz", "章节测验处理异常", e, course=self.course_name)
            raise

    # ------------------------------------------------------- 进入题目 & 解析
    def _ensure_question_context(self):
        """答题前重新进入题目文档并刷新元素句柄。

        搜索答案期间页面可能重渲染（字体解密、懒加载、Vue 重绘），Selenium
        旧的 WebElement 句柄会 stale。这里重新进入一次并换用最新元素。
        """
        info = enter_question_document(self.driver, timeout=6, logger=None)
        if info.get("ok"):
            fresh = self._split_subquestions(find_question_elements(self.driver))
            if fresh:
                if len(fresh) != len(self.questionList0):
                    log_event("WARN", "quiz", "重新进入后题目数量变化",
                              old=len(self.questionList0), new=len(fresh))
                self.questionList0 = fresh
                return True
        try:
            if has_questions(self.driver):
                self.questionList0 = find_question_elements(self.driver)
                return True
        except Exception:
            pass
        log_event("ERROR", "quiz", "重新进入题目文档失败",
                  reason=info.get("reason"), frames=info.get("frames"))
        return False

    def get_title_option(self):
        info = enter_question_document(self.driver, timeout=15)
        if not info.get("ok"):
            log_event("ERROR", "quiz", "无法进入题目文档",
                      reason=info.get("reason"), frames=info.get("frames"),
                      attempts=info.get("attempt"))
            print(color.red(f"未找到测验题目：{info.get('reason')}"), flush=True)
            return False
        log_event("SUCCESS", "quiz", "已进入题目文档",
                  how=info.get("reason"), frames=info.get("frames"),
                  attempt=info.get("attempt"))
        log_action("quiz", "进入题目文档",
                   how=info.get("reason"), frames=info.get("frames"),
                   url=(self.driver.current_url or "")[:200])
        print(color.green(f"已进入题目文档（{info.get('reason')}）"), flush=True)

        # 字体解密（失败不影响继续，只影响乱码题的文本）
        try:
            self.decodeSecret = DecodeSecret(1)
            print(color.yellow("启用字体解密"), flush=True)
            self.decodeSecret.getFontFace(self.driver)
        except Exception as e:
            log_event("WARN", "quiz", "字体解密初始化失败，将使用原始文本", error=str(e))
            self.decodeSecret = None

        questions = self._collect_questions()
        self.questionList0 = questions
        print(color.yellow("当前测试共有{}题".format(len(questions))), flush=True)
        log_event("INFO", "quiz", "题目数量识别完成", count=len(questions),
                  course=self.course_name)
        log_action("quiz", "找到题目容器", count=len(questions),
                   first_selector=QUESTION_SELECTOR,
                   url=(self.driver.current_url or "")[:200])
        for _i, _el in enumerate(questions[:3]):
            try:
                _cls = (_el.get_attribute("class") or "")[:120]
                _id = (_el.get_attribute("id") or "")[:60]
                _text = re.sub(r"\s+", " ", (_el.text or ""))[:120]
            except Exception:
                _cls, _id, _text = "", "", ""
            log_action("quiz", f"题目节点[{_i + 1}]",
                       id=_id, cls=_cls, text=_text)
        if os.environ.get("XT_QUIZ_DUMP") == "1":
            self._dump_quiz_dom(questions)
        # 精简题目结构落盘（每进程最多 3 次，仅几 KB），便于远程排障
        if getattr(Answer, "_brief_dump_count", 0) < 3:
            try:
                Answer._brief_dump_count = getattr(Answer, "_brief_dump_count", 0) + 1
                os.makedirs(os.path.join("logs", "debug"), exist_ok=True)
                stamp = time.strftime("%Y%m%d_%H%M%S")
                bp = os.path.join("logs", "debug", f"{stamp}_题目结构.txt")
                with open(bp, "w", encoding="utf-8", errors="replace") as bf:
                    bf.write(f"URL: {self.driver.current_url}\n识别题目数: {len(questions)}\n\n")
                    for i, el in enumerate(questions):
                        try:
                            bf.write(f"--- 节点{i + 1} tag={el.tag_name} class={el.get_attribute('class')} ---\n")
                            bf.write((el.get_attribute('outerHTML') or '')[:1500] + "\n\n")
                        except Exception as ee:
                            bf.write(f"读取失败: {ee}\n")
            except Exception:
                pass
        if not questions:
            print(color.red("未识别到任何题目，跳过本次测验"), flush=True)
            log_action("quiz", "未找到任何题目容器",
                       selector=QUESTION_SELECTOR,
                       url=(self.driver.current_url or "")[:200])
            return False

        for i, el in enumerate(questions):
            self.title_num = i + 1
            try:
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block:'center'});", el)
                time.sleep(0.1)
                self._parse_question(i, el)
            except Exception as e:
                log_exception("quiz", f"解析第{i + 1}题失败", e,
                              question=i + 1)
                # 保持索引对齐，避免第 2 题被当成第 1 题
                self.questionType_list.append("")
                self.only_title_text.append("")
                self.all_optionWebElementList.append([])
                self.num_option_dit[i] = []
        return True

    def _dump_quiz_dom(self, questions):
        """诊断模式：把题目真实 DOM 写到 logs/debug，便于定位第一题解析失败。"""
        try:
            os.makedirs(os.path.join("logs", "debug"), exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            base = os.path.join("logs", "debug", f"{stamp}_题目诊断")
            with open(base + ".txt", "w", encoding="utf-8", errors="replace") as f:
                f.write(f"URL: {self.driver.current_url}\n")
                f.write(f"题目数: {len(questions)}\n\n")
                for i, el in enumerate(questions):
                    f.write(f"===== 第 {i + 1} 题 =====\n")
                    try:
                        f.write(f"tag: {el.tag_name}\n")
                        f.write(f"id: {el.get_attribute('id')}\n")
                        f.write(f"class: {el.get_attribute('class')}\n")
                        f.write(f"typename: {el.get_attribute('typename')}\n")
                        f.write(f"text: {(el.text or '')[:1000]}\n")
                        f.write(f"html: {(el.get_attribute('outerHTML') or '')[:3000]}\n\n")
                    except Exception as e:
                        f.write(f"读取失败: {e}\n\n")
            try:
                with open(base + ".html", "w", encoding="utf-8", errors="replace") as f:
                    f.write((self.driver.page_source or "")[:2_000_000])
            except Exception:
                pass
            log_action("quiz", "已保存题目诊断文件", path=base + ".*")
        except Exception as e:
            log_exception("quiz", "保存题目诊断失败", e)

    def _split_subquestions(self, fallback_list):
        """用题型标签行切分阅读/材料题组中的子题；拆分数量更多时采用拆分结果。"""
        try:
            n = self.driver.execute_script(_SPLIT_SUBQ_JS)
        except Exception:
            n = 0
        if isinstance(n, int) and n > len(fallback_list):
            sub_list = []
            for i in range(n):
                try:
                    found = self.driver.find_elements(By.CSS_SELECTOR, f'[data-xt-qitem="{i}"]')
                    if found:
                        sub_list.append(found[0])
                except Exception:
                    pass
            if len(sub_list) > len(fallback_list):
                print(color.green(f"已将材料题组拆分为 {len(sub_list)} 个独立子题（原识别 {len(fallback_list)} 个）"), flush=True)
                log_event("INFO", "quiz", "拆分材料题子题",
                          before=len(fallback_list), after=len(sub_list))
                return sub_list
        return fallback_list

    def _collect_questions(self):
        """滚动触发懒加载 -> 回顶部 -> 等数量稳定 -> 返回元素。"""
        with no_implicit_wait(self.driver):
            try:
                first = find_question_elements(self.driver)
            except Exception:
                first = []
            if first:
                try:
                    self.driver.execute_script("""
                        const q = document.querySelector('.singleQuesId, [class*="singleQuesId"], .questionLi, [class*="questionLi"], .TiMu');
                        if (!q) return null;
                        let n = q;
                        while (n && n !== document.body && n !== document.documentElement) {
                            const s = getComputedStyle(n);
                            if ((s.overflowY === 'auto' || s.overflowY === 'scroll') &&
                                n.scrollHeight > n.clientHeight + 30) return n;
                            n = n.parentElement;
                        }
                        return document.scrollingElement || document.body;
                    """)
                    # 逐步滚到底，触发所有懒渲染
                    for frac in (0.25, 0.5, 0.75, 1.0):
                        self.driver.execute_script("""
                            const q = document.querySelector('.singleQuesId, [class*="singleQuesId"], .questionLi, [class*="questionLi"], .TiMu');
                            let n = q;
                            while (n && n !== document.body && n !== document.documentElement) {
                                const s = getComputedStyle(n);
                                if ((s.overflowY === 'auto' || s.overflowY === 'scroll') &&
                                    n.scrollHeight > n.clientHeight + 30) { n.scrollTop = (n.scrollHeight - n.clientHeight) * arguments[0]; return; }
                                n = n.parentElement;
                            }
                            const se = document.scrollingElement || document.body;
                            se.scrollTop = (se.scrollHeight - se.clientHeight) * arguments[0];
                        """, frac)
                        time.sleep(0.25)
                    self.driver.execute_script("""
                        const q = document.querySelector('.singleQuesId, [class*="singleQuesId"], .questionLi, [class*="questionLi"], .TiMu');
                        let n = q;
                        while (n && n !== document.body && n !== document.documentElement) {
                            const s = getComputedStyle(n);
                            if ((s.overflowY === 'auto' || s.overflowY === 'scroll') &&
                                n.scrollHeight > n.clientHeight + 30) { n.scrollTop = 0; return; }
                            n = n.parentElement;
                        }
                        (document.scrollingElement || document.body).scrollTop = 0;
                    """)
                except Exception:
                    pass

            # 等待题目数量稳定（最多 12 秒）
            last = -1
            stable = 0
            deadline = time.time() + 12
            while time.time() < deadline:
                els = find_question_elements(self.driver)
                n = len(els)
                if n and n == last:
                    stable += 1
                    if stable >= 2:
                        break
                else:
                    stable = 0
                last = n
                time.sleep(0.6)
            els = find_question_elements(self.driver)
            if not els:
                # 最后兜底：直接找题目父容器
                for sel in ('.questionLi', '[class*="questionLi"]', '.TiMu',
                            '[class*="TiMu"]', '[id^="question"]', '[data-questionid]'):
                    try:
                        els = self.driver.find_elements(By.CSS_SELECTOR, sel)
                    except Exception:
                        els = []
                    if els:
                        print(color.yellow(f"题目按 {sel} 兜底识别到 {len(els)} 个"), flush=True)
                        log_event("WARN", "quiz", "题目使用兜底选择器识别",
                                  selector=sel, count=len(els))
                        break
            return self._split_subquestions(els)

    def _title_and_options(self, el):
        raw_all = el.text or ""
        title_el = None
        title_sel = ""
        for sel in _TITLE_SELECTORS:
            try:
                candidates = el.find_elements(By.CSS_SELECTOR, sel)
            except Exception:
                candidates = []
            if candidates:
                title_el = candidates[0]
                title_sel = sel
                break
        if title_el is not None:
            try:
                title_raw = title_el.text or raw_all
            except Exception:
                title_raw = raw_all
        else:
            title_raw = raw_all
        if self.decodeSecret is not None:
            try:
                title_raw = self.decodeSecret.decode(title_raw)
            except Exception:
                pass
        title = re.sub(r"\s+", "", title_raw).strip()
        return title, raw_all, title_sel

    def _parse_question(self, i, el):
        title, raw_all, title_sel = self._title_and_options(el)
        m = TYPE_PATTERN.search(title)
        qtype = m.group(1) if m else ""
        if not qtype:
            try:
                qtype = (el.get_attribute("typename") or "").strip()
            except Exception:
                qtype = ""
        if not qtype:
            qtype = self._infer_type(el)
        if not title:
            # 第一题可能尚未完成字体/懒渲染；至少用节点文本兜底，避免整题被丢
            title = re.sub(r"\s+", "", raw_all or "")
            log_action("quiz", f"第 {i + 1} 题标题为空，使用节点文本兜底",
                       text=(raw_all or "")[:160])
        if m:
            title_text = title[m.end():]
        elif "】" in title:
            title_text = title[title.find("】") + 1:]
        elif ")" in title:
            title_text = title[title.find(")") + 1:]
        else:
            title_text = title
        if not title_text:
            title_text = title

        # 去重：同一个题目里可能重复命中多个选择器
        option_els = []
        seen = set()
        try:
            candidates = el.find_elements(By.CSS_SELECTOR, "li")
        except Exception:
            candidates = []
        for opt in candidates:
            try:
                key = opt.id
            except Exception:
                key = id(opt)
            if key in seen:
                continue
            seen.add(key)
            option_els.append(opt)
        if not option_els:
            for sel in ('[class*="answerBg"]', '[class*="option"]', '.answer', 'label'):
                try:
                    option_els = el.find_elements(By.CSS_SELECTOR, sel)
                except Exception:
                    option_els = []
                if option_els:
                    break

        option_texts = []
        for opt in option_els:
            try:
                txt = opt.text or ""
            except Exception:
                txt = ""
            if self.decodeSecret is not None:
                try:
                    txt = self.decodeSecret.decode(txt)
                except Exception:
                    pass
            option_texts.append(re.sub(r"\s+", "", txt))

        if qtype in SUPPORTED_TYPES:
            self.all_title_dit[i] = re.sub(r"\s+", "", raw_all)
            self.num_option_dit[i] = option_texts
            self.all_optionWebElementList.append(option_els)
        else:
            # 关键：仍然 append，保证索引不偏移（旧版这里 continue 会让第2题错位成第1题）
            self.all_optionWebElementList.append(option_els)
            self.num_option_dit[i] = option_texts
            print(color.red(f"第{i + 1}题题型为{qtype or '未知'},无法作答"), flush=True)
            log_event("WARN", "quiz", "不支持的题型，跳过作答但保留题号",
                      question=i + 1, type=qtype or "未知", title=_short(title))
        self.questionType_list.append(qtype)
        self.only_title_text.append(title_text)
        self.questions[i] = {
            "type": qtype,
            "title": title,
            "title_text": title_text,
            "all_text": raw_all,
            "options": option_texts,
            "option_elements": option_els,
            "element": el,
        }
        log_event("DEBUG", "quiz", f"识别第 {i + 1} 题",
                  question=i + 1, type=qtype or "未知",
                  title=_short(title_text, 50), options=len(option_texts))
        try:
            _id = (el.get_attribute("id") or "")[:60]
            _cls = (el.get_attribute("class") or "")[:120]
        except Exception:
            _id, _cls = "", ""
        log_action("quiz", f"解析第 {i + 1} 题",
                   id=_id, cls=_cls, type=qtype or "未知",
                   title_selector=title_sel or "(使用节点文本)",
                   title=_short(title_text, 80),
                   options=len(option_texts),
                   raw=(raw_all or "").replace("\n", " ")[:120])

    def _infer_type(self, el):
        try:
            if el.find_elements(By.CSS_SELECTOR, 'input[type="checkbox"], [class*="checkbox"]'):
                return "多选题"
            if el.find_elements(By.CSS_SELECTOR, 'input[type="radio"], [class*="radio"]'):
                li = el.find_elements(By.TAG_NAME, "li")
                return "判断题" if len(li) == 2 else "单选题"
            if el.find_elements(By.CSS_SELECTOR, 'textarea, [class*="edui-editor"]'):
                return "简答题"
            if el.find_elements(By.CSS_SELECTOR, 'input[type="text"]'):
                return "填空题"
        except Exception:
            pass
        return "单选题"

    # ------------------------------------------------------------- 答案获取
    def random_answer(self):
        """随机答题：为每道题从选项中随机选一个答案，全程不联网。

        本版本已移除 AI/题库搜题功能，仅保留随机作答。
        """
        for i in list(self.all_title_dit.keys()):
            opts = [o for o in (self.num_option_dit.get(i) or []) if str(o).strip()]
            self.answer_list = [random.choice(opts)] if opts else []
            if not self.answer_list:
                self.num_answer_dit[i] = []
                log_event("DEBUG", "quiz", f"第{i + 1}题无可用选项", question=i + 1)
                continue
            self.num_answer_dit[i] = list(self.answer_list)
            print(color.red(f"本次采用随机答题,随机答案为：{self.answer_list}"), flush=True)
            log_event("DEBUG", "quiz", f"第{i + 1}题答案",
                      question=i + 1, answer=self.answer_list)

    def deepseek_answer(self):
        """DeepSeek AI 答题 + 本地题库缓存：先查缓存，未命中题目批量请求 AI 并写入缓存。"""
        from task.tool import question_cache as qcache

        keys = sorted(self.all_title_dit.keys())
        if not keys:
            return
        # 暂停期间不发起 AI 请求，避免继续消耗 Token
        wait_if_paused(log=_quiz_pause_log)

        resolved = {}
        miss_keys = []
        cache_hits = 0
        for key in keys:
            qtype = (self.questionType_list[key]
                     if key < len(self.questionType_list) else '')
            opts = [o for o in (self.num_option_dit.get(key) or []) if str(o).strip()]
            cached = qcache.lookup(qtype, self.all_title_dit[key], opts)
            if cached:
                resolved[key] = cached
                cache_hits += 1
            else:
                miss_keys.append(key)

        if cache_hits:
            print(color.green(f'题库缓存命中 {cache_hits} 题，直接复用答案（节省 Token）'), flush=True)
            log_event('INFO', 'quiz', '题库缓存命中，减少 AI Token 消耗',
                      course=self.course_name, cache_hits=cache_hits, misses=len(miss_keys))

        fallback = 0
        if miss_keys:
            title = ''
            for idx, key in enumerate(miss_keys, 1):
                qtype = (self.questionType_list[key]
                         if key < len(self.questionType_list) else '')
                title += f'{idx}.【{qtype}】{self.all_title_dit[key]}\n'
            print(color.red(f'正在使用 DeepSeek AI 回答剩余 {len(miss_keys)} 题，请耐心等待...'), flush=True)
            log_event('INFO', 'quiz', '调用 DeepSeek AI 批量答题',
                      course=self.course_name, question_count=len(miss_keys))
            wait_if_paused(log=_quiz_pause_log)
            try:
                raw = DeepSeekAsk(self.API_KEY, title, 'all')
            except Exception as e:  # noqa: BLE001
                log_exception('quiz', 'DeepSeek AI 答题异常', e)
                raw = '[]'

            wait_if_paused(log=_quiz_pause_log)
            parts = []
            if raw and raw != '[]':
                if raw.strip().startswith('['):
                    try:
                        parsed = ast.literal_eval(raw)
                        if isinstance(parsed, list) and len(parsed) == len(miss_keys):
                            parts = [str(x).strip() for x in parsed]
                    except Exception:
                        pass
                if not parts:
                    parts = [p.strip() for p in re.split(r'[/／]', raw) if p.strip()]

            for pos, key in enumerate(miss_keys):
                qtype = (self.questionType_list[key]
                         if key < len(self.questionType_list) else '')
                opts = [o for o in (self.num_option_dit.get(key) or []) if str(o).strip()]
                ans = []
                from_ai = False
                if pos < len(parts):
                    ans = _clean_answers([a.strip() for a in re.split(r'[,，、]', parts[pos])
                                          if a.strip()])
                    from_ai = bool(ans)
                if ans and from_ai:
                    qcache.save(qtype, self.all_title_dit[key], opts, ans)
                if not ans:
                    fallback += 1
                    ans = [random.choice(opts)] if opts else []
                resolved[key] = ans

        qcache.flush()
        for key in keys:
            ans = resolved.get(key) or []
            self.answer_list = ans
            self.num_answer_dit[key] = list(ans)
            log_event('DEBUG', 'quiz', f'第{key + 1}题答案',
                      question=key + 1, answer=ans)
        if fallback:
            print(color.yellow(f'AI 答案不足，{fallback} 题已回退随机作答'), flush=True)

    # --------------------------------------------------------------- 作答
    @staticmethod
    def _answer_indices(answer, options):
        """把 A/B/C、1/2/3、选项文本统一转成选项下标。"""
        if isinstance(answer, str):
            answer = [answer]
        if not answer:
            return []
        indices = []
        for token in answer:
            t = str(token).strip()
            if not t:
                continue
            # A/B/C/D...
            m = re.fullmatch(r"([A-Za-z])", t)
            if m:
                idx = ord(m.group(1).upper()) - 65
                if 0 <= idx < len(options):
                    indices.append(idx)
                    continue
            # 1/2/3...
            m = re.fullmatch(r"(\d+)", t)
            if m:
                idx = int(m.group(1)) - 1
                if 0 <= idx < len(options):
                    indices.append(idx)
                    continue
            # 文本包含
            normalized = re.sub(r"\s+", "", t)
            for idx, opt in enumerate(options):
                if normalized and (normalized in re.sub(r"\s+", "", opt)
                                   or re.sub(r"\s+", "", opt) in normalized):
                    indices.append(idx)
                    break
        # 去重保序
        result = []
        for idx in indices:
            if idx not in result:
                result.append(idx)
        return result

    def _click_option(self, el):
        try:
            if el.get_attribute("aria-checked") == "true":
                return False
            try:
                el.click()
            except Exception:
                self.driver.execute_script("arguments[0].click();", el)
            return True
        except Exception as e:
            log_event("WARN", "quiz", "点击选项失败", error=str(e))
            return False

    def finish_title(self, title_num):
        wait_if_paused(log=_quiz_pause_log)
        try:
            el = self.questionList0[title_num]
        except Exception:
            log_event("ERROR", "quiz", f"找不到第{title_num + 1}题元素",
                      question=title_num + 1)
            return False
        try:
            self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
        except Exception:
            pass

        qtype = self.questionType_list[title_num] if title_num < len(self.questionType_list) else ""
        options = self.num_option_dit.get(title_num, [])
        answer = self.num_answer_dit.get(title_num, [])
        print(color.green(f"正在回答第{title_num + 1}题..."), flush=True)
        print(color.green(f"该题为{qtype}，答案：{answer}"), flush=True)
        log_event("INFO", "quiz", f"作答第{title_num + 1}题",
                  question=title_num + 1, type=qtype, answer=answer)
        log_action("quiz", f"准备作答第{title_num + 1}题",
                   type=qtype, answer=answer,
                   option_count=len(options),
                   options=[_short(o, 30) for o in options[:6]])
        try:
            if qtype in ("单选题", "判断题"):
                indices = self._answer_indices(answer, options)
                if not indices:
                    log_event("WARN", "quiz", "答案与选项无法匹配，跳过",
                              question=title_num + 1, answer=answer,
                              options=[_short(o, 20) for o in options])
                    return False
                idx = indices[0]
                try:
                    opt_el = self.all_optionWebElementList[title_num][idx]
                except (IndexError, KeyError):
                    log_event("WARN", "quiz", "选项元素数量与答案不匹配，跳过",
                              question=title_num + 1, option=idx)
                    return False
                if opt_el.get_attribute("aria-checked") == "true":
                    print(color.red("已回答，无需重复回答"), flush=True)
                    log_action("quiz", "选项已选中，跳过点击",
                               question=title_num + 1, option=chr(65 + idx))
                else:
                    self._click_option(opt_el)
                    log_action("quiz", "点击单选选项",
                               question=title_num + 1, option=chr(65 + idx),
                               text=_short(options[idx] if idx < len(options) else "", 40))
                log_event("DEBUG", "quiz", "已选择选项",
                          question=title_num + 1, option=chr(65 + idx))
                return True

            elif qtype == "多选题":
                indices = self._answer_indices(answer, options)
                if not indices:
                    log_event("WARN", "quiz", "多选题答案无法匹配，跳过",
                              question=title_num + 1, answer=answer)
                    return False
                for idx in indices:
                    time.sleep(0.25)
                    try:
                        opt_el = self.all_optionWebElementList[title_num][idx]
                        if opt_el.get_attribute("aria-checked") == "true":
                            print(color.red("已回答，无需重复回答"), flush=True)
                        else:
                            self._click_option(opt_el)
                    except (IndexError, KeyError):
                        log_event("WARN", "quiz", "多选题选项数量不匹配，跳过该选项",
                                  question=title_num + 1, option=idx)
                    except Exception:
                        try:
                            self.all_optionWebElementList[title_num][idx].click()
                        except Exception:
                            pass
                log_event("DEBUG", "quiz", "已选择多选项",
                          question=title_num + 1,
                          options=[chr(65 + x) for x in indices])
                return True

            elif qtype in ("简答题", "论述题", "名词解释"):
                text_frame = el.find_element(By.TAG_NAME, "iframe")
                self.driver.switch_to.frame(text_frame)
                try:
                    p_element = self.driver.find_element(By.TAG_NAME, "p")
                    check_answer = p_element.text
                    if check_answer != "":
                        print(color.red("已回答，无需重复回答"), flush=True)
                        return True
                    p_element.click()
                    p_element.send_keys(answer if isinstance(answer, str)
                                        else (answer[0] if answer else ""))
                    return True
                finally:
                    try:
                        self.driver.switch_to.parent_frame()
                    except Exception:
                        pass

            elif qtype == "填空题":
                if self.work_choice is not None:
                    elements = el.find_elements(By.CLASS_NAME, "InpDIV")
                else:
                    elements = el.find_elements(
                        By.CSS_SELECTOR, '[class="edui-editor-iframeholder edui-default"]')
                text_frames = el.find_elements(By.TAG_NAME, "iframe")
                if len(answer) == 1:
                    answer = re.split(r" ", str(answer[0]))
                    print(color.red(f"修正答案：{answer}"), flush=True)
                if len(elements) > len(answer):
                    print(color.red("填空题答案数量少于题目数量"), flush=True)
                    return False
                total_blank = min(len(elements), len(text_frames), len(answer))
                if total_blank == 0:
                    log_event("WARN", "quiz", "填空题缺少可编辑输入框，跳过",
                              question=title_num + 1,
                              inputs=len(elements), frames=len(text_frames),
                              answers=len(answer))
                    return False
                for number in range(total_blank):
                    self.driver.execute_script("arguments[0].click();", elements[number])
                    self.driver.switch_to.frame(text_frames[number])
                    try:
                        p_element = self.driver.find_element(By.TAG_NAME, "p")
                        if p_element.text != "":
                            print(color.red("已回答，无需重复回答"), flush=True)
                            continue
                        try:
                            p_element.click()
                        except Exception:
                            self.driver.execute_script("arguments[0].click();", p_element)
                        p_element.send_keys(answer[number])
                    except Exception:
                        pass
                    finally:
                        try:
                            self.driver.switch_to.parent_frame()
                        except Exception:
                            pass
                    time.sleep(0.5)
                return True
            else:
                print(color.red(f"该题为{qtype}，暂时无法作答"), flush=True)
                return False
        except Exception as e:
            print(color.red(f"答题时出错了{e}"), flush=True)
            log_exception("quiz", f"第{title_num + 1}题作答异常", e,
                          question=title_num + 1)
            return False

    # --------------------------------------------------------------- 提交
    def _find_clickable(self, selectors, texts=None):
        for sel in selectors:
            try:
                els = self.driver.find_elements(By.CSS_SELECTOR, sel)
            except Exception:
                els = []
            for el in els:
                try:
                    if el.is_displayed():
                        return el
                except Exception:
                    return el
        if texts:
            try:
                links = self.driver.find_elements(By.TAG_NAME, "a") + \
                        self.driver.find_elements(By.TAG_NAME, "button")
            except Exception:
                links = []
            for el in links:
                try:
                    if any(t in (el.text or "") for t in texts):
                        return el
                except Exception:
                    continue
        return None

    _CONFIRM_SELECTORS = (
        '#popok', '#popOk', '.popok', '.pop-ok',
        '.layui-layer-btn0', '[class*="popok"]',
        '[class*="dialog"] [class*="ok"]',
        '[class*="confirm"] [class*="ok"]',
        '.btn-ok', '.dialog-ok',
    )

    def _try_confirm_in_current(self):
        """在当前 frame 里找确认按钮并用 JS 点击。"""
        for sel in self._CONFIRM_SELECTORS:
            try:
                els = self.driver.find_elements(By.CSS_SELECTOR, sel)
            except Exception:
                els = []
            for el in els:
                try:
                    if el.is_displayed():
                        text = (el.text or "").strip()
                        self.driver.execute_script(
                            "arguments[0].scrollIntoView({block:'center'});"
                            "arguments[0].click();", el)
                        log_action("quiz", "点击提交确认弹窗",
                                   selector=sel, text=text[:30])
                        return True
                except Exception:
                    continue
        # 按文本找“确定/确认/是”
        try:
            clicked = self.driver.execute_script("""
                const nodes = [...document.querySelectorAll('a,button,div,span')];
                const ok = ['确定','确认','是','好的','继续提交'];
                for (const n of nodes) {
                    if (!n.offsetParent) continue;
                    const t = (n.innerText || '').trim();
                    if (ok.includes(t)) {
                        n.click();
                        return t;
                    }
                }
                return '';
            """)
            if clicked:
                log_action("quiz", "按文本点击提交确认", text=clicked)
                return True
        except Exception:
            pass
        return False

    def _confirm_submit(self, timeout=8):
        """提交后可能在当前层/父层/顶层弹出确认框，逐层找。"""
        deadline = time.time() + timeout
        # 当前层最多等 2.5 秒，避免弹窗在父层/顶层时白等 8 秒
        current_deadline = min(deadline, time.time() + 2.5)
        while time.time() < current_deadline:
            if self._try_confirm_in_current():
                time.sleep(0.8)
                return True
            time.sleep(0.5)
        # 父 frame
        try:
            self.driver.switch_to.parent_frame()
            if self._try_confirm_in_current():
                return True
        except Exception:
            pass
        # 顶层
        try:
            self.driver.switch_to.default_content()
            if self._try_confirm_in_current():
                return True
        except Exception:
            pass
        return False

    def _submit_result(self, confirmed=False):
        """检查提交是否真的成功；返回 (ok, evidence)。"""
        # 错误提示
        try:
            msg = self.driver.find_element(By.ID, "popcontent").text
            if msg:
                return False, "popcontent:" + msg[:200]
        except Exception:
            pass
        # 已经实际点到确认按钮：提交链路已完成；只有上面的错误提示会否决
        if confirmed:
            return True, "已点击提交确认按钮"
        # 页面/顶层正文关键字
        for _ in range(2):
            try:
                body = self.driver.execute_script(
                    "return (document.body && document.body.innerText) || ''") or ""
            except Exception:
                body = ""
            for word in ("提交成功", "已提交", "已完成", "保存成功", "成绩", "得分"):
                if word in body:
                    return True, word
            try:
                if self.driver.find_elements(By.CSS_SELECTOR, ".achievement i"):
                    return True, "achievement"
            except Exception:
                pass
            time.sleep(1)
        # 任务点是否变成已完成
        try:
            reset(self.driver)
            enter_question_document(self.driver, timeout=4)
            if not find_question_elements(self.driver):
                return True, "题目页已关闭/无题目"
        except Exception:
            pass
        return False, "未找到成功提示"

    def submit(self):
        total = max(1, len(self.questionList0))
        formatted_result = "{:.2%}".format(self.ans_rate)
        print(color.red(f"本次答题率为{formatted_result}"), flush=True)
        log_event("INFO", "quiz", "准备保存/提交", rate=formatted_result,
                  answered=self.reword_time, total=len(self.questionList0))

        if self.after_finish_question == "仅自动保存":
            print(color.yellow("3秒后保存"), flush=True)
            time.sleep(2)
            button = self._find_clickable(
                ['[class="btnSave workBtnIndex"]', '[class*="btnSave"]'], ["保存", "暂存"])
            if button is None:
                log_event("WARN", "quiz", "未找到保存按钮，可能已自动保存")
                return True
            self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", button)
            self.driver.execute_script("arguments[0].click();", button)
            log_action("quiz", "点击保存按钮",
                       selector='[class*="btnSave"]', rate=formatted_result)
            log_event("SUCCESS", "quiz", "已点击保存", rate=formatted_result)
            return True

        need_submit = (self.after_finish_question == "强制自动提交"
                       or (isinstance(self.after_finish_question, float)
                           and self.ans_rate >= self.after_finish_question))
        if not need_submit:
            print(color.yellow(f"答题率未达到提交要求{self.after_finish_question}"), flush=True)
            log_event("INFO", "quiz", "答题率未达标，仅保存",
                      rate=formatted_result, required=self.after_finish_question)
            time.sleep(2)
            button = self._find_clickable(
                ['[class="btnSave workBtnIndex"]', '[class*="btnSave"]'], ["保存", "暂存"])
            if button is not None:
                self.driver.execute_script("arguments[0].click();", button)
            return True

        print(color.yellow("1秒后提交"), flush=True)
        time.sleep(1)
        button = self._find_clickable(
            ['[class="btnSubmit workBtnIndex"]', '[class*="btnSubmit"]',
             '[id*="submit"]', 'button[type="submit"]'], ["提交"])
        if button is None:
            # 没有提交按钮不代表已提交：可能答案页重渲染/已提交。
            ok, evidence = self._submit_result()
            log_event("WARN" if not ok else "INFO", "quiz",
                      "未找到提交按钮" + ("，但检测到已提交" if ok else ""),
                      evidence=evidence)
            if ok:
                self.save_score()
            return ok
        try:
            btn_text = (button.text or "").strip()
            btn_cls = (button.get_attribute("class") or "")[:120]
        except Exception:
            btn_text, btn_cls = "", ""
        self.driver.execute_script("arguments[0].scrollIntoView({block:'center'});", button)
        self.driver.execute_script("arguments[0].click();", button)
        log_action("quiz", "点击提交按钮",
                   selector='[class*="btnSubmit"]', text=btn_text[:20],
                   cls=btn_cls, rate=formatted_result)
        time.sleep(1.2)

        # 确认弹窗：当前层/父层/顶层都找，不能只找 #popok
        confirmed = self._confirm_submit(timeout=8)
        log_action("quiz", "提交确认结果", confirmed=confirmed)
        time.sleep(2)

        # 原生 alert 兜底
        try:
            alert = self.driver.switch_to.alert
            log_action("quiz", "提交出现原生弹窗", text=(alert.text or "")[:80])
            alert.accept()
        except Exception:
            pass

        ok, evidence = self._submit_result(confirmed=confirmed)
        if not ok:
            log_event("ERROR", "quiz", "提交结果未确认", evidence=evidence,
                      rate=formatted_result)
            print(color.red(f"提交结果未确认：{evidence}"), flush=True)
            try:
                self.driver.save_screenshot(
                    os.path.join("logs", "debug",
                                 f"submit_fail_{time.strftime('%Y%m%d_%H%M%S')}.png"))
            except Exception:
                pass
            return False
        log_event("SUCCESS", "quiz", "测验已提交", rate=formatted_result,
                  evidence=evidence)
        log_action("quiz", "提交成功", evidence=evidence)
        self.save_score()
        return True

    def save_score(self):
        try:
            element = self.driver.find_element(By.CLASS_NAME, "prev_title")
            title = element.get_attribute("title")
        except Exception:
            title = self.course_name
        score = "未查询到"
        # 先看当前上下文（很多模板提交成功后成绩就在当前页）
        try:
            element = self.driver.find_element(By.CSS_SELECTOR, ".achievement i")
            score = element.text
        except Exception:
            # 再短超时进入题目/成绩文档，避免每次提交额外卡 5 秒
            try:
                enter_question_document(self.driver, timeout=2)
                element = self.driver.find_element(By.CSS_SELECTOR, ".achievement i")
                score = element.text
            except Exception:
                print(color.yellow("未查询到本次测试成绩"), flush=True)
        try:
            with open(fr"task\record\《{self.course_name}》的成绩记录.txt", "a",
                      encoding="utf-8") as f:
                f.write(
                    f'已完成:《{title}》章节中的测试题，完成时间：{time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time()))}\n'
                    f"测试得分：{score}分(本次使用{self.work_choice})\n\n")
            print(color.green("已保存进度"), flush=True)
            log_event("SUCCESS", "quiz", "已记录测验成绩", score=score, chapter=title)
        except Exception:
            pass


class Quiz(Common):
    def __init__(self, driver, course_name, API, choice, after_finish_question):
        super().__init__(
            driver,
            '[src*="/ananas/modules/work/index.html"], [src*="doHomeWorkNew"], '
            '[src*="selectWorkQuestionYiPiYue"], iframe#frame_content',
            "测验",
            course_name,
        )
        self.API = API
        self.choice = choice
        self.after_finish_question = after_finish_question
        self.driver = driver
        self.course_name = course_name

    def start(self):
        try:
            Answer(self.driver, self.iframe, self.course_name, self.API,
                   self.choice, self.after_finish_question)
        except Exception as e:
            log_exception("quiz", "测验处理失败", e, course=self.course_name)
            error_msg = traceback.format_exc()
            send_error("\n程序运行出错，请查看【报错日志】页与【帮助】页排查\n" + error_msg)
            print(color.yellow("出错了，具体原因请前往错误日志查看，请自行保存或提交,5秒后继续"),
                  flush=True)
            try:
                turn_page(self.driver, "学生学习页面")
            except Exception:
                pass
            time.sleep(5)


def finish_quiz(driver, course_name, API, choice, after_finish_question):
    quiz = Quiz(driver, course_name, API, choice, after_finish_question)
    quiz.main()
