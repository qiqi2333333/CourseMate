# -*- coding: utf-8 -*-
"""Playwright 驱动的 Selenium 兼容层（课伴 CourseMate）

目的
----
让原有基于 Selenium 的业务代码只改 import 路径即可迁移到 Playwright，
避免逐行改写数百处调用带来的回归风险。

暴露与 selenium 同名同语义的 API：
  - By / 异常类 / ActionChains / WebDriverWait / expected_conditions
  - webdriver.Chrome / webdriver.Edge（返回本兼容层的 WebDriver）
  - WebDriver: find_element(s) / execute_script / switch_to / get / refresh /
    implicitly_wait / window_handles / current_url / title / page_source /
    get_cookies / add_cookie / delete_all_cookies / save_screenshot / quit 等
  - WebElement: click / send_keys / text / get_attribute / is_displayed /
    clear / find_element(s)

底层差异的处理
--------------
* Selenium 的 find_element 找不到会抛异常；Playwright 的 locator 是惰性的，
  这里在第一步就检查 count()，找不到即抛 NoSuchElementException。
* execute_script 的 "arguments[0]" 是 Selenium 把参数注入 JS 的语法；
  Playwright 的 evaluate 只接受单参数，这里把多参数打包成一个 list，并把
  脚本里的 arguments[N] 改写为 __args__[N] 后包装成箭头函数执行。
* switch_to.frame 接受 locator / element / name / id；Playwright 用 frame_locator，
  这里维护一个"当前 frame 上下文栈"，find_element 都在栈顶 frame 内查找。
* alert 用 Playwright dialog 事件 + 手动应答模拟。
"""
from __future__ import annotations

import re
import time as _time
from typing import Any

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# --------------------------------------------------------------------------- 异常
class WebDriverException(Exception):
    pass

class NoSuchElementException(WebDriverException):
    pass

class NoSuchWindowException(WebDriverException):
    pass

class NoSuchDriverException(WebDriverException):
    pass

class SessionNotCreatedException(WebDriverException):
    pass

class ElementNotInteractableException(WebDriverException):
    pass

class ElementClickInterceptedException(WebDriverException):
    pass

class NoAlertPresentException(WebDriverException):
    pass

class StaleElementReferenceException(WebDriverException):
    pass

class TimeoutException(WebDriverException):
    pass


# --------------------------------------------------------------------------- By
class By:
    ID = "id"
    XPATH = "xpath"
    CLASS_NAME = "class name"
    CSS_SELECTOR = "css selector"
    TAG_NAME = "tag name"
    NAME = "name"
    LINK_TEXT = "link text"
    PARTIAL_LINK_TEXT = "partial link text"


def _to_playwright_selector(by: str, value: str) -> str:
    if by == By.ID:
        return f"#{_css_escape(value)}"
    if by == By.CLASS_NAME:
        # 复合 class（含空格）转成连续 .class.class
        return "".join("." + _css_escape(c) for c in str(value).split())
    if by == By.NAME:
        return f'[name="{value}"]'
    if by == By.TAG_NAME:
        return str(value)
    if by == By.XPATH:
        return f"xpath={value}"
    if by == By.LINK_TEXT:
        return f'text="{value}"'
    if by == By.PARTIAL_LINK_TEXT:
        return f'text={value}'
    return str(value)  # css selector 默认


def _css_escape(s: str) -> str:
    # 用 CSS.escape 语义：这里对常见特殊字符做转义，ID/class 一般无特殊字符
    return re.sub(r"([^a-zA-Z0-9_\-])", r"\\\1", str(s))


# --------------------------------------------------------------------------- WebElement
class WebElement:
    """包装 Playwright Locator，暴露 Selenium WebElement 的常用方法。"""

    def __init__(self, locator, driver: "WebDriver"):
        self._locator = locator
        self._driver = driver

    # --- 属性 ---
    @property
    def text(self) -> str:
        try:
            return self._locator.inner_text(timeout=1500)
        except PWTimeout:
            return ""

    def get_attribute(self, name: str):
        try:
            val = self._locator.get_attribute(name, timeout=1500)
            if val is not None:
                return val
            # Selenium 的 get_attribute('value') 读 DOM 属性，Playwright 需 input_value
            if name in ("value", "checked", "selected"):
                try:
                    return self._locator.input_value(timeout=800)
                except Exception:
                    pass
            return val
        except PWTimeout:
            return None

    def is_displayed(self) -> bool:
        try:
            return self._locator.is_visible(timeout=1500)
        except PWTimeout:
            return False

    def is_selected(self) -> bool:
        try:
            return self._locator.is_checked(timeout=1500)
        except Exception:
            return False

    def click(self):
        try:
            self._locator.click(timeout=4000)
        except Exception:
            # 被遮挡时用 JS 强制点击，贴近 Selenium 的 JS click 行为
            self._driver._js_click(self._locator)

    def send_keys(self, *keys):
        text = "".join(str(k) for k in keys)
        try:
            self._locator.fill(text, timeout=3000)
        except Exception:
            try:
                self._locator.press_sequentially(text, timeout=3000)
            except Exception:
                # 特殊键（如 'd' 'a' 倍速调节）走键盘
                for k in keys:
                    self._driver._page.keyboard.press(str(k))

    def clear(self):
        try:
            self._locator.fill("", timeout=2000)
        except Exception:
            pass

    def submit(self):
        self._locator.press("Enter")

    def find_element(self, by, value):
        sel = _to_playwright_selector(by, value)
        loc = self._locator.locator(sel)
        if loc.count() == 0:
            raise NoSuchElementException(f"no such element: {by}={value}")
        return WebElement(loc.first, self._driver)

    def find_elements(self, by, value):
        sel = _to_playwright_selector(by, value)
        loc = self._locator.locator(sel)
        return [WebElement(loc.nth(i), self._driver) for i in range(loc.count())]

    @property
    def location(self):
        box = self._locator.bounding_box()
        return {"x": box["x"], "y": box["y"]} if box else {"x": 0, "y": 0}

    @property
    def size(self):
        box = self._locator.bounding_box()
        return {"width": box["width"], "height": box["height"]} if box else {"width": 0, "height": 0}


# --------------------------------------------------------------------------- SwitchTo
class _Alert:
    def __init__(self, driver: "WebDriver", text: str):
        self._driver = driver
        self.text = text or ""

    def accept(self):
        self._driver._pending_dialog_action = "accept"

    def dismiss(self):
        self._driver._pending_dialog_action = "dismiss"


class SwitchTo:
    def __init__(self, driver: "WebDriver"):
        self._driver = driver

    def frame(self, frame_reference):
        """frame_reference 可以是 WebElement / name(str) / index(int)。
        解析成 Playwright Frame 对象压栈，find_element 在栈顶 frame 内查找。"""
        d = self._driver
        frame = None
        if isinstance(frame_reference, WebElement):
            try:
                handle = frame_reference._locator.element_handle()
                frame = handle.content_frame() if handle else None
            except Exception:
                frame = None
        elif isinstance(frame_reference, int):
            frames = [f for f in d._page.frames if f != d._page.main_frame]
            if 0 <= frame_reference < len(frames):
                frame = frames[frame_reference]
        else:
            name = str(frame_reference)
            try:
                frame = d._page.frame(name=name)
            except Exception:
                frame = None
            # Selenium 语义补充：按当前上下文中的 id / name 属性匹配 <iframe>/<frame>
            # （新版泛雅外层容器常为 id="frame_content-zj"，初版代码里 switch_to.frame('iframe') 需能回退）
            if frame is None:
                try:
                    loc = d._locator_in_context(
                        "css selector",
                        f'iframe[name="{name}"], iframe[id="{name}"], frame[name="{name}"], frame[id="{name}"]')
                    if loc.count() > 0:
                        h = loc.first.element_handle()
                        frame = h.content_frame() if h else None
                except Exception:
                    frame = None
            if frame is None:
                try:
                    frame = d._page.frame(url=lambda u: name in str(u))
                except Exception:
                    frame = None
            # 通用名称 'iframe' 未命中时回退到当前上下文第一个子 iframe
            if frame is None and name.lower() == 'iframe':
                try:
                    loc = d._locator_in_context("css selector", 'iframe, frame')
                    if loc.count() > 0:
                        h = loc.nth(0).element_handle()
                        frame = h.content_frame() if h else None
                except Exception:
                    frame = None
        if frame is None:
            # 找不到也压一个 None，保持栈深度与 parent_frame 对称
            d._frame_stack.append(None)
        else:
            d._frame_stack.append(frame)

    def default_content(self):
        self._driver._frame_stack = []

    def parent_frame(self):
        if self._driver._frame_stack:
            self._driver._frame_stack.pop()

    def window(self, handle):
        self._driver._activate_window(handle)

    @property
    def alert(self):
        d = self._driver
        if not d._last_dialog_text:
            raise NoAlertPresentException("no alert present")
        return _Alert(d, d._last_dialog_text)



# --------------------------------------------------------------------------- WebDriver
class WebDriver:
    def __init__(self, browser, context, page):
        self._browser = browser
        self._context = context
        self._page = page
        self._frames_context = None  # playwright BrowserContext 保持引用
        self._frame_stack = []
        self._windows = [page]
        self._window_handles = [self._make_handle(id(page))]
        self._current_handle = self._window_handles[0]
        self._implicit_wait_ms = 2000
        self.switch_to = SwitchTo(self)
        self._last_dialog_text = ""
        self._pending_dialog_action = None
        self.capabilities = {
            "browserName": "chromium",
            "browserVersion": getattr(browser, "version", ""),
        }
        # dialog 处理：记录文本，等到 accept/dismiss 调用时应答
        self._dialog = None
        page.on("dialog", self._on_dialog)

    def _on_dialog(self, dialog):
        # Playwright 的 dialog 必须在事件回调里同步处理，否则页面会挂起。
        # 这里默认 accept（贴近业务里绝大多数 alert.accept 的意图），记录文本供读取。
        self._dialog = dialog
        self._last_dialog_text = dialog.message or ""
        try:
            if self._pending_dialog_action == "dismiss":
                dialog.dismiss()
            else:
                dialog.accept()
        except Exception:
            pass
        self._pending_dialog_action = None

    @staticmethod
    def _make_handle(seed) -> str:
        return f"pw-{abs(hash(seed))}"

    def _activate_window(self, handle):
        if handle in self._window_handles:
            idx = self._window_handles.index(handle)
            self._page = self._windows[idx]
            self._current_handle = handle

    def _sync_windows(self):
        """把 context.pages 同步到 window_handles（新标签页出现时）。"""
        pages = self._context.pages
        for p in pages:
            if p not in self._windows:
                self._windows.append(p)
                self._window_handles.append(self._make_handle(id(p)))

    def find_element(self, by, value):
        # 用当前 frame 上下文构造 locator
        loc = self._locator_in_context(by, value)
        try:
            cnt = loc.count()
        except Exception:
            cnt = 0
        if cnt == 0:
            raise NoSuchElementException(f"no such element: {by}={value}")
        return WebElement(loc.first, self)

    def find_elements(self, by, value):
        loc = self._locator_in_context(by, value)
        try:
            cnt = loc.count()
        except Exception:
            cnt = 0
        return [WebElement(loc.nth(i), self) for i in range(cnt)]

    def _locator_in_context(self, by, value):
        sel = _to_playwright_selector(by, value)
        frame = self._current_frame()
        return frame.locator(sel)

    def _js_click(self, locator):
        try:
            locator.evaluate("el => el.click()")
        except Exception:
            pass

    def execute_script(self, script: str, *args):
        # 把 Selenium 的 arguments[N] 改写为 Playwright 的 __args__[N]
        if args:
            converted = re.sub(r"\barguments\s*\[\s*(\d+)\s*\]", r"__args__[\1]", script)
            wrapped = "(__args__) => { %s }" % converted
            # 元素参数转成底层 locator 的 elementHandle
            play_args = []
            for a in args:
                if isinstance(a, WebElement):
                    try:
                        play_args.append(a._locator.element_handle())
                    except Exception:
                        play_args.append(None)
                else:
                    play_args.append(a)
            try:
                return self._current_frame().evaluate(wrapped, play_args)
            except Exception:
                try:
                    return self._page.evaluate(wrapped, play_args)
                except Exception:
                    return None
        else:
            wrapped = "() => { %s }" % script
            try:
                return self._current_frame().evaluate(wrapped)
            except Exception:
                return None

    def _current_frame(self):
        # 栈顶是最近 switch_to.frame 进入的 Frame；None 表示下钻失败，退回 main
        for f in reversed(self._frame_stack):
            if f is not None:
                return f
        return self._page.main_frame

    # --- 导航/属性 ---
    def get(self, url):
        self._page.goto(url, timeout=90000)

    @property
    def current_url(self):
        return self._page.url

    @property
    def title(self):
        return self._page.title()

    @property
    def page_source(self):
        return self._page.content()

    def refresh(self):
        self._page.reload()

    def back(self):
        self._page.go_back()

    def implicitly_wait(self, seconds):
        self._implicit_wait_ms = int(seconds * 1000)
        self._page.set_default_timeout(self._implicit_wait_ms)

    def set_page_load_timeout(self, seconds):
        self._page.set_default_navigation_timeout(int(seconds * 1000))

    def maximize_window(self):
        try:
            self._page.set_viewport_size({"width": 1920, "height": 1080})
        except Exception:
            pass

    def save_screenshot(self, path):
        self._page.screenshot(path=path)

    def get_cookies(self):
        return self._context.cookies()

    def add_cookie(self, cookie):
        self._context.add_cookies([cookie])

    def delete_all_cookies(self):
        self._context.clear_cookies()

    @property
    def window_handles(self):
        self._sync_windows()
        return list(self._window_handles)

    @property
    def current_window_handle(self):
        return self._current_handle

    def close(self):
        self._page.close()
        if self._current_handle in self._window_handles:
            idx = self._window_handles.index(self._current_handle)
            self._window_handles.pop(idx)
            if idx < len(self._windows):
                self._windows.pop(idx)
        if self._windows:
            self._page = self._windows[0]
            self._current_handle = self._window_handles[0] if self._window_handles else ""

    def quit(self):
        try:
            self._context.close()
        except Exception:
            pass
        try:
            self._browser.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- webdriver 工厂
class _WebDriverFactory:
    """模拟 selenium.webdriver 模块：webdriver.Chrome() / webdriver.Edge()。"""

    def __init__(self):
        self._pw = None

    def _launch(self, browser_type="chromium", options=None, profile_dir=None, headless=False):
        if self._pw is None:
            self._pw = sync_playwright().start()
        browser_type_obj = getattr(self._pw, browser_type)
        launch_kwargs = {"headless": headless}
        # 从 options.arguments 提取常见启动参数
        if options is not None:
            args = getattr(options, "arguments", []) or []
            launch_kwargs["args"] = list(args)
        browser = browser_type_obj.launch(**launch_kwargs)
        if profile_dir:
            context = browser.new_context(
                viewport={"width": 1920, "height": 1080},
                storage_state=None,
            )
        else:
            context = browser.new_context(viewport={"width": 1920, "height": 1080})
        page = context.new_page()
        return WebDriver(browser, context, page)

    def Chrome(self, service=None, options=None, **kwargs):
        return self._launch("chromium", options)

    def Edge(self, service=None, options=None, **kwargs):
        return self._launch("chromium", options)

    def chromium(self):
        return self._pw.chromium if self._pw else None


webdriver = _WebDriverFactory()


class Options:
    """模拟 selenium webdriver Options（只保留 arguments/add_argument）。"""

    def __init__(self):
        self.arguments = []
        self._extensions = []

    def add_argument(self, arg):
        self.arguments.append(arg)

    def add_extension(self, path):
        self._extensions.append(path)


# --------------------------------------------------------------------------- ActionChains
class ActionChains:
    def __init__(self, driver: WebDriver):
        self._driver = driver
        self._keys = []

    def send_keys(self, *keys):
        for k in keys:
            self._keys.append(str(k))
        return self

    def perform(self):
        for k in self._keys:
            try:
                self._driver._page.keyboard.press(k)
            except Exception:
                pass
        self._keys = []
        return self


# --------------------------------------------------------------------------- WebDriverWait / EC
class WebDriverWait:
    def __init__(self, driver: WebDriver, timeout, poll_frequency=0.5):
        self._driver = driver
        self._timeout = timeout
        self._poll = poll_frequency

    def until(self, method, message=""):
        deadline = _time.time() + self._timeout
        while _time.time() < deadline:
            try:
                result = method(self._driver)
                if result:
                    return result
            except Exception:
                pass
            _time.sleep(self._poll)
        raise TimeoutException(message or "wait timeout")

    def until_not(self, method, message=""):
        deadline = _time.time() + self._timeout
        while _time.time() < deadline:
            try:
                if not method(self._driver):
                    return True
            except Exception:
                return True
            _time.sleep(self._poll)
        raise TimeoutException(message or "wait timeout")


class expected_conditions:
    @staticmethod
    def presence_of_element_located(locator):
        def _pred(driver):
            try:
                return driver.find_element(*locator)
            except NoSuchElementException:
                return False
        return _pred

    @staticmethod
    def element_to_be_clickable(locator):
        def _pred(driver):
            try:
                el = locator if isinstance(locator, WebElement) else driver.find_element(*locator)
                return el if el.is_displayed() else False
            except Exception:
                return False
        return _pred


EC = expected_conditions
