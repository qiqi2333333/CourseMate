# Copyright (c) 2025 Mortal004
# All rights reserved.
# This software is provided for non-commercial use only.
# For more information, see the LICENSE file in the root directory of this project.

# 打包示例（CourseMate）：pyinstaller -F -w -n CourseMate start.py
import json
import os
import re
import sys
import time
import traceback
import pyautogui
from core.pw_shim import (NoSuchWindowException, WebDriverException,
                          SessionNotCreatedException, NoSuchElementException)
from core.pw_shim import ActionChains
from core.pw_shim import By

from task.tool.common import save_process
from task.tool.face import get_cookie,auto_login_with_cookies,delete_face_popup
from task.finish_dicussion import finish_discussion
from task.play_audio import play_audio
from task.tool import color
from task.watch_live import watch_live
from task.watch_ppt import __ppt
from task.watch_vido import study_page
from task.quiz_ai import  finish_quiz
from task.tool.send_wx import send_error
from task.do_work import do_work
from task.reading import reading
from task.tool.frames import (
    enter_chapter_frame, reset as reset_frame, scan_frames,
    switch_frame_path,
)
from task.tool.page_scan import page_message as scan_page_message
from core.run_log import init_worker_log, log_event, log_exception, log_action

condition=True#用于判断是否调节倍数
error_num=0#错误次数
def login_study(driver,phone_number,password):
    """
    使用指定的手机号和密码登录学习通网站。

    参数:
    driver: WebDriver 对象，用于控制浏览器。
    phone_number: 字符串，登录使用的手机号码。
    password: 字符串，登录使用的密码。

    返回:
    无。
    """
    # 打开网页（历史版本少了一个斜杠，部分环境会被解析成错误 URL）
    driver.get("https://i.chaoxing.com/")
    turn_page(driver,'用户登录')
    log_event("INFO", "login", "打开学习通登录页", url="https://i.chaoxing.com/")
    print(color.green('正在登录中...'), flush=True)
    # 自动登录
    element = driver.find_element(By.ID, 'phone')
    element1 = driver.find_element(By.ID, 'pwd')
    element.send_keys(phone_number)  # 替换成你的手机号码
    time.sleep(1)
    element1.send_keys(password)  # 替换成你的密码
    # 点击登录
    login_button = driver.find_element(By.ID, 'loginBtn')
    try:
        login_button.click()
    except:
        pass
    time.sleep(3)
    if not auto_login_with_cookies(driver):
        print(color.red('登陆失败，请打开手机端学习通，扫码登录'), flush=True)
        while driver.title=='用户登录':
            time.sleep(1)
    if get_cookie(driver):
        print(color.green('登录成功'), flush=True)
    else:
        return
    # 转到页面内窗口


def save_course_lst(driver,class_name,course_elements,phone_number):
    new_course_elements = []
    try:
        have_task_course_element=driver.find_element(By.ID,'stuNormalCourseListDiv')
    except:
        have_task_course_element=driver
    try:
        new_course_elements = have_task_course_element.find_elements(
            By.CSS_SELECTOR, f'[class*="{class_name}"]')
        if len(new_course_elements) != 0:
            course_elements = new_course_elements
        course_list = [course_element.get_attribute('title') for course_element in course_elements if
                       course_element.get_attribute('title')!= '']
        if len(course_list)==0:
            course_list=[course_element.text for course_element in new_course_elements if
                       course_element.text!= '']
        if len(course_list) == 0:
            print(color.red(f'获取课程列表失败'), flush=True)
        else:
            try:
                with open(r'task/tool/course_name.json', 'r', encoding='utf-8-sig') as f:
                    dit = json.load(f)
                with open(r'task/tool/course_name.json', 'w', encoding='utf-8') as f:
                    existing = [str(x).strip() for x in dit.get(phone_number, []) if str(x).strip()]
                    incoming = [str(x).strip() for x in course_list if str(x).strip()]
                    # 去重保序：旧版 set() 会打乱顺序
                    new_list = list(dict.fromkeys(existing + incoming))
                    dit[phone_number] = new_list
                    json.dump(dit, f, ensure_ascii=False, indent=2)
                print(color.green(f'保存课程列表成功,共有{len(new_list)}个课程'), flush=True)
                log_event("SUCCESS", "course", "保存课程列表成功",
                          count=len(new_list), courses=new_list[:30])
            except:
                print(color.red('保存课程列表失败'), flush=True)
    except:
        print(color.red('保存课程列表失败'), flush=True)

def _norm_course_name(s):
    """课程名归一化：统一全角括号、NBSP/全角空格、破折号与多余空白。

    学习通课程列表里同一门课可能同时存在半角/全角括号、普通空格/NBSP
    两种写法，直接子串匹配容易漏判而卡在个人空间页。
    """
    s = str(s or '')
    for ch in ('\u00a0', '\u3000', '\u200b', '\ufeff', '\u2009', '\u202f'):
        s = s.replace(ch, ' ')
    s = (s.replace('（', '(').replace('）', ')')
          .replace('［', '[').replace('］', ']')
          .replace('－', '-').replace('—', '-').replace('–', '-'))
    return re.sub(r'\s+', ' ', s).strip().lower()


def experience(driver):
    # 体验最新版本
    try:
        element = driver.find_element(By.CLASS_NAME, 'experience')
        time.sleep(1)
        element.click()
        print(color.green('正在体验最新版本'), flush=True)
    except NoSuchElementException:
        pass

def choice_course(driver, course_name,speed,task_type,phone_number,_depth=0):
    # time.sleep(200)
    """
    选择指定名称的课程

    参数:
    driver: WebDriver 对象，用于控制浏览器
    course_name: 字符串，要选择的课程名称

    返回:
    无
    """
    # 点击课程
    try:
        driver.find_element(By.CSS_SELECTOR, '[title="新泛雅"]').click()
        time.sleep(1)
    except:
        try:
            element = driver.find_element(By.CSS_SELECTOR, '[title*="课程"]')
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
            time.sleep(0.5)  # 稍等滚动动画完成
            element.click()
            time.sleep(1)
        except Exception:
            try:
                driver.find_element(By.CSS_SELECTOR, '[title*="首页"]').click()
                time.sleep(1)
            except Exception:
                pass
    try:
        time.sleep(3)
        driver.switch_to.frame('frame_content')

        # 选择‘我的课程’并点击
        element = driver.find_element(By.CLASS_NAME, 'course-tab')
        elements = element.find_elements(By.TAG_NAME, 'div')
        for element in elements:
            if element.text == '我学的课':
                element.click()
                break
        element.click()
        time.sleep(1)
    except:
        pass
    try:
        print(color.green(f'正在定位《{course_name}》...'),flush=True)
        # 查找所有课程名称元素
        course_elements = driver.find_elements(By.CLASS_NAME, "course-name")
        class_name = "course-name"
        if len(course_elements) == 0:
            course_elements = driver.find_elements(By.CLASS_NAME, 'courseName')
            class_name = "courseName"
        if len(course_elements) == 0:
            course_elements = driver.find_elements(By.CSS_SELECTOR, '[class="w_cour_txtH fl"]')
            class_name="w_cour_txtH fl"
        save_course_lst(driver,class_name,course_elements,phone_number)
        # 归一化后匹配，兼容全角/半角括号与 NBSP 空格差异；
        # 同名课程存在多个时优先「进行中」的那门
        target = _norm_course_name(course_name)
        target_compact = re.sub(r'\s+', '', target)
        matched_candidates = []
        for course_element in course_elements:
            title = (course_element.get_attribute('title') or '').strip()
            text = (course_element.text or '').strip()
            best = None
            for raw in (title, text):
                if not raw:
                    continue
                norm = _norm_course_name(raw)
                compact = re.sub(r'\s+', '', norm)
                if raw == course_name or norm == target:
                    score = 0
                elif target_compact and target_compact == compact:
                    score = 1
                elif target and target in norm:
                    score = 2
                elif target_compact and target_compact in compact:
                    score = 3
                else:
                    continue
                if best is None or score < best[0]:
                    best = (score, raw)
            if best is None:
                continue
            # 向上追溯最多 4 层祖先，识别「进行中 / 学习中」状态或 studying 样式
            container_text = ''
            try:
                node = course_element
                for _ in range(4):
                    node = node.find_element(By.XPATH, '..')
                    container_text = (node.text or '') + container_text
                    try:
                        container_text += ' ' + (node.get_attribute('class') or '')
                    except Exception:
                        pass
                    if ('进行中' in container_text or '学习中' in container_text
                            or 'studying' in container_text.lower()):
                        break
            except Exception:
                pass
            lower = container_text.lower()
            active = 0 if ('进行中' in container_text or '学习中' in container_text
                           or 'studying' in lower) else 1
            matched_candidates.append((active, best[0], course_element))
        matched = None
        if matched_candidates:
            matched_candidates.sort(key=lambda item: (item[0], item[1]))
            matched = matched_candidates[0][2]
            try:
                log_event("INFO", "course", "课程匹配结果",
                          course=course_name,
                          matched_title=matched.get_attribute('title') or matched.text,
                          active=matched_candidates[0][0] == 0)
            except Exception:
                pass
        if matched is not None:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", matched)
            if task_type != '作业':
                set_speed(speed, driver)
            before_handles = list(driver.window_handles)
            before_url = driver.current_url
            # 优先点击课程卡片的可点击链接，再回退到元素本身
            clicked = driver.execute_script("""
                var el = arguments[0];
                var a = el.closest && el.closest('a[href]');
                if (a) { a.click(); return 'closest-a'; }
                var p = el.parentElement;
                if (p && p.tagName === 'A' && p.href) { p.click(); return 'parent-a'; }
                el.click();
                return 'element';
            """, matched)
            # 等待新窗口或 URL 离开个人空间
            entered = False
            for _ in range(24):
                time.sleep(0.5)
                if len(driver.window_handles) > len(before_handles):
                    entered = True
                    break
                try:
                    cur = driver.current_url
                except Exception:
                    cur = ''
                if cur and cur != before_url and 'i.chaoxing.com/base' not in cur:
                    entered = True
                    break
            if entered:
                try:
                    driver.switch_to.window(driver.window_handles[-1])
                except Exception:
                    pass
            else:
                href = driver.execute_script("""
                    var el = arguments[0];
                    var a = el.closest && el.closest('a[href]');
                    return a ? a.href : '';
                """, matched) or ''
                if href.startswith('http'):
                    print(color.yellow('点击未跳转，改用课程链接直接打开'), flush=True)
                    driver.get(href)
                    entered = True
            try:
                log_event("INFO", "course", "课程点击与跳转",
                          course=course_name, clicked=clicked, entered=entered,
                          url=driver.current_url, title=driver.title)
            except Exception:
                pass
            print(color.green(f'您已选择《{course_name}》'), flush=True)
            log_event("INFO", "course", f"已选择课程《{course_name}》",
                      course=course_name)
            return True
        # 未匹配：先打印候选课程，再尝试切换到「体验最新版本」入口（仅一次）
        candidates = [(e.get_attribute('title') or e.text or '').strip()
                      for e in course_elements]
        candidates = list(dict.fromkeys([c for c in candidates if c]))[:8]
        print(color.red(f'未匹配到课程《{course_name}》，当前页候选：'), flush=True)
        for c in candidates:
            print(color.yellow('  - ' + c), flush=True)
        if _depth < 1:
            try:
                driver.execute_script(
                    "arguments[0].click();",
                    driver.find_element(By.CSS_SELECTOR, ".experience"))
                print(color.green('正在体验最新版本'), flush=True)
                if not turn_page(driver, '新泛雅'):
                    turn_page(driver, '课程')
                return choice_course(driver, course_name, speed, task_type,
                                     phone_number, _depth=1)
            except Exception:
                pass
        return False
    except Exception as r:
        log_event("ERROR", "course", f"未找到课程《{course_name}》", course=course_name,
                  error=str(r))
        print(color.red(f"未找到《{course_name}》这门课程，请检查名称是否正确，或手动选择你要刷课的课程，打开该课程后等待片刻"),
              flush=True)
        # 最多等 30 秒手动打开课程，避免无限卡死
        now_window_handles = len(driver.window_handles)
        start_url = driver.current_url
        for _ in range(30):
            if (len(driver.window_handles) != now_window_handles
                    or driver.current_url != start_url):
                time.sleep(1)
                return True
            time.sleep(1)
        print(color.red('等待手动打开课程超时，跳过该课程'), flush=True)
        return False

def new_find_mission(driver,speed):

    course_list=driver.find_element(By.CLASS_NAME,'list-four')
    #寻找正在学习中的课程
    all_course=course_list.find_elements(By.TAG_NAME,'li')
    for course in all_course:
        try:
            course.find_element(By.CSS_SELECTOR,"[class='list-status studying']").click()
            set_speed(speed, driver)
            return
        except NoSuchElementException:
            pass
    else:
        print(color.red('该页未找到正在学习中的课程，点击下一页'),flush=True)
        driver.find_element(By.CLASS_NAME,'arrow').click()
        time.sleep(2)
        new_find_mission(driver,speed)

PENDING_POINT_SELECTOR = '.catalog_tishi120'


_CAND_KEY_JS = """
var el = arguments[0];
var node = el;
for (var i = 0; i < 5 && node; i++) {
  var html = node.outerHTML || '';
  var m = html.match(/chapterId[=:'"\\\\s]+(\\d{5,})/i);
  var txt = (node.innerText || node.textContent || '').trim().slice(0, 60);
  if (m) return 'cid:' + m[1];
  if (node.tagName === 'LI' || node.tagName === 'A') {
    var act = (node.getAttribute('onclick') || '') + '|' + (node.getAttribute('href') || '');
    return (act !== '|' ? act.slice(0, 80) : txt);
  }
  node = node.parentElement;
}
return (el.innerText || '').trim().slice(0, 60);
"""


def _find_pending_point(driver, visited=None):
    """初版 .catalog_tishi120 定位；提供 visited 时跳过本次已处理过的任务点。"""
    visited_texts = (visited or {}).get('texts', set())

    def choose(els):
        if not els:
            return None
        if not visited_texts:
            return els[0]
        for el in els:
            try:
                ck = driver.execute_script(_CAND_KEY_JS, el) or ''
            except Exception:
                ck = ''
            if ck and ck not in visited_texts:
                return el
        return None

    try:
        el = choose(driver.find_elements(By.CSS_SELECTOR, PENDING_POINT_SELECTOR))
        if el is not None:
            return el, PENDING_POINT_SELECTOR, []
    except Exception:
        pass
    try:
        driver.switch_to.default_content()
        frames = driver.find_elements(By.TAG_NAME, 'iframe')
    except Exception:
        frames = []
    for idx, f in enumerate(frames):
        try:
            driver.switch_to.default_content()
            driver.switch_to.frame(f)
            el = choose(driver.find_elements(By.CSS_SELECTOR, PENDING_POINT_SELECTOR))
            if el is not None:
                return el, f'iframe[{idx}] {PENDING_POINT_SELECTOR}', [idx]
            subs = driver.find_elements(By.TAG_NAME, 'iframe')
            for j, sf in enumerate(subs):
                try:
                    driver.switch_to.frame(sf)
                    sels = choose(driver.find_elements(By.CSS_SELECTOR, PENDING_POINT_SELECTOR))
                    if sels is not None:
                        return sels, f'iframe[{idx}][{j}] {PENDING_POINT_SELECTOR}', [idx, j]
                except Exception:
                    continue
                finally:
                    try:
                        driver.switch_to.parent_frame()
                    except Exception:
                        pass
        except Exception:
            continue
    driver.switch_to.default_content()
    return None, None, None


def find_mission(driver, task_type, speed, course_name, visited=None):
    """按初版 V5 SE1 字节码还原的章节定位与未完成任务点点击流程。"""
    # 点击开始学习
    try:
        driver.find_element(By.CSS_SELECTOR, '[class="start-study readclosecoursepop"]').click()
    except Exception:
        pass
    experience(driver)
    # 点击「章节」导航（初版 nav_content 优先；兼容左侧菜单其它 class）
    nav_clicked = False
    try:
        elements = driver.find_elements(By.CLASS_NAME, 'nav_content')
        for element in elements:
            try:
                if (element.text or '').strip() == task_type:
                    element.click()
                    nav_clicked = True
                    break
            except Exception:
                continue
    except Exception:
        pass
    if not nav_clicked:
        try:
            driver.switch_to.default_content()
            ok = driver.execute_script("""
var els = document.querySelectorAll('li, a, div');
for (var i = 0; i < els.length; i++) {
  var t = (els[i].innerText || '').trim();
  if (t !== arguments[0]) continue;
  var childHas = false;
  var cs = els[i].querySelectorAll('li, a, div');
  for (var j = 0; j < cs.length; j++) {
    if ((cs[j].innerText || '').trim() === arguments[0]) { childHas = true; break; }
  }
  if (!childHas) { els[i].click(); return true; }
}
return false;
""", task_type)
            nav_clicked = bool(ok)
            log_event("INFO", "chapter", "JS 兜底点击章节导航", clicked=nav_clicked)
        except Exception:
            pass
    time.sleep(1.5)
    # 初版：切入第一个 iframe（新版泛雅为 frame_content-zj / studentcourse 目录容器）
    try:
        driver.switch_to.frame(driver.find_element(By.TAG_NAME, 'iframe'))
    except Exception:
        pass
    if task_type == '作业':
        return True

    # 目录加载有延迟：先自动轮询查找最多 10 秒，避免过早落入人工等待
    element = how = _ = None
    for _attempt in range(10):
        element, how, _ = _find_pending_point(driver, visited=visited)
        if element is not None:
            break
        # 若本轮已处理过任务点且目录上只剩已处理过的橙色标记，直接结束不再空等
        if visited and visited.get('texts') and _attempt >= 1:
            try:
                raw_els = driver.find_elements(By.CSS_SELECTOR, PENDING_POINT_SELECTOR)
            except Exception:
                raw_els = []
            if raw_els:
                log_event('INFO', 'chapter', '剩余橙色任务点均为本次已处理过的章节，停止重复进入',
                          course=course_name)
                print(color.yellow('剩余未完成任务点均为本次已处理过的章节（仅保存不提交会保留橙色标记），'
                                   '不再重复进入，本课程结束。'), flush=True)
                driver.switch_to.default_content()
                return False
        time.sleep(1)
    if element is None and visited and visited.get('texts'):
        driver.switch_to.default_content()
        log_event('INFO', 'chapter', '目录中无可新推进的任务点，课程结束', course=course_name)
        return False
    if element is None:
        # 初版：兼容旧的「公开课/继续教育」页面
        try:
            table = driver.find_element(By.CSS_SELECTOR, "[class='tabs font15 color333 fl']")
            table.find_elements(By.TAG_NAME, 'a')[2].click()
            time.sleep(1)
            new_find_mission(driver, speed)
            log_event("INFO", "chapter", "切换到全部知识点列表")
            return True
        except Exception:
            pass
        # 不立即退出：允许手动点进小节，程序检测到页面后自动接手（90 秒）
        print(color.yellow('未自动找到 .catalog_tishi120 未完成任务点。若页面已在目录中，'
                           '可手动点进有橙色任务点的小节，程序将自动接手（最多 90 秒）…'), flush=True)
        log_event("WARN", "chapter", "未找到 .catalog_tishi120，进入手动辅助等待",
                  url=driver.current_url)
        for _ in range(45):
            time.sleep(2)
            element, how, _ = _find_pending_point(driver)
            if element is not None:
                print(color.magenta('已检测到未完成任务点，自动继续'), flush=True)
                break
        if element is None:
            try:
                if page_message(driver, debug_on_empty=False):
                    print(color.magenta('当前已在任务页面，自动接手'), flush=True)
                    driver.switch_to.default_content()
                    return True
            except Exception:
                pass
            driver.switch_to.default_content()
            print(color.red('未找到未完成任务点，保留当前页面供查看'), flush=True)
            return False

    refresh_process(driver, course_name)
    print(color.magenta('已检测到未完成点'), flush=True)
    log_event("INFO", "chapter", "已检测到未完成任务点", course=course_name, selector=how)
    time.sleep(0.5)
    try:
        if visited is not None:
            ck = driver.execute_script(_CAND_KEY_JS, element) or ''
            if ck:
                visited.setdefault('texts', set()).add(ck)
        driver.execute_script("arguments[0].scrollIntoView();", element)
        set_speed(speed, driver)
        driver.execute_script("arguments[0].click();", element)
    except Exception as e:
        print(color.red(f'点击未完成任务点失败：{e}'), flush=True)
    time.sleep(1.5)
    driver.switch_to.default_content()
    return True


def refresh_process(driver,course_name):
    try:
        process_text=driver.find_element(By.CLASS_NAME, 'xs_head_name').text.strip()
        # 分别提取两个数字
        match = re.search(r'已完成任务点:\s*(\d+)/(\d+)', process_text)
        if match:
            done = int(match.group(1))  # 7
            total = int(match.group(2))  # 17
            save_process(course_name,done,total)
    except Exception as r:
        print(color.red(f'刷新进度失败'), flush=True)

def turn_page(driver,page_name):
    time.sleep(1)
    for handle in driver.window_handles:
        # print(len(driver.window_handles))
        # 先切换到该窗口
        driver.switch_to.window(handle)
        # 得到该窗口的标题栏字符串，判断是不是我们要操作的那个窗口
        if page_name in driver.title:
            # print(driver.title)
            # 如果是，那么这时候WebDriver对象就是对应的该该窗口，正好，跳出循环，
            return True
        else:
            continue
    return False

def fold(driver):
    """折叠侧边目录"""
    try:
        element = driver.find_element(By.XPATH, '//*[@id="selector"]/div[2]')
        element.click()
        time.sleep(1)
    except:
        pass

_GRAPH_FIND_JS = r"""
var nodes = document.querySelectorAll('div, a, li, section, span, p');
for (var i = 0; i < nodes.length; i++) {
  var e = nodes[i];
  var t = (e.innerText || '').trim();
  if (t.indexOf('章节知识图谱') >= 0 && t.length < 100) {
    e.setAttribute('data-xt-graph', '1');
    return t.slice(0, 60);
  }
}
return '';
"""


def finish_knowledge_graph(driver):
    """完成「章节知识图谱」任务点：定位卡片 → 点击展开/查看 → 停留模拟浏览。"""
    def probe(d):
        try:
            return d.execute_script(_GRAPH_FIND_JS) or ''
        except Exception:
            return ''

    reset_frame(driver)
    found_paths = []
    # 顶层
    txt = probe(driver)
    if txt:
        found_paths.append(([], txt))
    else:
        # 递归各 iframe
        try:
            infos = scan_frames(driver, max_depth=4, probe=probe)
        except Exception:
            infos = []
        for info in infos:
            if info.get('probe'):
                found_paths.append((info.get('path'), info['probe']))
                break

    if not found_paths:
        log_event("WARN", "graph", "未定位到章节知识图谱卡片")
        return False

    path, txt = found_paths[0]
    if path and not switch_frame_path(driver, path):
        reset_frame(driver)
        if not path:
            pass
    try:
        els = driver.find_elements(By.CSS_SELECTOR, '[data-xt-graph="1"]')
        if not els:
            reset_frame(driver)
            return False
        card = els[0]
        before_handles = list(driver.window_handles)
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", card)
        clicked_info = ''
        try:
            clicked_info = driver.execute_script("""
var card = arguments[0];
var all = card.querySelectorAll('a, span, div, button, i');
// 已处于展开状态（卡片里出现「收起」）时绝不再点收起，只做浏览即可
for (var j = 0; j < all.length; j++) {
  var tj = (all[j].innerText || all[j].textContent || '').trim();
  if (tj === '收起') {
    return 'ALREADY_EXPANDED';
  }
}
var best = null;
// 第一优先：文本精确为「展开」的最内层可点击元素；绝不匹配「收起」
for (var pass = 0; pass < 3 && !best; pass++) {
  for (var i = 0; i < all.length; i++) {
    var t = (all[i].innerText || all[i].textContent || '').trim();
    if (t.indexOf('收起') !== -1) continue;
    if (pass === 0 && t === '展开') { best = all[i]; break; }
    if (pass === 1 && (t.indexOf('点击展开') === 0) && t.length < 20) { best = all[i]; break; }
    if (pass === 2 && all[i].tagName === 'A' && t.length < 30) { best = all[i]; break; }
  }
}
if (!best) return 'NO_ENTRY';
best.click();
return (best.tagName || '') + ' | ' + (best.innerText || '').trim().slice(0, 25) + ' | href=' + (best.getAttribute('href') || '');
""", card) or ''
        except Exception as e:
            clicked_info = f'脚本点击异常: {e}'
        print(color.green(f'已点击章节知识图谱：{clicked_info}'), flush=True)
        log_event("INFO", "graph", "已点击章节知识图谱任务点", click_info=clicked_info)
        time.sleep(2)
        # 若点击后打开了新标签页/窗口：切换过去查看，再关闭它回到原页面继续
        new_handle = None
        try:
            after_handles = list(driver.window_handles)
            for h in after_handles:
                if h not in before_handles:
                    new_handle = h
                    break
        except Exception:
            new_handle = None
        view_driver = driver
        if new_handle is not None:
            try:
                driver.switch_to.window(new_handle)
                print(color.green('已切换到新打开的图谱页面进行查看'), flush=True)
            except Exception:
                new_handle = None
        for _ in range(8):
            time.sleep(1)
            try:
                view_driver.execute_script("window.scrollBy(0, 120);")
            except Exception:
                pass
        if new_handle is not None:
            try:
                driver.switch_to.window(new_handle)
                driver.close()
            except Exception:
                pass
            try:
                if before_handles:
                    driver.switch_to.window(before_handles[0])
            except Exception:
                pass
        reset_frame(driver)
        log_event("INFO", "graph", "章节知识图谱查看完成")
        return True
    except Exception as e:
        log_event("WARN", "graph", "处理章节知识图谱异常", error=str(e))
        return False
    finally:
        reset_frame(driver)


def set_speed(speed,driver):
    global condition
    if not condition:
        return
    print(color.blue(f'调节倍数为：{speed}X'), flush=True)
    try:
        speed=int(speed)-1
        # body = driver.find_element(By.TAG_NAME, 'div')
        # body.click()
        for i in range(int(speed)*10):
            pyautogui.press('d')
            action=ActionChains(driver)
            action.send_keys('d').perform()
            time.sleep(0.1)
        print(color.green('调节成功'), flush=True)
        condition=False
    except Exception as e:
        print(color.yellow(f'调节失败{e}'), flush=True)
        condition=True

def page_message(driver, debug_on_empty=True):
    """检测页面内容类型（递归扫描所有 iframe，兼容前端改版）。"""
    return scan_page_message(driver, debug_on_empty=debug_on_empty)

def _section_key(driver):
    """当前章节的稳定标识：优先 chapterId，其次顶层 URL 去掉时间戳参数。"""
    try:
        url = driver.current_url or ''
    except Exception:
        url = ''
    m = re.search(r'[?&](?:chapterId|chapterid)=([^&#]+)', url)
    if m:
        return 'chapter:' + m.group(1)
    try:
        driver.switch_to.default_content()
        frames_url = driver.execute_script(
            "var s=[];document.querySelectorAll('iframe').forEach(function(f){s.push(f.src||'');});return s.join(' ');"
        ) or ''
        m = re.search(r'[?&](?:chapterId|chapterid)=([^&#]+)', frames_url)
        if m:
            return 'chapter:' + m.group(1)
    except Exception:
        pass
    url = re.sub(r'([?&]t=)\d+', r'\1', url)
    return 'url:' + url


def _find_next_button(driver):
    """在当前文档与一层 iframe 内找 #prevNextFocusNext，返回 (元素, 是否顶层)。"""
    for in_frame in (False, True):
        try:
            driver.switch_to.default_content()
            if not in_frame:
                els = driver.find_elements(By.XPATH, '//*[@id="prevNextFocusNext"]')
                if els:
                    return els[0], True
            else:
                for f in driver.find_elements(By.TAG_NAME, 'iframe'):
                    try:
                        driver.switch_to.default_content()
                        driver.switch_to.frame(f)
                        els = driver.find_elements(By.XPATH, '//*[@id="prevNextFocusNext"]')
                        if els:
                            return els[0], False
                    except Exception:
                        continue
        except Exception:
            continue
    driver.switch_to.default_content()
    return None, False


def click_next_page(driver, pass_face):
    """点击下一节按钮；按钮不可用或点击后未离开本节时返回 False，防止末尾死循环。"""
    global error_num
    try:
        btn = None
        for _wait in range(5):
            btn, _ = _find_next_button(driver)
            if btn is not None:
                break
            time.sleep(1.5)
        if btn is None:
            print(color.red('未找到「下一节」按钮，结束本节循环'), flush=True)
            log_event('WARN', 'chapter', '未找到下一节按钮，停止翻页')
            return False

        before_key = _section_key(driver)
        state = driver.execute_script("""
var el = arguments[0];
if (!el) return 'missing';
var st = window.getComputedStyle(el);
var p = el.parentElement;
var pst = p ? window.getComputedStyle(p) : st;
if (el.disabled || el.classList.contains('disabled') || el.classList.contains('btnDisabled') ||
    st.display === 'none' || st.visibility === 'hidden' || st.pointerEvents === 'none' ||
    (pst.pointerEvents === 'none' && st.opacity !== '' && parseFloat(st.opacity) < 0.6)) {
    return 'disabled';
}
return (st.display === 'none') ? 'disabled' : 'ok';
""", btn)
        if state == 'disabled':
            print(color.red('🎉 「下一节」按钮已不可点击，本课程已到末尾'), flush=True)
            log_event('SUCCESS', 'chapter', '下一节按钮不可用，判定课程已到最后')
            return False

        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", btn)
        driver.execute_script("arguments[0].click();", btn)
        error_num = 0
        time.sleep(0.8)
        # 确认离开本节可能弹出的确认框
        try:
            confirm_btn = driver.find_element(By.XPATH, '//*[@id="mainid"]/div[1]/div/div[3]/a[2]')
            driver.execute_script("arguments[0].click();", confirm_btn)
        except Exception:
            pass

        # 最多等 5 秒确认章节确实跳转；未跳转说明已是最后一节或按钮无效
        for _ in range(10):
            time.sleep(0.5)
            if _section_key(driver) != before_key:
                return True
        log_event('INFO', 'chapter', '点击下一节后章节未发生变化，判定已到最后',
                  section=before_key, url=driver.current_url)
        print(color.yellow('点击下一节后页面未跳转（可能已到最后一节），结束本节循环'), flush=True)
        return False
    except Exception as e:
        log_event('WARN', 'chapter', '点击下一节异常，结束本节循环', error=str(e))
        return False

def run(driver,choice,course_name,API,lock_screen,pass_face,video_title_choice,
        discussion_choice,after_finish_question,pass_vido,speed,visited=None):
    # ---- nffl1.1 看门狗：心跳 + 无进展检测 ----
    from core.watchdog import HeartbeatMonitor, NoProgressDetector

    def _on_stuck(reason):
        """卡死恢复：刷新当前页面并重置帧上下文，让循环继续。"""
        print(color.red(f'[看门狗] 尝试自动恢复：刷新页面'), flush=True)
        try:
            driver.switch_to.default_content()
            driver.refresh()
            time.sleep(3)
            delete_face_popup(driver, pass_face)
            fold(driver)
            log_event("SUCCESS", "watchdog", "自动恢复完成（已刷新页面）", reason=reason)
        except Exception as e:
            log_exception("watchdog", "自动恢复失败", e, reason=reason)

    wd = HeartbeatMonitor(timeout=180, on_stuck=_on_stuck, name="run")
    wd.start()
    stall = NoProgressDetector(max_misses=8, name="run")

    try:
        _run_loop(driver, choice, course_name, API, lock_screen, pass_face,
                  video_title_choice, discussion_choice, after_finish_question,
                  pass_vido, speed, wd, stall, visited=visited)
    finally:
        wd.stop()


def _run_loop(driver,choice,course_name,API,lock_screen,pass_face,video_title_choice,
              discussion_choice,after_finish_question,pass_vido,speed,wd,stall,visited=None):
    from core.pause_control import wait_if_paused
    if visited is None:
        visited = {'keys': set(), 'texts': set()}
    processed_pass = {}   # 章节标识 -> 已完整执行轮数
    graph_done = set()    # 已查看过知识图谱的章节标识，避免反复折叠/展开

    def _pause_log(msg):
        print(color.yellow(msg), flush=True)
        log_event("WARN" if '暂停刷课' in msg and '已暂停' in msg else "INFO",
                  "app", msg, course=course_name)

    while True:
        cond=True
        wd.beat("loop-start")
        # 支持「暂停/继续刷课」：暂停期间持续心跳，避免看门狗误触发
        wait_if_paused(beat=lambda stage: wd.beat(stage), log=_pause_log)
        delete_face_popup(driver,pass_face)
        # nffl1.1：移除多开后不再需要章节占用检查，单 worker 直接处理每页
        if True:
            wd.beat("detect-page")
            print(color.green('正在检测页面内容'), flush=True)
            page_message_dict = {}
            skey = _section_key(driver)
            visited.setdefault('keys', set()).add(skey)
            # 同一节已经完整跑过一轮仍停在本节：不再重复刷题（仅保存不提交会一直有橙色标记）
            if processed_pass.get(skey, 0) >= 1:
                log_event("INFO", "chapter", "本节已完成一轮处理，不再重复执行，尝试进入下一节",
                          course=course_name, section=skey)
                print(color.yellow('本节已处理过，直接跳转下一节（避免仅保存模式下重复刷题）'), flush=True)
                driver.switch_to.default_content()
                if not click_next_page(driver, pass_face) or _section_key(driver) == skey:
                    print(color.green('全部可推进的章节已处理完毕，本课程刷课结束'), flush=True)
                    log_event("SUCCESS", "chapter", "已到最后一节或本节已处理完成，结束本课程", course=course_name)
                    break
                continue
            # 页面 switch / 模块加载有延迟：最多重试 5 次再判定“无法识别”
            for _attempt in range(5):
                page_message_dict = page_message(driver, debug_on_empty=(_attempt == 4))
                if page_message_dict:
                    break
                if _attempt == 0:
                    log_event("INFO", "page", "页面内容未就绪，等待模块加载…")
                time.sleep(1.2)
            skey = _section_key(driver)
            visited.setdefault('keys', set()).add(skey)
            if len(page_message_dict)==0:
                print(color.red('该页面无法识别'),flush=True)
                log_action("page", "页面无法识别，准备点击下一页继续",
                           course=course_name)
                log_event("ERROR", "page", "该页面无法识别（已保存现场快照）",
                          course=course_name)
                stall.no_progress("页面无法识别")
                if not click_next_page(driver, pass_face):
                    print(color.green('已到最后页面，本课程结束'), flush=True)
                    log_event("SUCCESS", "chapter", "无法识别页后到达末尾，课程结束", course=course_name)
                    break
            else:
                stall.progress("识别到页面内容")
                wd.beat("page-identified")
                print(color.green(f'该页面含有{list(page_message_dict.keys())}'),flush=True)
                log_event("INFO", "page", f"识别到页面内容: {'/'.join(page_message_dict.keys())}",
                          course=course_name, types=list(page_message_dict.keys()))
                log_action("page", "选择处理分支",
                           types=list(page_message_dict.keys()),
                           course=course_name)
                if '文本' in page_message_dict.keys():
                    # 新版内联正文页：没有可播放模块，滚动一屏后继续下一页
                    try:
                        reset_frame(driver)
                        enter_chapter_frame(driver)
                        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                        time.sleep(1)
                        driver.execute_script("window.scrollTo(0, 0);")
                        log_action("page", "内联正文页已滚动，准备下一页")
                    except Exception as e:
                        log_action("page", "内联正文页滚动失败", error=str(e))
                if 'ppt' in page_message_dict.keys():
                    try:
                        log_event("INFO", "ppt", "开始处理 PPT/PDF")
                        __ppt(driver,course_name)
                        log_event("SUCCESS", "ppt", "PPT/PDF 处理完成")
                    except Exception as e:
                        log_exception("ppt", "处理 PPT 失败", e, course=course_name)
                if '直播' in page_message_dict.keys():
                    try:
                        log_event("INFO", "live", "开始处理直播")
                        watch_live(driver,page_message_dict['直播'],course_name)
                    except Exception as e:
                        log_exception("live", "处理直播失败", e, course=course_name)
                if '音频' in page_message_dict.keys():
                    try:
                        log_event("INFO", "audio", "开始处理音频")
                        play_audio(driver,page_message_dict['音频'],course_name)
                        log_event("SUCCESS", "audio", "音频处理完成")
                    except Exception as e:
                        log_exception("audio", "处理音频失败", e, course=course_name)
                if '讨论' in page_message_dict.keys():
                    if discussion_choice!='跳过讨论':
                        try:
                            log_event("INFO", "discussion", "开始处理讨论")
                            finish_discussion(driver,API,page_message_dict['讨论'],discussion_choice,course_name)
                        except Exception as e:
                            log_exception("discussion", "处理讨论失败", e, course=course_name)
                    else:
                        print(color.yellow(f'您已选择{discussion_choice}'), flush=True)

                if '阅读' in page_message_dict.keys():
                    try:
                        log_event("INFO", "reading", "开始处理阅读")
                        reading(driver,page_message_dict['阅读'],course_name)
                    except Exception as e:
                        log_exception("reading", "处理阅读失败", e, course=course_name)
                if '章节知识图谱' in page_message_dict.keys():
                    if skey in graph_done:
                        log_event("INFO", "graph", "本节知识图谱已查看过，跳过重复展开", section=skey)
                    else:
                        try:
                            log_event("INFO", "graph", "开始处理章节知识图谱", course=course_name)
                            if finish_knowledge_graph(driver):
                                graph_done.add(skey)
                            log_event("SUCCESS", "graph", "章节知识图谱处理完成")
                        except Exception as e:
                            log_exception("graph", "处理章节知识图谱失败", e, course=course_name)
                if '视频' in page_message_dict.keys():
                    try:
                        log_event("INFO", "video", "开始处理视频")
                        wd.beat("video-start")
                        study_page(driver,course_name,lock_screen,API,video_title_choice,pass_vido,speed,pass_face,
                                   heartbeat=lambda stage: wd.beat(stage))
                    except Exception as e:
                        log_exception("video", "处理视频失败，刷新页面重试", e, course=course_name)
                        driver.refresh()
                        print(color.red('出错了，刷新一下'),flush=True)
                        cond=False
                if '测验' in page_message_dict.keys():
                    if choice!='不刷题':
                        try:
                            log_event("INFO", "quiz", "开始处理章节测验", course=course_name)
                            finish_quiz(driver, course_name, API, choice,after_finish_question)
                        except Exception as e:
                            log_exception("quiz", "处理章节测验失败", e, course=course_name)
                    else:
                        print(color.yellow('您已选择不刷题，即将跳过测试题'),flush=True)
                        log_event("INFO", "quiz", "已选择不刷题，跳过测验")
        processed_pass[skey] = processed_pass.get(skey, 0) + 1
        visited.setdefault('keys', set()).add(skey)
        driver.switch_to.default_content()
        wd.beat("before-next-page")
        if cond:
            print(color.green('跳转下一页'), flush=True)
            if not click_next_page(driver, pass_face):
                print(color.green('🎉 本课程可推进章节已全部处理完成！'), flush=True)
                log_event("SUCCESS", "course", f"《{course_name}》章节推进完毕", course=course_name)
                break
            stall.progress("翻页成功")
        else:
            delete_face_popup(driver,pass_face)
            fold(driver)
        time.sleep(1)

def start_browser(browser, driver_path, speed):
    """nffl1.0：用 Playwright 启动浏览器（经 core.pw_shim 兼容层返回 Selenium 风格 driver）。

    Playwright 不再需要独立的 webdriver 驱动文件，也不再受驱动版本匹配困扰。
    - 优先用系统已安装的 Edge/Chrome（channel），失败回退到 Playwright 自带 Chromium。
    - 复用用户当前登录 profile：设置页浏览器选 "复用登录态(Edge)" / "复用登录态(Chrome)" 时，
      用 launch_persistent_context 加载系统用户数据目录，天然带上 Cookie，免去登录。
    """
    from playwright.sync_api import sync_playwright

    reuse_profile = browser in ('复用登录态(Edge)', '复用登录态(Chrome)', 'profile', 'reuse')
    log_event("INFO", "browser", f"准备启动浏览器（Playwright）", browser=browser,
              speed=speed, reuse_profile=reuse_profile)
    print(color.green('启动浏览器中（Playwright）...'), flush=True)

    pw = sync_playwright().start()
    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--disable-popup-blocking",
        "--autoplay-policy=no-user-gesture-required",
        "--disable-web-security",
    ]
    channel = None
    if browser == 'chrome' or browser == '复用登录态(Chrome)':
        channel = 'chrome'
    elif browser in ('edge', '复用登录态(Edge)', ''):
        channel = 'msedge'

    try:
        if reuse_profile:
            # 复用系统登录态：用固定 user_data_dir，首次需在该浏览器登录一次学习通
            profile_dir = os.path.join(os.getcwd(), 'cache', 'pw-profile',
                                       'chrome' if channel == 'chrome' else 'edge')
            os.makedirs(profile_dir, exist_ok=True)
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=profile_dir, headless=False, channel=channel,
                args=launch_args, viewport={"width": 1920, "height": 1080},
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            from core.pw_shim import WebDriver
            driver = WebDriver(ctx.browser, ctx, page)
        else:
            try:
                browser_obj = pw.chromium.launch(headless=False, channel=channel, args=launch_args)
            except Exception:
                # 系统浏览器 channel 不可用时回退到 Playwright 自带 Chromium
                log_event("WARN", "browser", "系统浏览器启动失败，回退自带 Chromium")
                browser_obj = pw.chromium.launch(headless=False, args=launch_args)
            ctx = browser_obj.new_context(viewport={"width": 1920, "height": 1080})
            page = ctx.new_page()
            from core.pw_shim import WebDriver
            driver = WebDriver(browser_obj, ctx, page)
    except Exception as e:
        log_exception("browser", "浏览器启动失败", e, browser=browser)
        raise

    driver.implicitly_wait(2)
    try:
        driver.set_page_load_timeout(90)
    except Exception:
        pass
    log_event("SUCCESS", "browser", "浏览器已启动（Playwright）",
              browser="chromium", channel=channel or "bundled", reuse_profile=reuse_profile)
    return driver

def main(browser, driver_path, phone_number, password, choice, course_lst,API,after_finish_question,
         lock_screen,speed, task_type,homework,pass_face,video_title_choice,discussion_choice,pass_vido,
         keep_browser_open=True):
    started = time.time()
    log_event("INFO", "app", "开始执行刷课任务",
              courses=course_lst, browser=browser, task_type=task_type,
              choice=choice, speed=speed)
    driver = start_browser(browser, driver_path,speed)
    # time.sleep(20)
    try:
        login_study(driver, phone_number, password)
        for idx, course_name in enumerate(course_lst, 1):
            log_event("INFO", "course", f"开始处理第 {idx}/{len(course_lst)} 门课程《{course_name}》",
                      course=course_name, index=idx, total=len(course_lst))
            try:
                if not choice_course(driver, course_name, speed, task_type, phone_number):
                    log_event("WARN", "course", "课程定位失败，跳过该课程", course=course_name)
                    continue
                try:
                    _cur_title, _cur_url = driver.title, driver.current_url
                except Exception:
                    _cur_title, _cur_url = '', ''
                if 'i.chaoxing.com/base' not in _cur_url and course_name in _cur_title:
                    pass  # 已处于课程窗口，避免 turn_page 误切走
                elif not turn_page(driver, course_name):
                    log_event("WARN", "course", "未找到标题匹配的课程窗口，使用当前窗口继续",
                              course=course_name, url=_cur_url, title=_cur_title)
                experience(driver)
                delete_face_popup(driver,pass_face,course_name)

                visited = {'keys': set(), 'texts': set()}
                if find_mission(driver,task_type,speed,course_name,visited=visited):
                    if task_type=='作业':
                        do_work(driver,course_name,homework,API,choice)
                        log_event("SUCCESS", "course", f"《{course_name}》作业处理完成",
                                  course=course_name)
                        return
                    turn_page(driver, '学生学习页面')

                    delete_face_popup(driver,pass_face)
                    fold(driver)
                    pyautogui.hotkey('ctrl', 'm')
                    run(driver, choice, course_name, API, lock_screen, pass_face,video_title_choice,discussion_choice,
                        after_finish_question,pass_vido,speed,visited=visited)
                    log_event("SUCCESS", "course", f"《{course_name}》处理完成",
                              course=course_name)
            except Exception as e:
                log_exception("course", f"处理课程《{course_name}》时出错，继续下一门", e,
                              course=course_name)
                print(color.red(f'处理《{course_name}》出错：{e}'), flush=True)
            finally:
                # 保留当前页面与浏览器窗口，便于出错后直观确认程序停在哪一步
                try:
                    log_event("INFO", "course", "课程处理结束，保留当前页面",
                              course=course_name, url=driver.current_url,
                              title=driver.title)
                except Exception:
                    pass
    finally:
        if not keep_browser_open:
            log_event("INFO", "app", "按设置自动关闭浏览器并结束任务",
                      elapsed=round(time.time() - started, 1))
            print(color.green('任务结束，按设置自动关闭浏览器窗口…'), flush=True)
            try:
                driver.quit()
            except Exception:
                pass
            return
        log_event("SUCCESS", "app", "全部课程处理结束（按设置保留浏览器窗口）",
                  elapsed=round(time.time() - started, 1))
        # 不调用 driver.quit()；worker 驻留以保持 Playwright 连接，避免退出时关闭浏览器。
        # 用户点「结束刷课」或关闭浏览器窗口后即退出。
        print(color.yellow('刷课任务已完成，已按设置保留浏览器窗口供查看；'
                           '看完后点「结束刷课」或关闭浏览器即可退出程序任务。'), flush=True)
        log_event("INFO", "app", "浏览器保留中，worker 驻留等待手动结束")
        while True:
            time.sleep(5)
            try:
                if not driver.window_handles:
                    break
            except Exception:
                break


def extract_browser_versions(error_text):
    """从错误信息中提取浏览器和驱动版本"""

    versions = {
        'driver_supported_version': None,  # 驱动支持的版本
        'browser_version': None,  # 浏览器当前版本
        'browser_type': None  # 浏览器类型
    }

    # 模式1: 匹配ChromeDriver/EdgeDriver支持的版本
    # 兼容两种格式:
    # 1. This version of ChromeDriver only supports Chrome version 140
    # 2. This version of EdgeDriver only supports Microsoft Edge version 120
    driver_pattern = r'This version of (ChromeDriver|Microsoft Edge WebDriver) only supports (?:Chrome|Microsoft Edge) version (\d+)'
    driver_match = re.search(driver_pattern, error_text)

    if driver_match:
        versions['browser_type'] = driver_match.group(1).replace('Driver', '')
        versions['driver_supported_version'] = driver_match.group(2)

    # 模式2: 匹配当前浏览器版本
    # 兼容多种格式:
    # 1. Current browser version is 143.0.7499.193
    # 2. Current Microsoft Edge version is 120.0.2210.91
    browser_pattern = r'Current (?:browser|Microsoft Edge) version is ([\d.]+)'
    browser_match = re.search(browser_pattern, error_text)

    if browser_match:
        versions['browser_version'] = browser_match.group(1)

    return versions

def parse_versions_from_text(error_text):
    """从文本中解析版本信息的完整函数"""

    # 提取版本信息
    versions = extract_browser_versions(error_text)

    # 打印结果
    print(color.red("=" * 50))
    print("版本信息分析结果:")
    print("=" * 50)

    if versions['browser_type']:
        print(f"浏览器类型: {versions['browser_type']}")

    if versions['driver_supported_version']:
        print(f"驱动支持版本: {versions['driver_supported_version']}")

    if versions['browser_version']:
        print(f"浏览器当前版本: {versions['browser_version']}")

    # 给出建议
    print("\n" + "=" * 50)
    print("问题诊断和建议:")
    print("=" * 50)

    if versions['browser_type'] and versions['driver_supported_version'] and versions['browser_version']:
        driver_ver = int(versions['driver_supported_version'])
        browser_main_ver = int(versions['browser_version'].split('.')[0])

        if browser_main_ver > driver_ver:
            print(f"版本不兼容: {versions['browser_type']}浏览器版本(v{browser_main_ver})过高，"
                  f"但驱动仅支持到v{driver_ver}")
            print(f"📋 解决方案:")
            print(f"  1. 下载{versions['browser_type']}Driver {browser_main_ver}的版本")
            print(f"  2. 或降级{versions['browser_type']}浏览器到{driver_ver}版本")
        elif browser_main_ver < driver_ver:
            print(f"⚠️  浏览器版本(v{browser_main_ver})可能过旧")
            print(f"📋 建议: 更新{versions['browser_type']}浏览器到最新版本")
        else:
            print(f"✅ 版本匹配: {versions['browser_type']}浏览器和驱动版本一致")

    print("\n相关下载链接:")
    if versions['browser_type'] == 'Chrome':
        print("  • 谷歌驱动: https://chromedriver.chromium.org/")
        print("  • Chrome浏览器: https://www.google.com/chrome/")
    elif versions['browser_type'] == 'Microsoft Edge Web':
        print("  • Edge驱动: https://developer.microsoft.com/en-us/microsoft-edge/tools/webdriver/")
        print("  • Edge浏览器: https://www.microsoft.com/edge")
    print('\n具体操作步骤见用户须知')

    return versions

def _mask_phone(phone):
    phone = str(phone or '')
    return phone[:3] + '****' + phone[-4:] if len(phone) >= 7 else (phone or '未填写')


def run_main():
    logger = init_worker_log("worker")
    started = time.time()
    log_event("INFO", "app", "worker 进程启动",
              version=logger.name, frozen=bool(getattr(sys, "frozen", False)),
              cwd=os.getcwd(), argv=sys.argv, python=sys.version.split()[0])
    try:
        # 凭证读取统一走 ConfigManager：自动解密 DPAPI 加密存储的 password / API 字段
        from core.config_manager import ConfigManager
        account_info = ConfigManager().load_account()
        if not account_info.get('phone_number'):
            raise ValueError("账号未填写：请在【设置】页填写手机号和密码并保存")
        if not account_info.get('cour') or not any(str(c).strip() for c in account_info.get('cour')):
            raise ValueError("课程未填写：请在【设置】页填写课程名称并保存")
        # 去重保序：旧设置页可能把同一门课保存两次
        account_info['cour'] = list(dict.fromkeys(
            [str(c).strip() for c in (account_info.get('cour') or []) if str(c).strip()]))
        log_event("INFO", "config", "读取账号配置成功",
                  account=_mask_phone(account_info.get('phone_number')),
                  courses=account_info.get('cour'),
                  browser=account_info.get('browser'),
                  speed=account_info.get('speed'),
                  choice=account_info.get('choice'),
                  task_type=account_info.get('task_type'))
        # 恢复 DeepSeek AI 答题：将解密后的 API_KEY 传入刷课内核
        keep_raw = account_info.get('keep_browser_open', True)
        keep_browser = str(keep_raw).lower() not in ('false', '0', '否', 'no')
        main(account_info['browser'], '', account_info['phone_number'], account_info['password'],
             account_info['choice'], account_info['cour'], account_info.get('API_KEY', ''),
             account_info['after_finish_question'],
             account_info['lock_screen'],account_info['speed'],account_info['task_type'],account_info['homework'],
             account_info['pass_face'],account_info['video_title_choice'],account_info['discussion_choice'],
             account_info['pass_vido'], keep_browser_open=keep_browser)
        log_event("SUCCESS", "app", "worker 任务结束",
                  elapsed=round(time.time() - started, 1))
    except NoSuchWindowException as e:
        log_exception("app", "浏览器窗口意外关闭", e)
        print(color.red('❌ 窗口意外关闭'),flush=True)
    except SessionNotCreatedException as e:
        error_msg = traceback.format_exc()
        log_exception("app", "浏览器/驱动版本不兼容，创建会话失败", e)
        send_error(
            "\n程序运行出错，请查看【报错日志】页与【帮助】页排查\n" + error_msg)
        # 执行分析
        result = parse_versions_from_text(error_msg)

    except WebDriverException as e:
        if 'ERR_INTERNET_DISCONNECTED' in str(e) or 'ERR_NAME_NOT_RESOLVED' in str(e):
            log_exception("app", "网络未连接", e)
            print(color.red('❌ 你网都没连，请先连接网络后再运行'),flush=True)
        else:
            log_exception("app", "WebDriver 异常", e)
            print(color.red('❌ 出错了，具体原因请前往错误日志查看'),flush=True)
            error_msg = traceback.format_exc()
            send_error("\n程序运行出错，请查看【报错日志】页与【帮助】页排查\n"+error_msg)
    except PermissionError as e:
        log_exception("app", "权限不足", e)
        print(color.red('请关闭该窗口后，再右键点击刷课程序用管理员权限打开'))
    except Exception as e:
        error_msg = traceback.format_exc()
        log_exception("app", "程序运行出错", e)
        send_error("\n程序运行出错，请查看【报错日志】页与【帮助】页排查\n"+error_msg)
        print(color.red('❌ 出错了，具体原因请前往错误日志查看'),flush=True)
    finally:
        log_event("INFO", "app", "worker 进程退出",
                  elapsed=round(time.time() - started, 1))

if __name__ == '__main__':
    run_main()
