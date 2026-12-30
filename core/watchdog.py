# -*- coding: utf-8 -*-
"""看门狗与卡死检测（课伴 CourseMate）

背景
----
刷课主循环 run() 是 while True，视频/页面识别偶发卡住时没有任何全局超时兜底，
只能靠用户手动停止。本模块提供两层保护：

1. HeartbeatMonitor：worker 主循环周期性 beat()，独立后台线程检测心跳间隔。
   超过 timeout 秒没心跳即判定卡死，触发 on_stuck 回调（刷新页面 / 结束进程）。
2. NoProgressDetector：检测连续多少次循环没有任何"有效进展"（翻页/完成任务点），
   超过阈值触发恢复动作。

设计原则
--------
* 所有方法异常兜底，看门狗本身绝不能让主流程崩溃。
* 后台线程 daemon=True，主进程退出不阻塞。
* 心跳用单调时钟 time.monotonic()，不受系统时间调整影响。
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from core.run_log import log_event, log_exception


class HeartbeatMonitor:
    """后台线程监控心跳间隔，超时触发回调。

    用法：
        wd = HeartbeatMonitor(timeout=180, on_stuck=lambda reason: driver.refresh())
        wd.start()
        ...
        while True:
            wd.beat(stage="page")   # 每轮循环打点
            ...
        wd.stop()
    """

    def __init__(self, timeout: float = 180.0,
                 on_stuck: Optional[Callable[[str], None]] = None,
                 check_interval: float = 5.0,
                 name: str = "worker"):
        self.timeout = float(timeout)
        self.on_stuck = on_stuck
        self.check_interval = float(check_interval)
        self.name = name
        self._last_beat = time.monotonic()
        self._stage = "init"
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._stuck_fired = False
        self._lock = threading.Lock()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._last_beat = time.monotonic()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"watchdog-{self.name}")
        self._thread.start()
        log_event("INFO", "watchdog", "看门狗已启动",
                  timeout=self.timeout, check_interval=self.check_interval)

    def stop(self):
        self._stop.set()
        log_event("INFO", "watchdog", "看门狗已停止")

    def beat(self, stage: str = ""):
        """主循环每轮调用，刷新心跳。stage 用于卡死时定位卡在哪一步。"""
        with self._lock:
            self._last_beat = time.monotonic()
            if stage:
                self._stage = stage
            self._stuck_fired = False

    def reset(self):
        """完全重置（换课程/换页面时调用）。"""
        self.beat("reset")

    def is_stuck(self) -> bool:
        with self._lock:
            return (time.monotonic() - self._last_beat) > self.timeout

    def elapsed(self) -> float:
        with self._lock:
            return time.monotonic() - self._last_beat

    def _run(self):
        while not self._stop.wait(self.check_interval):
            try:
                elapsed = self.elapsed()
                if elapsed > self.timeout and not self._stuck_fired:
                    with self._lock:
                        self._stuck_fired = True
                        stage = self._stage
                    reason = f"心跳超时 {int(elapsed)}s（阈值 {int(self.timeout)}s），卡在: {stage}"
                    log_event("ERROR", "watchdog", "检测到卡死", reason=reason)
                    print(f"[看门狗] {reason}", flush=True)
                    if self.on_stuck:
                        try:
                            self.on_stuck(reason)
                        except Exception as e:
                            log_exception("watchdog", "卡死回调执行失败", e)
            except Exception as e:
                log_exception("watchdog", "看门狗线程异常", e)


class NoProgressDetector:
    """检测连续无进展的循环次数。

    progress() 表示有进展（翻页成功、完成任务点），reset() 换阶段时清零。
    no_progress() 表示这一轮无进展，累计超过 max_misses 返回 True。
    """

    def __init__(self, max_misses: int = 8,
                 on_stall: Optional[Callable[[int], None]] = None,
                 name: str = "worker"):
        self.max_misses = int(max_misses)
        self.on_stall = on_stall
        self.name = name
        self._misses = 0
        self._last_action = "init"

    def progress(self, action: str = ""):
        if self._misses >= self.max_misses:
            # 之前已触发过 stall，这次恢复
            log_event("SUCCESS", "watchdog", "检测到进展，恢复正常运行",
                      after_misses=self._misses)
        self._misses = 0
        if action:
            self._last_action = action

    def no_progress(self, action: str = "") -> bool:
        self._misses += 1
        if action:
            self._last_action = action
        if self._misses >= self.max_misses:
            reason = f"连续 {self._misses} 轮无进展，上次动作: {self._last_action}"
            log_event("ERROR", "watchdog", "检测到无进展", reason=reason)
            if self.on_stall:
                try:
                    self.on_stall(self._misses)
                except Exception as e:
                    log_exception("watchdog", "无进展回调执行失败", e)
            self._misses = 0  # 触发后清零，避免每轮都触发
            return True
        return False

    def reset(self):
        self._misses = 0

    @property
    def misses(self) -> int:
        return self._misses


class run_guarded:
    """上下文管理器：包裹一段可能卡死的操作，超时抛 TimeoutError。

    注意：这是协作式超时，只在 Python 层检测，不能中断阻塞在 C 层的调用
    （如 Playwright 的长时间等待）。它主要用于检测"循环空转"，
    真正的进程级兜底仍依赖 HeartbeatMonitor + GUI 侧进程监控。
    """

    def __init__(self, seconds: float, label: str = ""):
        self.seconds = float(seconds)
        self.label = label
        self._start = 0.0

    def __enter__(self):
        self._start = time.monotonic()
        return self

    def elapsed(self) -> float:
        return time.monotonic() - self._start

    def check(self):
        if self.elapsed() > self.seconds:
            raise TimeoutError(f"{self.label or '操作'} 超过 {int(self.seconds)}s")

    def __exit__(self, exc_type, exc_val, exc_tb):
        # 不吞任何异常，仅记录超时告警
        if exc_type is None and self.elapsed() > self.seconds:
            log_event("WARN", "watchdog", "操作超出预期时长",
                      label=self.label, elapsed=round(self.elapsed(), 1))
        return False
