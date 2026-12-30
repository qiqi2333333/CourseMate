"""暂停/恢复刷课控制：通过标志文件在 GUI 与 worker 子进程之间同步状态。

相比信号/子进程消息，文件标志在 Windows 下简单可靠，且 worker 重启后不会残留暂停态
（GUI 启动新任务时会主动清除）。
"""
import os
import time

_FLAG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         'task', 'tool', 'pause.flag')


def is_paused() -> bool:
    return os.path.exists(_FLAG_PATH)


def set_paused(paused: bool) -> bool:
    if paused:
        os.makedirs(os.path.dirname(_FLAG_PATH), exist_ok=True)
        with open(_FLAG_PATH, 'w', encoding='utf-8') as f:
            f.write('1')
        return True
    if os.path.exists(_FLAG_PATH):
        try:
            os.remove(_FLAG_PATH)
        except OSError:
            pass
    return False


def wait_if_paused(beat=None, log=None, driver=None) -> bool:
    """若处于暂停状态则阻塞等待恢复；返回是否经历过暂停。"""
    if not is_paused():
        return False
    if log is not None:
        try:
            log('已暂停刷课（点击「继续刷课」恢复）')
        except Exception:
            pass
    # 尝试暂停页面视频，避免暂停期间继续播放
    if driver is not None:
        try:
            driver.execute_script(
                "document.querySelectorAll('video').forEach(v => v.pause());")
        except Exception:
            pass
    while is_paused():
        if beat is not None:
            try:
                beat('paused')
            except Exception:
                pass
        time.sleep(1)
    if log is not None:
        try:
            log('已恢复刷课')
        except Exception:
            pass
    return True
