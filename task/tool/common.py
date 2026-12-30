from core.pw_shim import By
from task.tool import color
from task.tool.frames import (
    enter_chapter_frame, scan_frames, switch_frame_path, reset as reset_frame,
    no_implicit_wait,
)
import time
import ast
import json

class Common:
    def __init__(self,driver,iframe_element,type,course_name):
        self.course_name = course_name
        self.type=type
        self.driver=driver
        self.iframe_element = iframe_element
        # 兼容 #iframe / knowledge-cards / 无章节 frame 的模板
        enter_chapter_frame(self.driver)
        self.iframes = self._find_iframes(iframe_element)
        if not self.iframes:
            # 回退：递归扫描所有 frame，找 src 特征或元素特征
            self.iframes = self._scan_iframes(iframe_element)
        num = len(self.iframes)
        print(color.green(f'{self.type}数量：{num}'),flush=True)

    def _find_iframes(self, selector):
        try:
            return self.driver.find_elements(By.CSS_SELECTOR, selector)
        except Exception:
            return []

    def _scan_iframes(self, selector):
        """在整页所有 frame 里找匹配 selector 的 iframe。"""
        selectors = [s.strip() for s in (selector or "").split(",") if s.strip()]
        selectors.append('[src*="/ananas/modules/"]')
        def probe(driver):
            for sel in selectors:
                try:
                    if driver.find_elements(By.CSS_SELECTOR, sel):
                        return True
                except Exception:
                    continue
            return False
        found = []
        try:
            for info in scan_frames(self.driver, max_depth=3, probe=probe):
                if not info.get("probe"):
                    continue
                if switch_frame_path(self.driver, info["path"]):
                    found.extend(self._find_iframes(selector))
        except Exception:
            pass
        reset_frame(self.driver)
        return found

    def check_audio_finished(self):
        # 检查任务点是否已完成
        # 定位到该元素的上一级（父元素）
        parent_element = self.iframe.find_element(By.XPATH, "..")
        # 获取 parent_element 的class值
        parent_element_class = parent_element.get_attribute("class")
        if parent_element_class == 'ans-attach-ct ans-job-finished':
            print(color.green(f"该{self.type}已完成"), flush=True)
            return True
        else:
            # print(color.green("该音频未完成"), flush=True)
            return False

    def check_exist_mission(self):
        # 定位到该元素的所有兄弟元素
        all_elements = self.iframe.find_elements(By.XPATH,  "preceding-sibling::* | following-sibling::*")
        for element in all_elements:
            class_attr = element.get_attribute("class") or ""
            if 'ans-job-icon ' in class_attr:
                print(color.green(f"该{self.type}存在任务点"), flush=True)
                return True
        print(color.green(f"该{self.type}不存在任务点"), flush=True)
        return False
    def main(self):
        num=0
        # 标记本次调用已处理过的 iframe，避免同一页重复进入同一个测验
        done_mark = []
        for iframe in self.iframes:
            reset_frame(self.driver)
            enter_chapter_frame(self.driver)
            # 重新在当前章节 frame 中按索引定位最新 iframe 句柄，防止 DOM 重绘后句柄错位/失效
            try:
                fresh = self._find_iframes(self.iframe_element) or self.iframes
                if 0 <= num < len(fresh):
                    iframe = fresh[num]
            except Exception:
                pass
            self.iframe = iframe
            num+=1
            try:
                key_id = iframe.get_attribute('src') or iframe.get_attribute('id') or str(num)
            except Exception:
                key_id = str(num)
            if key_id in done_mark:
                continue
            done_mark.append(key_id)

            # 检测是否存在任务点
            try:
                has_point = self.check_exist_mission()
                if not has_point and self.type == '测验':
                    # 部分课程的章节测验没有 ans-job-icon 任务点标记，
                    # 但确实是当前页面的测验；不能因此跳过。
                    print(color.yellow('该测验未检测到任务点标记，仍尝试作答'), flush=True)
                elif not has_point:
                    continue
                # 检查任务点是否已完成（无任务点标记时通常返回 False）
                if self.check_audio_finished():
                    continue
            except Exception:
                # 元素句柄失效（页面重渲染）时继续下一个
                continue
            # 滚动到
            try:
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block:'center'});",
                    self.iframe.find_element(By.XPATH, "preceding-sibling::div[1]"))
            except Exception:
                pass
            print(color.green(f'开始第{num}个{self.type}'), flush=True)
            self.start()
            print(color.green(f'第{num}个{self.type}已完成'), flush=True)
            save_record(self.driver, self.course_name, time, iframe, self.type)
    def start(self):
        pass

def turn_page(driver,page_name):
    #获取当前所有窗口的名称
    try:
        current_window_handle = driver.title
        if page_name in current_window_handle:
            return 'True'
    except:
        pass
    # 遍历所有窗口句柄
    for handle in driver.window_handles:
        # 先切换到该窗口
        driver.switch_to.window(handle)
        # 得到该窗口的标题栏字符串，判断是不是我们要操作的那个窗口
        if page_name in driver.title:
            # 如果是，那么这时候WebDriver对象就是对应的该该窗口，正好，跳出循环，
            return True
    return False
def save_record(driver, course_name, time, iframe, typ):
    save_process(course_name)
    if typ!='测验':
        try:
            reset_frame(driver)
            try:
                element = driver.find_element(By.CLASS_NAME, 'prev_title')
            except Exception:
                enter_chapter_frame(driver)
                element = driver.find_element(By.CLASS_NAME, 'prev_title')
            title = element.get_attribute('title')
            reset_frame(driver)
            enter_chapter_frame(driver)
            try:
                data = json.loads(iframe.get_attribute("data"))
            except Exception:
                data = {}
            name = data.get('name', data.get('title', data.get('bookname', '')))
            with open(fr'task\record\《{course_name}》的刷课记录.txt', 'a', encoding='utf-8') as f:
                f.write(
                    f'已刷完:《{title}》章节中的{typ}:<{name}>，完成时间：{time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time()))}\n\n')
            print(color.green('已保存进度'), flush=True)
        except:
            print(color.red('保存进度失败'), flush=True)
def save_process(course_name,done=0,total=0):
    try:
        with open('task/tool/course_process.json', 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
        data = {}
    try:
        num_list=data.get(course_name,'')
        if num_list!='' and done==0 and isinstance(num_list, (list, tuple)) and len(num_list) >= 2:
            data[course_name]=[num_list[0]+1,num_list[1]]
        elif total!=0:
            data[course_name]=[done,total]
            print(color.green(f'已保存进度：{done}/{total}'), flush=True)
        with open('task/tool/course_process.json', 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    except Exception:
        pass

