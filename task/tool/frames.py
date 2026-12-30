# -*- coding: utf-8 -*-
"""超星学习通页面 frame 导航工具（V6 识别修复核心）

背景
----
学习通章节页的 DOM 层级会随前端版本/课程模板变化，常见结构：

    studentstudy 顶层
    └─ iframe#iframe                    /mooc-ans/knowledge/cards
       └─ iframe (ans-work-module)      /ananas/modules/work/index.html?...
          └─ iframe#frame_content       /mooc-ans/work/doHomeWorkNew   ← 题目在这里

旧代码把 `iframe#iframe`、work iframe 的版本号、`frame_content` 都写死，且
在错误的层级里反复 switch，导致：
  * 部分课程“章节测验界面无法识别”；
  * 进入测验后题目列表为 0；
  * 只识别到第 2 题（第一题被精确 class 选择器漏掉）。

本模块提供与具体层数无关的探测/切换能力：
  * `scan_frames()`      递归列出所有 frame（带 src/路径/探测结果）
  * `enter_chapter_frame()` 进入章节内容 frame（没有 #iframe 时也能工作）
  * `enter_question_document()` 逐层下钻到真正包含题目的文档
  * `switch_frame_path()` 按扫描路径重新进入（题目重渲染后仍可用）

所有函数只依赖 selenium，找不到目标时返回失败而不是抛异常，便于上层降级。
"""
from __future__ import annotations

import time

from core.pw_shim import By

from core.run_log import log_action

try:
    from task.tool import color
except Exception:  # pragma: no cover
    class _C:
        @staticmethod
        def green(s): return s
        @staticmethod
        def yellow(s): return s
        @staticmethod
        def red(s): return s
    color = _C()

# 题目容器：精确 class 选择器会漏掉带附加 class 的第一题（例如 singleQuesId questionLi）
QUESTION_SELECTOR = (
    '.singleQuesId, [class*="singleQuesId"], '
    '.questionLi, [class*="questionLi"], '
    '.TiMu, [class*="TiMu"]'
)
# 只有标准选择器一个都取不到时才使用，避免把题号/小标题误当题目容器
EXTRA_QUESTION_SELECTORS = (
    '[data-questionid]',
    '[id^="question_"]',
    '[id^="question-"]',
    '[class*="question-item"]',
    '[class*="exam-question"]',
)
QUESTION_SELECTORS = (
    '.singleQuesId',
    '[class*="singleQuesId"]',
    '.questionLi',
    '[class*="questionLi"]',
    '.TiMu',
    '[class*="TiMu"]',
) + EXTRA_QUESTION_SELECTORS

# 章节内容/任务点标志
CHAPTER_MARKER_SELECTOR = (
    '.ans-attach-online, [class*="ans-attach-online"], '
    '.ans-job-icon-clear, [class*="ans-job-icon"], '
    '.catalog_tishi120, #prevNextFocusNext, .prev_title, '
    'iframe[src*="/ananas/modules/"], iframe[src*="dohomework"]'
)

QUIZ_SRC_KEYS = (
    "/ananas/modules/work/index.html",
    "ananas/modules/work/",
    "work/index.html",
    "dohomeworknew",
    "work/dohomework",
)
QUIZ_REVIEW_SRC_KEYS = ("selectworkquestionyipiyue",)
CHAPTER_SRC_KEYS = ("knowledge/cards", "studentstudy")


class no_implicit_wait:
    """临时关闭隐式等待：页面探测会对几十个选择器做 find_elements，
    若保留 2 秒隐式等待，一次识别会卡几分钟。"""

    def __init__(self, driver):
        self.driver = driver
        self.old = None

    def __enter__(self):
        try:
            self.old = self.driver.timeouts.implicit_wait
        except Exception:
            self.old = None
        try:
            self.driver.implicitly_wait(0)
        except Exception:
            pass
        return self

    def __exit__(self, *exc):
        try:
            self.driver.implicitly_wait(self.old if self.old is not None else 2)
        except Exception:
            pass
        return False


def _norm_src(src) -> str:
    return (src or "").strip().lower().split("#")[0]


def _frame_src(el) -> str:
    try:
        return el.get_attribute("src") or ""
    except Exception:
        return ""


def _frame_id(el) -> str:
    try:
        return (el.get_attribute("id") or "").strip()
    except Exception:
        return ""


def _frame_name(el) -> str:
    try:
        return (el.get_attribute("name") or "").strip()
    except Exception:
        return ""


def reset(driver):
    try:
        driver.switch_to.default_content()
    except Exception:
        pass


def parent(driver):
    try:
        driver.switch_to.parent_frame()
    except Exception:
        reset(driver)


def is_quiz_src(src) -> bool:
    s = _norm_src(src)
    return any(k in s for k in QUIZ_SRC_KEYS)


def is_quiz_review_src(src) -> bool:
    s = _norm_src(src)
    return any(k in s for k in QUIZ_REVIEW_SRC_KEYS)


def is_chapter_src(src) -> bool:
    s = _norm_src(src)
    return any(k in s for k in CHAPTER_SRC_KEYS)


def has_questions(driver) -> bool:
    try:
        if driver.find_elements(By.CSS_SELECTOR, QUESTION_SELECTOR):
            return True
        for sel in EXTRA_QUESTION_SELECTORS:
            if driver.find_elements(By.CSS_SELECTOR, sel):
                return True
    except Exception:
        pass
    return False


def _has_question_descendant(el) -> bool:
    try:
        return bool(el.find_elements(By.CSS_SELECTOR, QUESTION_SELECTOR))
    except Exception:
        return False


def find_question_elements(driver):
    """返回题目元素（DOM 顺序、去重、去掉包住子题的“外壳”）。

    旧实现按选择器逐个查找，容易：
      * 打乱 DOM 顺序，导致第 1 题被放到后面；
      * 把材料题的“外壳容器”也当成一道题，真正第 1 题反而解析失败。
    现在优先用组合选择器一次查找，保持文档顺序；再过滤嵌套外壳。
    """
    try:
        result = driver.find_elements(By.CSS_SELECTOR, QUESTION_SELECTOR)
    except Exception:
        result = []
    if not result:
        seen = set()
        for sel in QUESTION_SELECTORS:
            try:
                els = driver.find_elements(By.CSS_SELECTOR, sel)
            except Exception:
                continue
            for el in els:
                try:
                    key = el.id
                except Exception:
                    key = id(el)
                if key not in seen:
                    seen.add(key)
                    result.append(el)
    if len(result) > 1:
        # 去掉包含其它题目节点的外壳（材料题/题组容器）
        leaves = []
        for el in result:
            if _has_question_descendant(el):
                continue
            leaves.append(el)
        if leaves:
            result = leaves
    return result


def has_chapter_marker(driver) -> bool:
    try:
        return bool(driver.find_elements(By.CSS_SELECTOR, CHAPTER_MARKER_SELECTOR))
    except Exception:
        return False


def scan_frames(driver, max_depth: int = 4, max_frames: int = 40, probe=None):
    """递归扫描当前窗口所有 frame。

    返回 list[dict]，每项::

        {"path": [{"index": 0, "src": "..."} , ...], "depth": 1,
         "src": "...", "id": "...", "name": "...", "probe": <probe 返回值>}

    path 是“从顶层开始、每层第几个 iframe”的定位信息，可交给 switch_frame_path。
    """
    results = []
    counter = {"n": 0}
    try:
        old_wait = driver.timeouts.implicit_wait
    except Exception:
        old_wait = 2
    try:
        driver.implicitly_wait(0)
    except Exception:
        pass
    reset(driver)

    def walk(path, depth):
        if depth > max_depth:
            return
        try:
            frames = driver.find_elements(By.TAG_NAME, "iframe")
        except Exception:
            return
        for idx, el in enumerate(frames):
            if counter["n"] >= max_frames:
                return
            counter["n"] += 1
            ref = {"index": idx, "src": _frame_src(el)}
            info = {
                "path": path + [ref],
                "depth": depth + 1,
                "src": ref["src"],
                "id": _frame_id(el),
                "name": _frame_name(el),
                "probe": None,
            }
            entered = False
            try:
                driver.switch_to.frame(el)
                entered = True
                if probe is not None:
                    try:
                        info["probe"] = probe(driver)
                    except Exception:
                        info["probe"] = None
                results.append(info)
                walk(info["path"], depth + 1)
            except Exception:
                if info not in results:
                    results.append(info)
            finally:
                if entered:
                    parent(driver)
                else:
                    try:
                        reset(driver)
                    except Exception:
                        pass

    try:
        walk([], 0)
    finally:
        reset(driver)
        try:
            driver.implicitly_wait(old_wait)
        except Exception:
            pass
    return results


def switch_frame_path(driver, path):
    """按 scan_frames 返回的 path 逐层进入；失败返回 False。"""
    reset(driver)
    for ref in path or []:
        try:
            frames = driver.find_elements(By.TAG_NAME, "iframe")
        except Exception:
            return False
        if not frames:
            return False
        target = None
        want_src = _norm_src(ref.get("src"))
        if want_src:
            for f in frames:
                if _norm_src(_frame_src(f)) == want_src:
                    target = f
                    break
        if target is None:
            # 优先同名/同 id 的 frame
            idx = ref.get("index", 0)
            if 0 <= idx < len(frames):
                target = frames[idx]
            elif frames:
                target = frames[-1]
        if target is None:
            return False
        try:
            driver.switch_to.frame(target)
        except Exception:
            return False
    return True


def _try_enter_frame(driver, el) -> bool:
    try:
        driver.switch_to.frame(el)
        return True
    except Exception:
        reset(driver)
        return False


def enter_chapter_frame(driver) -> bool:
    """进入章节内容 frame。

    兼容：
      1. 标准 `iframe#iframe`；
      2. src 为 knowledge/cards 的匿名 iframe；
      3. 没有 #iframe、但内容内联在顶层的页面（此时停留在顶层并返回 False）；
      4. 外层再包一层的旧模板（递归探测）。
    """
    reset(driver)
    try:
        frames = driver.find_elements(By.TAG_NAME, "iframe")
    except Exception:
        frames = []

    # 1) 标准 id/name
    for el in frames:
        fid, fname = _frame_id(el), _frame_name(el)
        if fid == "iframe" or fname == "iframe":
            if _try_enter_frame(driver, el):
                return True

    # 2) src 特征
    for el in frames:
        if is_chapter_src(_frame_src(el)):
            if _try_enter_frame(driver, el):
                return True

    # 3) 顶层内容内联
    if has_chapter_marker(driver):
        reset(driver)
        return False

    # 4) 递归探测：找文档里含任务点/任务 iframe 的 frame
    for info in scan_frames(driver, max_depth=3, probe=has_chapter_marker):
        if info.get("probe"):
            if switch_frame_path(driver, info["path"]):
                return True

    reset(driver)
    return False


def _quiz_probe(driver):
    """探测当前文档是否是题目文档 / 是否包含 frame_content。"""
    try:
        q = 1 if has_questions(driver) else 0
    except Exception:
        q = 0
    try:
        fc = bool(driver.find_elements(By.ID, "frame_content")) or bool(
            driver.find_elements(By.CSS_SELECTOR, 'iframe[src*="doHomeWorkNew"]'))
    except Exception:
        fc = False
    try:
        reviewed = "selectWorkQuestionYiPiYue" in (driver.current_url or "")
    except Exception:
        reviewed = False
    if q or fc:
        return {"questions": q, "frame_content": fc, "reviewed": reviewed}
    return None


def _nudge_scroll(driver):
    """在疑似答题文档里滚动一次，触发整卷懒渲染。"""
    try:
        driver.execute_script("""
            const se = document.scrollingElement || document.body;
            const el = document.querySelector('#qlist, .questionList, .TiMu, .singleQuesId');
            const target = el ? (el.closest('[style*="overflow"]') || se) : se;
            const max = Math.max(1, (target.scrollHeight || se.scrollHeight) - (target.clientHeight || se.clientHeight));
            target.scrollTop = max;
            setTimeout(() => { target.scrollTop = 0; }, 120);
        """)
        time.sleep(0.35)
    except Exception:
        pass


def _looks_like_quiz_document(driver):
    try:
        url = (driver.current_url or "").lower()
        if "dohomework" in url or "work/index.html" in url:
            return True
    except Exception:
        pass
    for sel in ('.btnSubmit', '.btnSave', '[class*="btnSubmit"]', '[class*="btnSave"]'):
        try:
            if driver.find_elements(By.CSS_SELECTOR, sel):
                return True
        except Exception:
            continue
    return False


def _search_quiz_document(driver, max_depth=4, state=None):
    """在当前浏览上下文里向下寻找题目文档。

    返回 (found, path_from_here, how)；path_from_here 是相对当前上下文的路径。

    state 是跨递归层共享的字典：一旦找到题目，所有层的 finally 都不得再
    switch_to.parent_frame()，否则最终会把 driver 带回外层，出现
    “识别到题目数量 0 / 找不到第 1 题元素”。
    """
    if state is None:
        state = {}
    if has_questions(driver):
        state["found"] = True
        return True, [], "questions"

    # 已在答题文档但题目还没渲染：滚动一次再判断（整卷懒加载的模板）
    if max_depth > 0 and _looks_like_quiz_document(driver):
        _nudge_scroll(driver)
        if has_questions(driver):
            state["found"] = True
            return True, [], "questions(after-scroll)"

    frames = []
    try:
        frames = driver.find_elements(By.TAG_NAME, "iframe")
    except Exception:
        return False, [], ""

    # 优先 work 模块 / frame_content
    ordered = []
    for idx, el in enumerate(frames):
        src = _frame_src(el)
        fid = _frame_id(el)
        score = 99
        s = _norm_src(src)
        if is_quiz_review_src(src):
            score = -1
        elif is_quiz_src(src):
            score = 0
        elif fid == "frame_content" or "dohomework" in s:
            score = 1
        elif "knowledge/cards" in s:
            score = 2
        ordered.append((score, idx, el, src, fid))
    ordered.sort(key=lambda x: (x[0], x[1]))

    for score, idx, el, src, fid in ordered:
        if score < 0:
            continue
        ref = {"index": idx, "src": src}
        entered = False
        try:
            driver.switch_to.frame(el)
            entered = True
            found, sub_path, how = _search_quiz_document(driver, max_depth - 1, state)
            if found:
                return True, [ref] + sub_path, how
        except Exception:
            pass
        finally:
            # 找到题目后必须停留在题目 frame 里，不能逐层 parent 回外层
            if not state.get("found"):
                if entered:
                    parent(driver)
                else:
                    reset(driver)
    return False, [], ""


def enter_question_document(driver, timeout: float = 10.0, logger=None):
    """对外入口：临时关闭隐式等待后进入题目文档。"""
    try:
        old_wait = driver.timeouts.implicit_wait
    except Exception:
        old_wait = 2
    try:
        driver.implicitly_wait(0)
    except Exception:
        pass
    try:
        result = _enter_question_document(driver, timeout=timeout, logger=logger)
        log_action("frame", "进入题目文档结果",
                   ok=result.get("ok"),
                   reason=result.get("reason"),
                   questions=result.get("questions"),
                   frames=result.get("frames"),
                   attempts=result.get("attempt"),
                   url=(driver.current_url or "")[:200])
        return result
    finally:
        try:
            driver.implicitly_wait(old_wait if old_wait is not None else 2)
        except Exception:
            pass


def _enter_question_document(driver, timeout: float = 10.0, logger=None):
    """从 default_content 开始，逐层进入真正包含题目的文档。

    返回 dict::

        {"ok": bool, "path": path, "reason": str, "reviewed": bool,
         "questions": int, "frames": int}

    成功时 driver 停留在题目文档；失败时 driver 回到 default_content。
    """
    start = time.time()
    last_reason = "未找到题目 iframe"
    reviewed = False
    frames_seen = 0
    attempt = 0
    while True:
        attempt += 1
        reset(driver)
        top_questions = len(find_question_elements(driver))
        if top_questions:
            return {"ok": True, "path": [], "reason": "顶层文档", "reviewed": False,
                    "questions": top_questions, "frames": 0, "attempt": attempt}

        # 进入章节内容 frame（兼容 #iframe / knowledge-cards / 无 frame）
        enter_chapter_frame(driver)
        try:
            frames_seen = max(frames_seen, len(driver.find_elements(By.TAG_NAME, "iframe")))
        except Exception:
            pass

        # 当前文档（章节 frame）里递归下钻：work iframe -> frame_content -> 题目
        found, _rel_path, how = _search_quiz_document(driver, max_depth=4)
        if found:
            n = len(find_question_elements(driver))
            return {"ok": True, "path": [], "reason": how or "章节 frame 内命中",
                    "reviewed": reviewed, "questions": n,
                    "frames": frames_seen, "attempt": attempt}

        # 兜底：从顶层递归扫描，处理题目 frame 不在章节 frame 下的模板
        reset(driver)
        try:
            for info in scan_frames(driver, max_depth=4, probe=_quiz_probe):
                probe = info.get("probe") or {}
                if probe.get("reviewed"):
                    reviewed = True
                if not probe:
                    continue
                if switch_frame_path(driver, info["path"]):
                    if probe.get("questions") or has_questions(driver):
                        return {"ok": True, "path": info["path"], "reason": "递归扫描命中",
                                "reviewed": reviewed,
                                "questions": max(probe.get("questions", 0),
                                                 len(find_question_elements(driver))),
                                "frames": len(info["path"]), "attempt": attempt}
                    # 命中的是 work 外壳，继续找 frame_content
                    try:
                        inner = driver.find_elements(By.TAG_NAME, "iframe")
                    except Exception:
                        inner = []
                    for iel in inner:
                        if _frame_id(iel) == "frame_content" or "dohomework" in _norm_src(_frame_src(iel)):
                            if _try_enter_frame(driver, iel) and has_questions(driver):
                                return {"ok": True, "path": info["path"],
                                        "reason": "递归扫描+frame_content", "reviewed": reviewed,
                                        "questions": len(find_question_elements(driver)),
                                        "frames": len(info["path"]), "attempt": attempt}
                    last_reason = "命中外层 frame，但题目 frame 未加载"
        except Exception:
            pass

        if time.time() - start >= timeout:
            break
        time.sleep(0.6 if attempt < 6 else 1.2)

    reset(driver)
    return {"ok": False, "path": [], "reason": last_reason, "reviewed": reviewed,
            "questions": 0, "frames": frames_seen, "attempt": attempt}


def enter_frame_by_element(driver, frame_el) -> bool:
    """从 default_content 进入指定 frame 元素（用于已有句柄的旧流程）。"""
    reset(driver)
    return _try_enter_frame(driver, frame_el)
