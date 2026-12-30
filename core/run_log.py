# -*- coding: utf-8 -*-
"""结构化运行日志（worker 进程 -> GUI 进程）

设计目标
--------
1. worker（`CourseMate.exe --run-main`）的普通 print 输出继续走 stdout，
   由 GUI 收集后显示在“刷课日志”；
2. 关键执行步骤通过 `log_event()` 输出一行带标记的 JSON：
       [[EV]]{"ts": "...", "level": "INFO", "module": "quiz", ...}
   GUI 解析后展示在“运行日志”页，并据此更新仪表盘统计；
3. 每个 worker 进程同时把全部输出落盘到 logs/运行日志_*.log，
   即使 GUI 崩溃 / 进程被杀也能事后排查；
4. 启动时的未捕获异常写入 logs/崩溃日志_*.txt。

所有函数都做了异常兜底：日志失败绝不能影响主流程。
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from datetime import datetime

EV_PREFIX = "[[EV]]"
LOG_DIR = "logs"

_LOGGER = None
_ORIG_STDOUT = None
_ORIG_STDERR = None


def _ensure_dir(path: str) -> str:
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        pass
    return path


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe_json(data) -> str:
    try:
        return json.dumps(data, ensure_ascii=False, default=str)
    except Exception:
        return json.dumps({"_repr": repr(data)}, ensure_ascii=False)


class _Tee:
    """把 stdout/stderr 同时写入原流和日志文件。"""

    def __init__(self, stream, file_obj):
        self._stream = stream
        self._file = file_obj
        self._lock = None

    def write(self, s):
        if not isinstance(s, str):
            try:
                s = str(s)
            except Exception:
                return 0
        try:
            if self._stream is not None:
                self._stream.write(s)
        except Exception:
            pass
        try:
            if self._file is not None:
                # 文件以行缓冲打开，按行写入时由缓冲层统一落盘，避免每次 write 都 flush
                self._file.write(s)
        except Exception:
            pass
        return len(s)

    def flush(self):
        for obj in (self._stream, self._file):
            try:
                if obj is not None:
                    obj.flush()
            except Exception:
                pass

    def isatty(self):
        try:
            return bool(self._stream and self._stream.isatty())
        except Exception:
            return False

    def fileno(self):
        if self._stream is not None:
            return self._stream.fileno()
        raise OSError("no fileno")

    def __getattr__(self, item):
        return getattr(self._stream, item)


class RunLogger:
    def __init__(self, name: str = "run", echo: bool = True):
        self.name = name
        self.echo = echo
        self.started_at = time.time()
        _ensure_dir(LOG_DIR)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.path = os.path.join(LOG_DIR, f"运行日志_{stamp}_{os.getpid()}.log")
        self.event_path = os.path.join(LOG_DIR, f"事件流_{stamp}_{os.getpid()}.jsonl")
        self._fh = None
        self._ev_fh = None
        try:
            self._fh = open(self.path, "a", encoding="utf-8", errors="replace", buffering=1)
        except Exception:
            self._fh = None
        try:
            self._ev_fh = open(self.event_path, "a", encoding="utf-8", errors="replace", buffering=1)
        except Exception:
            self._ev_fh = None

    # ---------- 原始输出落盘 ----------
    def install_tee(self):
        """把 stdout/stderr 重定向到 Tee，保证所有 print 都落盘。"""
        global _ORIG_STDOUT, _ORIG_STDERR
        if self._fh is None:
            return
        if _ORIG_STDOUT is None:
            _ORIG_STDOUT = sys.stdout
        if _ORIG_STDERR is None:
            _ORIG_STDERR = sys.stderr
        sys.stdout = _Tee(_ORIG_STDOUT, self._fh)
        sys.stderr = _Tee(_ORIG_STDERR, self._fh)

    # ---------- 结构化事件 ----------
    def event(self, level: str, module: str, msg: str, **data):
        level = (level or "INFO").upper()
        rec = {
            "ts": now_str(),
            "time": round(time.time(), 3),
            "level": level,
            "module": module or self.name,
            "msg": msg,
        }
        if data:
            rec["data"] = data
        line = EV_PREFIX + _safe_json(rec)
        try:
            if self.echo:
                # 多开器（C#）只把 stdout 原样写进日志文件，不认识 [[EV]] 协议；
                # 在 XXT_MULTI=1 下输出人类可读的单行日志，主 GUI 仍用结构化协议。
                if os.environ.get("XXT_MULTI") == "1":
                    parts = []
                    for k, v in (data or {}).items():
                        if k in ("traceback", "courses") or v in (None, "", [], {}):
                            continue
                        parts.append(f"{k}={v}")
                    extra = (" " + " ".join(parts[:6])) if parts else ""
                    print(f"{rec['ts'][11:]} [{level}] {rec['msg']}{extra}", flush=True)
                else:
                    print(line, flush=True)
        except Exception:
            pass
        try:
            if self._ev_fh is not None:
                self._ev_fh.write(_safe_json(rec) + "\n")
        except Exception:
            pass
        return rec

    def debug(self, module, msg, **data):
        return self.event("DEBUG", module, msg, **data)

    def info(self, module, msg, **data):
        return self.event("INFO", module, msg, **data)

    def warn(self, module, msg, **data):
        return self.event("WARN", module, msg, **data)

    def error(self, module, msg, **data):
        return self.event("ERROR", module, msg, **data)

    def success(self, module, msg, **data):
        return self.event("SUCCESS", module, msg, **data)

    def exception(self, module, msg, exc: BaseException | None = None, **data):
        detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)) if exc else traceback.format_exc()
        data = dict(data)
        data.setdefault("traceback", detail)
        return self.error(module, msg, **data)

    def close(self):
        for fh in (self._fh, self._ev_fh):
            try:
                if fh is not None:
                    fh.close()
            except Exception:
                pass
        self._fh = None
        self._ev_fh = None


def init_worker_log(name: str = "worker") -> RunLogger:
    """worker 进程启动时调用一次。"""
    global _LOGGER
    if _LOGGER is None:
        _LOGGER = RunLogger(name)
        _LOGGER.install_tee()
    return _LOGGER


def get_logger() -> RunLogger:
    global _LOGGER
    if _LOGGER is None:
        _LOGGER = init_worker_log()
    return _LOGGER


def log_event(level: str, module: str, msg: str, **data):
    """最常用的入口；未初始化时自动初始化。"""
    return get_logger().event(level, module, msg, **data)


_ACTION_SEQ = 0


def log_action(module: str, action: str, **data):
    """记录“实际执行了什么”：步骤号 + 操作 + 选择器/frame/结果。

    GUI 的【运行日志】会显示成一条 INFO 事件；【刷课日志】和
    logs/运行日志_*.log 会多一行人类可读的 [动作] 明细。
    """
    global _ACTION_SEQ
    _ACTION_SEQ += 1
    step = _ACTION_SEQ
    parts = []
    for k, v in data.items():
        if v is None or v == "":
            continue
        text = str(v)
        if len(text) > 160:
            text = text[:160] + "…"
        parts.append(f"{k}={text}")
    detail = (" " + " ".join(parts)) if parts else ""
    try:
        print(f"[动作 {step:04d}] [{module}] {action}{detail}", flush=True)
    except Exception:
        pass
    payload = dict(data)
    # 不能放 module/level/msg 这些与 log_event 形参同名的 key，否则会重复赋值
    for k in ("module", "level", "msg"):
        payload.pop(k, None)
    payload.update({"step": step, "action": action, "source": module})
    return log_event("INFO", "action", action, **payload)


def log_exception(module: str, msg: str, exc: BaseException | None = None, **data):
    return get_logger().exception(module, msg, exc, **data)


def write_crash_log(exc: BaseException, title: str = "未捕获异常") -> str:
    _ensure_dir(LOG_DIR)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(LOG_DIR, f"崩溃日志_{stamp}.txt")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"{title}\n时间: {now_str()}\n进程: {os.getpid()}\n")
            f.write(f"命令行: {' '.join(sys.argv)}\n目录: {os.getcwd()}\n\n")
            f.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        return path
    except Exception:
        return ""


def write_gui_log(line: str):
    """GUI 主进程自己的轻量日志（不依赖 worker 日志）。"""
    try:
        _ensure_dir(LOG_DIR)
        path = os.path.join(LOG_DIR, "gui.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{now_str()}] {line}\n")
    except Exception:
        pass


def latest_run_log() -> str:
    try:
        files = [os.path.join(LOG_DIR, f) for f in os.listdir(LOG_DIR) if f.startswith("运行日志_")]
        files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        return files[0] if files else ""
    except Exception:
        return ""
