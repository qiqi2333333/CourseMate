# Copyright (c) 2025 Mortal004
# All rights reserved.
# This software is provided for non-commercial use only.
# For more information, see the LICENSE file in the root directory of this project.
"""视频播放模块 —— 以初版 V5 SE1 简洁逻辑为主体（用户实测稳定）

保留初版清晰的 iframe 层级与任务点遍历方式，仅做最小适配与防卡保护：
1. selenium 导入替换为项目 Playwright 兼容层 core.pw_shim；
2. 修复初版「DeepSeek AI 答完视频题后又执行随机作答」的覆盖问题；
3. 进度显示文本为空时兜底读取 <video>.currentTime，并设最长等待上限防死循环；
4. 兼容 study_page 的 heartbeat 回调并接入暂停/恢复刷课。
"""
import json
import time
import ast
import itertools

from core.pw_shim import NoAlertPresentException, ActionChains, By
import pyautogui

from task.tool.DeepSeekAsk import DeepSeekAsk
from task.tool import color
from task.tool.common import save_record
from task.tool.face import delete_face_popup

drag_progress_condition = True


def _fmt_time(sec):
    try:
        sec = int(float(sec))
    except Exception:
        return ''
    if sec < 0:
        return ''
    m, s = divmod(sec, 60)
    return f'{m}:{s:02d}'


def _seconds_of(text):
    try:
        parts = [int(x) for x in str(text).strip().split(':')]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
    except Exception:
        pass
    return 0


def _try_play(driver):
    try:
        driver.execute_script("var v=document.querySelector('video'); if(v){v.play();}")
    except Exception:
        pass
    for sel in ('.vjs-big-play-button', '.vjs-play-control.vjs-paused'):
        try:
            driver.find_element(By.CSS_SELECTOR, sel).click()
        except Exception:
            pass


def click_video_progress_end(driver, pass_vido):
    global drag_progress_condition
    if pass_vido and drag_progress_condition:
        print(color.green('尝试拖动视频进度条'), flush=True)
        driver.execute_script("""
                    var video = document.querySelector('video');
                    if (video) {
                        video.currentTime = video.duration;
                    }
                """)
        drag_progress_condition = False


def generate_combinations_list(input_list):
    n = len(input_list)
    if n == 3:
        triple = [input_list.copy()]
        pairs = [list(combo) for combo in itertools.combinations(input_list, 2)]
        return triple + pairs
    elif n == 4:
        quadruple = [input_list.copy()]
        pairs = [list(combo) for combo in itertools.combinations(input_list, 2)]
        triples = [list(combo) for combo in itertools.combinations(input_list, 3)]
        return quadruple + triples + pairs
    else:
        return [input_list]


def check_internet(driver):
    try:
        internet_choice = driver.find_element(By.CSS_SELECTOR, "[class='ans-vjserrdisplay-opts']")
        choice_list = internet_choice.find_elements(By.CSS_SELECTOR, "[name='ans-vjserrdisplay-opt']")
        for choice in choice_list:
            choice.click()
    except Exception:
        pass


def _letters_to_opt_text(ans_list, options_txt):
    """把 ['A','B'] 转成对应的完整选项文本，避免 'A' 作为子串误匹配英文选项。"""
    import re as _re
    out = []
    for a in ans_list or []:
        s = str(a).strip()
        if options_txt and _re.fullmatch(r'[A-Za-z]', s):
            idx = ord(s.upper()) - ord('A')
            if 0 <= idx < len(options_txt):
                out.append(options_txt[idx])
                continue
        out.append(s)
    return out


def get_answer(API, question, typ, options=None):
    import ast, re
    from task.tool import question_cache as qcache
    from core.pause_control import wait_if_paused
    wait_if_paused(log=lambda m: print(color.yellow(m), flush=True))
    opts = list(options or [])
    mtype = re.search(r'单选题|多选题|判断题', str(typ) or '')
    typ_clean = mtype.group(0) if mtype else str(typ)

    cached = qcache.lookup(typ_clean, question, opts if opts else None)
    if cached:
        print(color.green(f'视频题目命中题库缓存，直接作答（答案：{cached}）'), flush=True)
        return _letters_to_opt_text(cached, opts)
    try:
        raw = DeepSeekAsk(API, question + ('\n' + str(opts) if opts else ''), typ_clean)
    except Exception as e:
        print(f'答题时出错了{e}', flush=True)
        return []
    ans = []
    if isinstance(raw, list):
        ans = [str(x).strip() for x in raw if str(x).strip()]
    elif isinstance(raw, str) and raw and raw != '[]':
        m = re.search(r'\[(.*)\]', raw, re.S)
        try:
            parsed = ast.literal_eval(m.group(0) if m else raw)
            if isinstance(parsed, list):
                ans = [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            ans = [p.strip() for p in re.split(r'[/／]', raw) if p.strip()]
    letters = [a.upper() if re.fullmatch(r'[A-Za-z]', a) else a for a in ans]
    if letters:
        qcache.save(typ_clean, question, opts if opts else None, letters)
    # 统一返回选项完整文本列表，保证下游字符串包含判断准确
    if opts and all(re.fullmatch(r'[A-Za-z]', str(a).strip()) for a in letters):
        return _letters_to_opt_text(letters, opts)
    return ans if ans else raw


def finish_video_question(options_txt, options, answer, question_type):
    answer_num = []
    option_num = 0
    if not answer:
        return
    if question_type == '单选题' or question_type == '判断题':
        for option in options_txt:
            if str(answer[0]) in option:
                break
            option_num += 1
        answer_num.append(option_num)
    elif question_type == '多选题':
        if len(answer) == 1:
            lst = answer[0]
        else:
            lst = answer
        for option in options_txt:
            for ans in lst:
                if str(ans) in option:
                    answer_num.append(option_num)
            option_num += 1
        answer_num = list(set(answer_num))
    for ans in answer_num:
        if ans >= len(options):
            continue
        checked = options[ans].find_elements(By.CSS_SELECTOR, '[checked="checked"]')
        if not checked:
            options[ans].click()
            time.sleep(1)


def check_video_question(driver, API, video_title_choice):
    try:
        element = driver.find_element(By.CLASS_NAME, 'tkTopic')
        print(color.yellow('已检测到视频中有题目'), flush=True)
        question_title = element.find_element(By.CLASS_NAME, 'tkItem_title').text
        try:
            question_type = element.find_element(By.CLASS_NAME, 'tkTopic_type').text
        except Exception:
            question_type = element.find_element(By.CLASS_NAME, 'tkTopic_title').text
        options = element.find_element(By.CLASS_NAME, 'tkItem_ul')
        options = options.find_elements(By.TAG_NAME, 'li')
        options_txt = [option.text for option in options]
        submit = element.find_element(By.ID, 'videoquiz-submit')
        if video_title_choice == 'DeepSeek AI':
            from core.pause_control import wait_if_paused
            wait_if_paused(log=lambda m: print(color.yellow(m), flush=True))
            answer = get_answer(API, question_title, question_type, options=options_txt)
            if isinstance(answer, str):
                try:
                    answer = ast.literal_eval(answer)
                except Exception:
                    answer = [answer]
            if not answer or answer == ['[]']:
                print(color.red('答题失败,无答案'), flush=True)
            else:
                from core.pause_control import wait_if_paused
                wait_if_paused(log=lambda m: print(color.yellow(m), flush=True))
                finish_video_question(options_txt, options, answer, question_type)
                submit.click()
        elif video_title_choice != '不刷题':
            try:
                if question_type == '单选题' or question_type == '判断题':
                    for option in options:
                        option.click()
                        submit.click()
                elif question_type == '多选题':
                    answer_lost = generate_combinations_list(options)
                    last_ans_set = set()
                    for answer in answer_lost:
                        now_ans_set = set(answer)
                        different_elements = now_ans_set ^ last_ans_set
                        for option in different_elements:
                            option.click()
                        last_ans_set = now_ans_set
                        submit.click()
            except Exception:
                pass
        try:
            continue_learn = element.find_element(By.ID, 'videoquiz-continue')
            continue_learn.click()
        except Exception:
            pass
        try:
            return_video = driver.find_element(By.CSS_SELECTOR, '[class="bntWhiteBorder ans-videoquiz-back fr"]')
            return_video.click()
        except Exception:
            pass
    except Exception:
        return


def _back_to_video_frame(driver, vido_iframe):
    driver.switch_to.default_content()
    driver.switch_to.frame('iframe')
    driver.switch_to.frame(vido_iframe)


def check_vido_play(driver, last_time, current_time, speed, pass_face, vido_iframe):
    global b, pause_start_time
    try:
        with open(r'task/tool/account_info.json', 'r', encoding='utf-8-sig') as f:
            account_info = json.load(f)
    except Exception:
        account_info = {}
    if last_time == current_time and current_time != '':
        pause_duration = time.time() - pause_start_time
        b += 1
        if pause_duration >= 2 and b != 3:
            try:
                print(color.red('当前视频播放被暂停,点击继续播放'), flush=True)
                driver.find_element(By.CSS_SELECTOR,
                                    '[class="vjs-play-control vjs-control vjs-button vjs-paused"]').click()
            except Exception:
                print(color.red('点击失败'), flush=True)
                driver.switch_to.default_content()
                delete_face_popup(driver, pass_face)
                _back_to_video_frame(driver, vido_iframe)
            pause_start_time = time.time()
        elif b == 3 and int(speed) >= 2:
            try:
                if int(speed) > 2:
                    print(color.red('当前视频已被设置不能调节高倍数，现在将倍数调至2倍'), flush=True)
                    new_speed = 2
                    account_info['speed'] = '2'
                else:
                    new_speed = 1
                    print(color.red('当前视频已被设置不能调节高倍数，现在将倍数调至1倍'), flush=True)
                    account_info['speed'] = '1'
                for j in range(int(int(speed) - new_speed) * 10):
                    pyautogui.press('a')
                    action = ActionChains(driver)
                    action.send_keys('a').perform()
                    time.sleep(0.1)
                print(color.green('调节成功'), flush=True)
                try:
                    driver.find_element(By.CSS_SELECTOR,
                                        '[class="vjs-play-control vjs-control vjs-button vjs-paused"]').click()
                except Exception:
                    print(color.yellow('点击播放失败'), flush=True)
            except Exception:
                pass
            try:
                with open(r'task/tool/account_info.json', 'w', encoding='utf-8') as fil:
                    json.dump(account_info, fil)
            except Exception:
                pass
        elif b == 3 and int(speed) == 1:
            # 不直接抛异常导致整页刷新死循环，改为重新尝试播放
            print(color.red('视频连续未播放，重新尝试播放'), flush=True)
            _try_play(driver)
            b = 0
            pause_start_time = time.time()
    else:
        pause_start_time = 0
        b = 0


def check_vido_finish(driver, i, time_start, total_time, vido_iframe, lock_screen, API,
                      video_title_choice, speed, pass_face, heartbeat=None):
    from core.pause_control import wait_if_paused
    global b, pause_start_time
    last_time = 0
    h = 0
    max_wait = _seconds_of(total_time) + 900  # 防卡死上限：视频时长 + 15 分钟
    while True:
        wait_if_paused(
            beat=(lambda stage: heartbeat(stage)) if heartbeat else None,
            log=lambda m: print(color.yellow(m), flush=True))
        time.sleep(1)
        if heartbeat:
            try:
                heartbeat("video-playing")
            except Exception:
                pass
        if time.time() - time_start > max_wait:
            print(color.red('当前视频等待超时，跳过继续下一个'), flush=True)
            break
        driver.switch_to.default_content()
        driver.switch_to.frame('iframe')
        elements2 = driver.find_elements(By.CLASS_NAME, 'ans-job-icon-clear ')
        if i >= len(elements2):
            elements2 = driver.find_elements(By.CLASS_NAME, 'ans-job-icon-clear')
        if i >= len(elements2):
            time.sleep(2)
            continue
        element2 = elements2[i]
        try:
            parent_element2 = element2.find_element(By.XPATH, "..")
            parent_element2_class = parent_element2.get_attribute("class") or ""
            txt = element2.get_attribute('aria-label') or ""
        except Exception:
            txt = ''
            parent_element2_class = ''
        if txt == '任务点已完成' or 'ans-attach-ct ans-job-finished' in parent_element2_class:
            print(color.green(f'已完成第{i + 1}个视频'), flush=True)
            time_end = time.time()
            print(color.green('总共耗费了%.2f秒.' % (time_end - time_start)), flush=True)
            break
        else:
            _back_to_video_frame(driver, vido_iframe)
            check_internet(driver)
            check_video_question(driver, API, video_title_choice)
            current_time = ''
            try:
                element = driver.find_element(By.CLASS_NAME, 'vjs-current-time-display')
                current_time = (element.text or '').strip()
            except Exception:
                pass
            if not current_time:
                cur = driver.execute_script("var v=document.querySelector('video'); return v ? v.currentTime : -1;")
                if isinstance(cur, (int, float)) and cur >= 0:
                    current_time = _fmt_time(cur)
            check_vido_play(driver, last_time, current_time, speed, pass_face, vido_iframe)
            last_time = current_time
            if current_time == total_time and current_time != '':
                if h == 0:
                    h += 1
                    try:
                        print(color.yellow('视频已播放完毕，但任务点仍未完成，开始重播'), flush=True)
                        driver.find_element(By.CSS_SELECTOR,
                                            '[class="vjs-play-control vjs-control vjs-button vjs-paused vjs-ended"]').click()
                    except Exception:
                        print(color.red('点击失败'), flush=True)
                else:
                    print(color.green(f'已完成第{i + 1}个视频'), flush=True)
                    time_end = time.time()
                    print(color.green('总共耗费了%.2f秒.' % (time_end - time_start)), flush=True)
                    break
            if lock_screen:
                pyautogui.move(20, 0)
                pyautogui.move(-20, 0)
    return True


def study_page(driver, course_name, lock_screen, API, video_title_choice, pass_vido, speed, pass_face,
               heartbeat=None):
    global drag_progress_condition
    driver.switch_to.default_content()
    driver.switch_to.frame('iframe')
    try:
        elements1 = driver.find_elements(By.CLASS_NAME, 'ans-job-icon-clear ')
        print(color.magenta(f'已检测到{len(elements1)}个视频包含有任务点'), flush=True)
    except Exception:
        pyautogui.scroll(-250)
        print(color.green('视频已完成,点击下一节'), flush=True)
        return

    for i in range(len(elements1)):
        drag_progress_condition = True
        try:
            elements1 = driver.find_elements(By.CLASS_NAME, 'ans-job-icon-clear ')
        except Exception:
            pass
        if i >= len(elements1):
            break
        element1 = elements1[i]
        try:
            parent_element = element1.find_element(By.XPATH, "..")
            parent_element_class = parent_element.get_attribute("class") or ''
            txt = element1.get_attribute('aria-label') or ''
        except Exception:
            txt = ''
            parent_element_class = ''
        if txt == '任务点未完成' and 'ans-attach-ct' in parent_element_class:
            try:
                vido_iframe = element1.find_element(By.XPATH, "following-sibling::iframe[1]")
            except Exception:
                print(color.red(f'第{i + 1}个任务点旁未找到视频 iframe，跳过'), flush=True)
                continue
            driver.execute_script("arguments[0].scrollIntoView();", vido_iframe)
            driver.switch_to.frame(vido_iframe)
            print(color.green(f'开始播放第{i + 1}个视频'), flush=True)
            time_start = time.time()
            _try_play(driver)
            # 点击我知道了
            driver.switch_to.default_content()
            delete_face_popup(driver, pass_face)
            _back_to_video_frame(driver, vido_iframe)

            try:
                element = driver.find_element(By.CLASS_NAME, 'writeNote_vid_blue')
                element.click()
            except Exception:
                pass
            try:
                print(color.blue('调节音量'), flush=True)
                element = driver.find_element(By.XPATH, '//*[@id="video"]/div[6]/div[6]')
                element.click()
                print(color.green('调节成功'), flush=True)
            except Exception:
                print(color.yellow('未找到音量，或已经调节'), flush=True)

            time.sleep(1)
            try:
                element = driver.find_element(By.CLASS_NAME, 'vjs-duration-display')
                total_time = element.text
            except Exception:
                total_time = ''
            if total_time == '' or total_time == '0:00':
                dur = driver.execute_script("var v=document.querySelector('video'); return v ? v.duration : 0;")
                total_time = _fmt_time(dur) if dur and dur > 0 else '1'
            print(color.green(f'该视频总时长为：{total_time}'), flush=True)
            click_video_progress_end(driver, pass_vido)
            print(color.yellow('请不要将窗口最小化，这有可能导致脚本异常\n视频播放完毕会自动跳转\n正在观看视频中……'), flush=True)
            driver.switch_to.default_content()
            driver.switch_to.frame('iframe')
            b = 0
            pause_start_time = 0
            try:
                check_vido_finish(driver, i, time_start, total_time, vido_iframe, lock_screen, API,
                                  video_title_choice, speed, pass_face, heartbeat=heartbeat)
                save_record(driver, course_name, time, vido_iframe, '视频')
            except Exception as e:
                print(color.red(f'第{i + 1}个视频处理异常，继续下一个：{e}'), flush=True)
        driver.switch_to.default_content()
        driver.switch_to.frame('iframe')
    print(color.green('所有视频均已完成'), flush=True)
