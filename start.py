# -*- coding: utf-8 -*-
"""课伴 CourseMate 1.0.0 · 图形界面 + 启动器（Playwright 版）

本文件同时承担两个角色：
  * 普通启动：图形界面（GUI）；
  * `--run-main` 启动：worker 子进程入口，直接执行 main.run_main()。

注意：`--run-main` 分支必须在导入 tkinter / customtkinter 之前处理，
这样即使系统缺少 Tcl/Tk，刷课内核也能独立运行（修复历史版本
“No module named 'tkinter'” 导致多开内核无法启动的问题）。
"""
from __future__ import annotations

import io
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime

APP_NAME = "课伴"
APP_EN_NAME = "CourseMate"
APP_VERSION = "1.0.0"
BASE_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) \
    else os.path.dirname(os.path.abspath(__file__))
try:
    os.chdir(BASE_DIR)
except Exception:
    pass

# ---------------------------------------------------------------------------
# worker 入口：不能依赖 tkinter
# ---------------------------------------------------------------------------
if "--run-main" in sys.argv:
    sys.argv.remove("--run-main")

    def _force_utf8_stream(name, fd):
        """把 worker 的 stdout/stderr 强制成 UTF-8。

        历史问题：PyInstaller windowed 模式下 sys.stdout 可能是按系统 GBK
        创建的非空流，父 GUI 按 UTF-8 读取就会得到一整屏乱码。这里无论
        sys.stdout 是否为 None 都重新配置/包装，保证 GUI/多开器读到 UTF-8。
        """
        stream = getattr(sys, name, None)
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
                return
        except Exception:
            pass
        try:
            raw = os.fdopen(fd, "wb", closefd=False)
            setattr(sys, name, io.TextIOWrapper(
                raw, encoding="utf-8", errors="replace", line_buffering=True))
        except Exception:
            pass

    _force_utf8_stream("stdout", 1)
    _force_utf8_stream("stderr", 2)
    if "--run-main-smoke" in sys.argv:
        print("SMOKE-OK", flush=True)
        sys.exit(0)
    try:
        from core.run_log import init_worker_log
        init_worker_log("worker")
    except Exception:
        pass
    import main as _main
    _main.run_main()
    sys.exit(0)

# ---------------------------------------------------------------------------
# GUI 依赖
# ---------------------------------------------------------------------------
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk
from PIL import Image

from core.config_manager import ConfigManager
from core.run_log import (
    EV_PREFIX, latest_run_log, write_crash_log, write_gui_log,
)
from gui.timer_window import TimerWindow
from gui.setting_panel import SettingsPanel
from gui.user_notice import UserNotice

# 配色（参考柒账 qizhang-ledger theme-klein.css：克莱因蓝 + 白表面 + 大圆角细描边）
BG = "#F4F6FA"            # --page
PAPER = "#F7F7F7"         # --paper
WELL = "#F1F2F4"          # --well
CARD = "#FFFFFF"          # --surface
BORDER = "#E6E9F0"        # --line 近似实色
SIDEBAR = "#FFFFFF"
SIDEBAR_HOVER = WELL
SIDEBAR_ACTIVE = "#E9EEF9"
SIDEBAR_TEXT = "#1B1C1E"  # --ink
TEXT = "#1B1C1E"
MUTED = "#8A8D93"         # --muted
HINT = "#B4B7BC"          # --hint
ACCENT = "#002FA7"        # --accent
ACCENT_HOVER = "#001F73"  # --accent-strong
ACCENT_SOFT = "#E8EDF8"
GREEN = "#2E7D5B"         # --income
AMBER = "#B7791F"
RED = "#C0432F"           # --danger

LEVEL_COLORS = {
    "DEBUG": "#B4B7BC",
    "INFO": "#002FA7",
    "SUCCESS": "#2E7D5B",
    "WARN": "#B7791F",
    "ERROR": "#C0432F",
}
LEVEL_ORDER = {"DEBUG": 10, "INFO": 20, "SUCCESS": 20, "WARN": 30, "ERROR": 40}

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _fmt_ts(ts):
    return ts.split(" ")[-1] if ts else datetime.now().strftime("%H:%M:%S")


def _short(text, n=60):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:n] + ("…" if len(text) > n else "")


class Start:
    def __init__(self):
        self.config = ConfigManager()
        self.account_info = {}
        self.data = []
        self.all_cour = [""]
        self.processes = {}          # pid -> {"proc":..., "course":...}
        self.output_queue = queue.Queue()
        self._reader_threads = []
        # nffl1.1 GUI 看门狗：worker 长时间无输出检测
        self._last_output_at = time.time()
        self._watchdog_warned = False
        self.WORKER_STALL_SEC = 240  # 无输出超过此秒数视为卡死（worker 内部看门狗 180s）
        self.running = False
        self.started_at = None
        self.log_entries = []        # 结构化日志记录
        self.metrics = {"pages": 0, "quizzes": 0, "questions": 0,
                        "answered": 0, "videos": 0, "errors": 0}
        self.current_course = ""
        self.current_chapter = ""
        self._poll_job = None
        self._timer_active = False
        self._timer_start_time = "04:00:00"
        self._timer_end_time = "03:00:00"
        self._anim_job = None
        self._current_page_key = None
        self._slide_token = 0
        self._course_mtime = 0.0
        self._course_refresh_job = None
        # 性能优化：日志控件批量刷新 / 指标与摘要去重缓存
        self._log_batch = []
        self._log_batch_job = None
        self._last_log_path = ""
        self._last_log_path_at = 0.0
        self._last_metrics_shown = None
        self._last_quick_sig = None

        self.font = ("Microsoft YaHei UI", 13)
        self.font_small = ("Microsoft YaHei UI", 12)
        self.font_title = ("Microsoft YaHei UI", 22, "bold")
        self.font_h2 = ("Microsoft YaHei UI", 15, "bold")

        ctk.set_appearance_mode("light")
        try:
            ctk.set_default_color_theme("blue")
        except Exception:
            pass

        self.root = ctk.CTk()
        self.root.title(f"{APP_NAME} {APP_EN_NAME} v{APP_VERSION}")
        self.root.geometry("1180x820")
        self.root.minsize(1024, 720)
        self.root.configure(fg_color=BG)
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(0, weight=1)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        try:
            self.root.iconbitmap(r"task\img\coursemate_logo.ico")
        except Exception:
            pass

        self._build_layout()
        self._build_pages()
        self._load_data()
        self._show_page("home")
        self._install_crash_handler()
        self.root.after(100, self._poll_output)
        self.root.after(300, self.update_time)
        self.root.after(1200, self._watch_course_file)

    # ==================================================================
    # 布局
    # ==================================================================
    def _build_layout(self):
        # 侧边栏（柒账浅色表面 + 克莱因蓝选中态；图标使用等宽 Segoe MDL2 Assets 杜绝错位）
        self.sidebar = ctk.CTkFrame(self.root, width=232, corner_radius=0,
                                    fg_color=SIDEBAR, border_width=1,
                                    border_color=BORDER)
        self.sidebar.grid(row=0, column=0, sticky="nsw")
        self.sidebar.grid_propagate(False)

        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=20, pady=(26, 22))
        try:
            _logo_src = Image.open(r"task\img\coursemate_logo.png")
            self._logo_img = ctk.CTkImage(light_image=_logo_src, dark_image=_logo_src,
                                          size=(44, 44))
            ctk.CTkLabel(brand, image=self._logo_img, text="").pack(side="left")
        except Exception:
            logo_box = ctk.CTkFrame(brand, width=44, height=44, corner_radius=12,
                                    fg_color=ACCENT)
            logo_box.pack(side="left")
            logo_box.pack_propagate(False)
            ctk.CTkLabel(logo_box, text="课", font=("Microsoft YaHei UI", 18, "bold"),
                         text_color="#FFFFFF").place(relx=0.5, rely=0.5, anchor="center")
        box = ctk.CTkFrame(brand, fg_color="transparent")
        box.pack(side="left", padx=(11, 0))
        ctk.CTkLabel(box, text=APP_NAME, font=("Microsoft YaHei UI", 18, "bold"),
                     text_color=TEXT, anchor="w").pack(anchor="w")
        ctk.CTkLabel(box, text=f"{APP_EN_NAME} · 本地智能刷课", font=("Microsoft YaHei UI", 11),
                     text_color=MUTED, anchor="w").pack(anchor="w", pady=(2, 0))

        self.nav_buttons = {}
        # 全部使用 Windows 自带 Segoe MDL2 Assets 单色图标（字宽一致、无 emoji 变体宽度差）
        nav = [
            ("home", "\uE80F", "主页"),
            ("settings", "\uE713", "账号与设置"),
            ("logs", "\uE8A5", "运行日志"),
            ("record", "\uE82D", "刷课记录"),
            ("score", "\uE734", "测试成绩"),
            ("bank", "\uE721", "题库缓存"),
            ("errors", "\uE783", "报错日志"),
            ("help", "\uE897", "帮助"),
        ]
        nav_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        nav_frame.pack(fill="x", padx=12)
        for key, icon, text in nav:
            row_f = ctk.CTkFrame(nav_frame, height=44, corner_radius=12,
                                 fg_color="transparent", cursor="hand2")
            row_f.pack(fill="x", pady=3)
            row_f.pack_propagate(False)
            ic = ctk.CTkLabel(row_f, text=icon, font=("Segoe MDL2 Assets", 16),
                              width=36, height=40, anchor="center",
                              text_color=SIDEBAR_TEXT, cursor="hand2")
            ic.pack(side="left", padx=(6, 4))
            lb = ctk.CTkLabel(row_f, text=text, font=("Microsoft YaHei UI", 13),
                              anchor="w", height=40, text_color=SIDEBAR_TEXT,
                              cursor="hand2")
            lb.pack(side="left", fill="x", expand=True)
            self.nav_buttons[key] = {"frame": row_f, "icon": ic, "label": lb}

            def _enter(e, k=key):
                b = self.nav_buttons[k]
                if self._current_page_key != k:
                    b["frame"].configure(fg_color=SIDEBAR_HOVER)

            def _leave(e, k=key):
                b = self.nav_buttons[k]
                if self._current_page_key != k:
                    b["frame"].configure(fg_color="transparent")

            for w in (row_f, ic, lb):
                w.bind("<Button-1>", lambda e, k=key: self._show_page(k))
                w.bind("<Enter>", _enter)
                w.bind("<Leave>", _leave)

        # 侧边栏底部状态卡片
        bottom = ctk.CTkFrame(self.sidebar, fg_color=PAPER, corner_radius=16,
                              border_width=1, border_color=BORDER)
        bottom.pack(side="bottom", fill="x", padx=12, pady=16)
        self.side_status = ctk.CTkLabel(bottom, text="● 空闲", text_color=MUTED,
                                        font=("Microsoft YaHei UI", 12, "bold"), anchor="w")
        self.side_status.pack(anchor="w", padx=14, pady=(12, 0))
        ctk.CTkLabel(bottom, text=f"{APP_EN_NAME} v{APP_VERSION} · 本地运行",
                     font=("Microsoft YaHei UI", 10), text_color=MUTED,
                     anchor="w").pack(anchor="w", padx=14, pady=(3, 0))
        ctk.CTkButton(bottom, text="打开日志目录", height=32, corner_radius=10,
                      fg_color=WELL, hover_color="#E5E8EE",
                      text_color=TEXT, font=self.font_small,
                      command=self.open_log_dir).pack(fill="x", padx=12, pady=(10, 12))

        # 主区域
        self.main_area = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        self.main_area.grid(row=0, column=1, sticky="nsew")
        self.main_area.grid_columnconfigure(0, weight=1)
        self.main_area.grid_rowconfigure(1, weight=1)

        top = ctk.CTkFrame(self.main_area, fg_color="transparent", height=64)
        top.grid(row=0, column=0, sticky="ew", padx=24, pady=(18, 6))
        top.grid_columnconfigure(0, weight=1)

        self.page_title = ctk.CTkLabel(top, text="主页", font=self.font_title,
                                       text_color=TEXT, anchor="w")
        self.page_title.grid(row=0, column=0, sticky="w")
        self.page_sub = ctk.CTkLabel(top, text="准备开始今天的课程", font=self.font_small,
                                     text_color=MUTED, anchor="w")
        self.page_sub.grid(row=1, column=0, sticky="w", pady=(0, 0))

        right = ctk.CTkFrame(top, fg_color="transparent")
        right.grid(row=0, column=1, rowspan=2, sticky="e")
        self.status_pill = ctk.CTkLabel(right, text="空闲", font=self.font_small,
                                        fg_color=WELL, text_color=MUTED,
                                        corner_radius=14, width=82, height=28)
        self.status_pill.pack(side="left", padx=6)
        self.timer_label = ctk.CTkLabel(right, text="", font=self.font_small,
                                        text_color=MUTED)
        self.timer_label.pack(side="left", padx=(8, 0))

        self.page_host = ctk.CTkFrame(self.main_area, fg_color="transparent")
        self.page_host.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 8))
        self.page_host.grid_propagate(False)

        # 底部状态条
        bottom_bar = ctk.CTkFrame(self.main_area, fg_color="transparent", height=24)
        bottom_bar.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 12))
        self.bottom_label = ctk.CTkLabel(bottom_bar, text="就绪", font=("Microsoft YaHei UI", 11),
                                         text_color=MUTED, anchor="w")
        self.bottom_label.pack(side="left")
        self.clock_label = ctk.CTkLabel(bottom_bar, text="", font=("Microsoft YaHei UI", 11),
                                        text_color=MUTED, anchor="e")
        self.clock_label.pack(side="right")

    # ==================================================================
    # 页面
    # ==================================================================
    def _card(self, parent, **kw):
        return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=18,
                            border_width=1, border_color=BORDER, **kw)

    def _build_pages(self):
        self.pages = {}
        self.pages["home"] = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.pages["settings"] = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.pages["logs"] = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.pages["record"] = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.pages["score"] = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.pages["bank"] = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.pages["errors"] = ctk.CTkFrame(self.page_host, fg_color="transparent")
        self.pages["help"] = ctk.CTkFrame(self.page_host, fg_color="transparent")
        for frame in self.pages.values():
            frame.place(x=0, y=0, relwidth=1, relheight=1)
            frame.place_forget()

        self._build_home()
        self._build_settings()
        self._build_logs()
        self._build_record()
        self._build_score()
        self._build_bank()
        self._build_errors()
        self._build_help()

    # ------------------------------------------------------------ 主页
    def _build_home(self):
        p = self.pages["home"]
        p.grid_columnconfigure(0, weight=3)
        p.grid_columnconfigure(1, weight=2)
        p.grid_rowconfigure(2, weight=1)

        hero = self._card(p)
        hero.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        hero.grid_columnconfigure(0, weight=1)
        left = ctk.CTkFrame(hero, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=24, pady=22)
        self.hero_title = ctk.CTkLabel(left, text="准备开始刷课", font=("Microsoft YaHei UI", 24, "bold"),
                                       text_color=TEXT)
        self.hero_title.pack(anchor="w")
        self.hero_sub = ctk.CTkLabel(
            left, text="填写账号与课程后点击开始；运行时的详细步骤会记录在「运行日志」。",
            font=self.font_small, text_color=MUTED, justify="left")
        self.hero_sub.pack(anchor="w", pady=(6, 16))
        btns = ctk.CTkFrame(left, fg_color="transparent")
        btns.pack(anchor="w")
        self.start_btn = ctk.CTkButton(
            btns, text="▶ 开始刷课", height=44, width=150, corner_radius=12,
            font=("Microsoft YaHei UI", 14, "bold"), fg_color=ACCENT,
            hover_color=ACCENT_HOVER, command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ctk.CTkButton(
            btns, text="■ 结束刷课", height=44, width=130, corner_radius=12,
            font=("Microsoft YaHei UI", 14, "bold"), fg_color="#FBF0EE",
            hover_color="#F5DDD9", text_color=RED, command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(10, 0))
        self._paused_ui = False
        self.pause_btn = ctk.CTkButton(
            btns, text="⏸ 暂停刷课", height=44, width=125, corner_radius=12,
            font=("Microsoft YaHei UI", 13, "bold"), fg_color=WELL,
            hover_color="#E5E8EE", text_color=TEXT, command=self.toggle_pause, state="disabled")
        self.pause_btn.pack(side="left", padx=(10, 0))
        # 「自动签到」功能按需求关闭，不再显示入口（程序内也无自动签到调用）

        right = ctk.CTkFrame(hero, fg_color="transparent")
        right.grid(row=0, column=1, sticky="ne", padx=20, pady=18)
        self.stat_labels = {}
        stats = [("elapsed", "运行时长", "00:00:00"), ("pages", "识别页面", "0"),
                 ("quizzes", "随机答题", "0"), ("questions", "识别页面", "0")]
        for idx, (key, name, val) in enumerate(stats):
            card = ctk.CTkFrame(right, fg_color=PAPER, corner_radius=12,
                                border_width=1, border_color=BORDER, width=108, height=62)
            card.grid(row=idx // 2, column=idx % 2, padx=5, pady=5, sticky="nsew")
            card.grid_propagate(False)
            ctk.CTkLabel(card, text=name, font=("Microsoft YaHei UI", 10),
                         text_color=MUTED).pack(anchor="w", padx=10, pady=(8, 0))
            lab = ctk.CTkLabel(card, text=val, font=("Microsoft YaHei UI", 18, "bold"),
                               text_color=TEXT)
            lab.pack(anchor="w", padx=10)
            self.stat_labels[key] = lab

        # 当前任务卡
        task = self._card(p)
        task.grid(row=1, column=0, sticky="nsew", padx=(0, 6), pady=(0, 12))
        ctk.CTkLabel(task, text="当前任务", font=self.font_h2, text_color=TEXT).pack(
            anchor="w", padx=18, pady=(14, 6))
        self.task_label = ctk.CTkLabel(task, text="尚未开始", font=self.font_small,
                                       text_color=MUTED, justify="left", anchor="w",
                                       wraplength=520)
        self.task_label.pack(anchor="w", padx=18, pady=(0, 8))
        self.progress = ctk.CTkProgressBar(task, height=10, corner_radius=6,
                                           fg_color="#EEF2F7", progress_color=ACCENT)
        self.progress.pack(fill="x", padx=18, pady=(0, 6))
        self.progress.set(0)
        self.progress_label = ctk.CTkLabel(task, text="课程进度：未获取", font=("Microsoft YaHei UI", 11),
                                           text_color=MUTED, anchor="w")
        self.progress_label.pack(anchor="w", padx=18, pady=(0, 12))

        # 快捷信息卡
        quick = self._card(p)
        quick.grid(row=1, column=1, sticky="nsew", padx=(6, 0), pady=(0, 12))
        ctk.CTkLabel(quick, text="配置摘要", font=self.font_h2, text_color=TEXT).pack(
            anchor="w", padx=18, pady=(14, 6))
        self.quick_label = ctk.CTkLabel(quick, text="加载中…", font=self.font_small,
                                        text_color=MUTED, justify="left", anchor="w")
        self.quick_label.pack(anchor="w", padx=18, pady=(0, 6))
        ctk.CTkButton(quick, text="修改设置", height=32, corner_radius=10,
                      fg_color=ACCENT_SOFT, hover_color="#DCE5F8", text_color=ACCENT,
                      font=self.font_small,
                      command=lambda: self._show_page("settings")).pack(
            anchor="w", padx=18, pady=(4, 14))

        # 最近日志
        recent = self._card(p)
        recent.grid(row=2, column=0, columnspan=2, sticky="nsew")
        head = ctk.CTkFrame(recent, fg_color="transparent")
        head.pack(fill="x", padx=18, pady=(12, 4))
        ctk.CTkLabel(head, text="最近执行日志", font=self.font_h2,
                     text_color=TEXT).pack(side="left")
        ctk.CTkButton(head, text="查看全部", height=26, width=80, corner_radius=8,
                      fg_color="transparent", hover_color="#F1F5F9",
                      text_color=ACCENT, font=self.font_small,
                      command=lambda: self._show_page("logs")).pack(side="right")
        self.home_log = ctk.CTkTextbox(recent, fg_color=PAPER, corner_radius=12,
                                       font=("Consolas", 12), text_color="#334155",
                                       border_width=0, height=150)
        self.home_log.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.home_log.configure(state="disabled")
        for tag, color in LEVEL_COLORS.items():
            try:
                self.home_log.tag_config(tag, foreground=color)
            except Exception:
                pass

    # ------------------------------------------------------------ 设置
    def _build_settings(self):
        p = self.pages["settings"]
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(0, weight=1)
        self.set_frame = self._card(p)
        self.set_frame.grid(row=0, column=0, sticky="nsew")
        self._timer = TimerWindow(self.root, self._on_timer_set, self._on_timer_cancel,
                                  self._get_font, self._get_colors)
        self.settings_panel = SettingsPanel(
            self.set_frame, self.config,
            change_font=self.change_font,
            change_text_box=self.change_text_box,
            get_font=self._get_font,
            get_colors=self._get_colors,
            get_theme=self._get_theme,
            root=self.root,
            _timer=self._timer,
            on_refresh_courses=lambda: self._reload_courses(force=True, announce=True),
        )

    # ------------------------------------------------------------ 运行日志
    def _build_logs(self):
        p = self.pages["logs"]
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(1, weight=1)
        bar = self._card(p)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.level_filter = ctk.CTkOptionMenu(
            bar, values=["全部", "INFO+", "WARN+", "ERROR"], width=90, height=30,
            corner_radius=8, font=self.font_small, fg_color="#F1F5F9",
            text_color=TEXT, button_color="#E2E8F0", button_hover_color="#CBD5E1",
            dropdown_fg_color="#FFFFFF", command=lambda _=None: self._render_logs())
        self.level_filter.pack(side="left", padx=(12, 6), pady=10)
        self.log_search = ctk.CTkEntry(bar, placeholder_text="搜索日志…", width=220,
                                       height=30, corner_radius=8, font=self.font_small)
        self.log_search.pack(side="left", padx=6, pady=10)
        self.log_search.bind("<Return>", lambda e: self._render_logs())
        ctk.CTkButton(bar, text="搜索", width=60, height=30, corner_radius=8,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER, font=self.font_small,
                      command=self._render_logs).pack(side="left", padx=4)
        self.auto_scroll = ctk.CTkSwitch(bar, text="自动滚动", font=self.font_small)
        self.auto_scroll.select()
        self.auto_scroll.pack(side="left", padx=12)
        ctk.CTkButton(bar, text="导出", width=60, height=30, corner_radius=8,
                      fg_color="#F1F5F9", hover_color="#E2E8F0", text_color=TEXT,
                      font=self.font_small, command=self.export_logs).pack(side="right", padx=(4, 12))
        ctk.CTkButton(bar, text="清空显示", width=84, height=30, corner_radius=8,
                      fg_color="#FEF2F2", hover_color="#FEE2E2", text_color=RED,
                      font=self.font_small, command=self.clear_logs).pack(side="right", padx=4)

        card = self._card(p)
        card.grid(row=1, column=0, sticky="nsew")
        self.log_text = ctk.CTkTextbox(card, fg_color="#0B1220", corner_radius=12,
                                       font=("Consolas", 12), text_color="#E2E8F0",
                                       border_width=0)
        self.log_text.pack(fill="both", expand=True, padx=12, pady=12)
        self.log_text.configure(state="disabled")
        for tag, color in LEVEL_COLORS.items():
            try:
                self.log_text.tag_config(tag, foreground=color)
            except Exception:
                pass
        self.log_path_label = ctk.CTkLabel(p, text="", font=("Microsoft YaHei UI", 10),
                                           text_color=MUTED, anchor="w")
        self.log_path_label.grid(row=2, column=0, sticky="w", pady=(6, 0))

    # ------------------------------------------------------------ 刷课记录
    def _build_record(self):
        p = self.pages["record"]
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(2, weight=1)
        bar = self._card(p)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.course_vido_entry = ctk.CTkComboBox(
            bar, values=[], width=320, height=32, corner_radius=8,
            font=self.font_small, dropdown_font=self.font_small,
            button_color=ACCENT, button_hover_color=ACCENT_HOVER,
            command=lambda _=None: self.show_record("刷课"))
        self.course_vido_entry.pack(side="left", padx=(12, 6), pady=10)
        ctk.CTkButton(bar, text="查询", width=60, height=32, corner_radius=8,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      font=self.font_small,
                      command=lambda: self.show_record("刷课")).pack(side="left", padx=4)
        ctk.CTkButton(bar, text="删除记录", width=84, height=32, corner_radius=8,
                      fg_color="#FEF2F2", hover_color="#FEE2E2", text_color=RED,
                      font=self.font_small,
                      command=lambda: self.delete_record("刷课")).pack(side="left", padx=4)

        prog = self._card(p)
        prog.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.course_progress_label = ctk.CTkLabel(prog, text="课程进度：未获取",
                                                  font=self.font_small, text_color=MUTED)
        self.course_progress_label.pack(side="left", padx=14, pady=10)
        self.course_progress_bar = ctk.CTkProgressBar(prog, height=10, corner_radius=5,
                                                      fg_color="#EEF2F7",
                                                      progress_color=ACCENT)
        self.course_progress_bar.pack(side="left", fill="x", expand=True, padx=10)
        self.course_progress_bar.set(0)

        card = self._card(p)
        card.grid(row=2, column=0, sticky="nsew")
        self.record_text = ctk.CTkTextbox(card, fg_color=PAPER, corner_radius=12,
                                          font=("Microsoft YaHei UI", 12),
                                          text_color="#334155", border_width=0)
        self.record_text.pack(fill="both", expand=True, padx=12, pady=12)
        self.record_text.configure(state="disabled")
        self.text_box = self.record_text  # 兼容旧字段

    # ------------------------------------------------------------ 成绩
    def _build_score(self):
        p = self.pages["score"]
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(1, weight=1)
        bar = self._card(p)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.course_score_entry = ctk.CTkComboBox(
            bar, values=[], width=320, height=32, corner_radius=8,
            font=self.font_small, dropdown_font=self.font_small,
            button_color=ACCENT, button_hover_color=ACCENT_HOVER,
            command=lambda _=None: self.show_record("成绩"))
        self.course_score_entry.pack(side="left", padx=(12, 6), pady=10)
        ctk.CTkButton(bar, text="查询", width=60, height=32, corner_radius=8,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      font=self.font_small,
                      command=lambda: self.show_record("成绩")).pack(side="left", padx=4)
        ctk.CTkButton(bar, text="删除记录", width=84, height=32, corner_radius=8,
                      fg_color="#FEF2F2", hover_color="#FEE2E2", text_color=RED,
                      font=self.font_small,
                      command=lambda: self.delete_record("成绩")).pack(side="left", padx=4)
        card = self._card(p)
        card.grid(row=1, column=0, sticky="nsew")
        self.score_txt = ctk.CTkTextbox(card, fg_color=PAPER, corner_radius=12,
                                        font=("Microsoft YaHei UI", 12),
                                        text_color="#334155", border_width=0)
        self.score_txt.pack(fill="both", expand=True, padx=12, pady=12)
        self.score_txt.configure(state="disabled")

    # ------------------------------------------------------------ 题库
    def _build_bank(self):
        p = self.pages["bank"]
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(1, weight=1)

        bar = self._card(p)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self.bank_count_label = ctk.CTkLabel(bar, text="共 0 题", font=self.font_h2,
                                             text_color=TEXT)
        self.bank_count_label.pack(side="left", padx=(16, 14), pady=12)
        self.bank_search_var = tk.StringVar()
        self.bank_search_var.trace_add("write", lambda *_: self.show_question_bank())
        ctk.CTkEntry(bar, textvariable=self.bank_search_var, width=220, height=32,
                     corner_radius=10, placeholder_text="搜索题干或选项…",
                     font=self.font_small, border_color=BORDER).pack(side="left", padx=6)
        ctk.CTkButton(bar, text="刷新", width=68, height=32, corner_radius=10,
                      fg_color=WELL, hover_color="#E5E8EE", text_color=TEXT,
                      font=self.font_small,
                      command=self.show_question_bank).pack(side="left", padx=6)
        ctk.CTkButton(bar, text="删除所有缓存题目", height=32, corner_radius=10,
                      fg_color="#FBF0EE", hover_color="#F5DDD9", text_color=RED,
                      font=self.font_small,
                      command=self.delete_huancun).pack(side="right", padx=14)

        card = self._card(p)
        card.grid(row=1, column=0, sticky="nsew")
        self.tiku_text = ctk.CTkTextbox(card, fg_color=PAPER, corner_radius=14,
                                        font=("Microsoft YaHei UI", 12),
                                        text_color=TEXT, border_width=0)
        self.tiku_text.pack(fill="both", expand=True, padx=14, pady=14)
        self.tiku_text.configure(state="disabled")

    # ------------------------------------------------------------ 报错
    def _build_errors(self):
        p = self.pages["errors"]
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(1, weight=1)
        bar = self._card(p)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(bar, text="最近错误日志（error.log / logs/崩溃日志）",
                     font=self.font_small, text_color=MUTED).pack(side="left", padx=12, pady=10)
        ctk.CTkButton(bar, text="刷新", width=60, height=30, corner_radius=8,
                      fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      font=self.font_small, command=self.show_error).pack(side="right", padx=12)
        ctk.CTkButton(bar, text="打开日志目录", width=100, height=30, corner_radius=8,
                      fg_color="#F1F5F9", hover_color="#E2E8F0", text_color=TEXT,
                      font=self.font_small, command=self.open_log_dir).pack(side="right", padx=4)
        card = self._card(p)
        card.grid(row=1, column=0, sticky="nsew")
        self.error_text = ctk.CTkTextbox(card, fg_color=PAPER, corner_radius=12,
                                         font=("Consolas", 12), text_color="#334155",
                                         border_width=0)
        self.error_text.pack(fill="both", expand=True, padx=12, pady=12)
        self.error_text.configure(state="disabled")

    # ------------------------------------------------------------ 帮助
    def _build_help(self):
        p = self.pages["help"]
        p.grid_columnconfigure(0, weight=1)
        p.grid_rowconfigure(0, weight=1)
        card = self._card(p)
        card.grid(row=0, column=0, sticky="nsew")
        self.help_txt = ctk.CTkTextbox(card, fg_color=PAPER, corner_radius=12,
                                       font=self.font_small, text_color="#334155",
                                       border_width=0)
        self.help_txt.pack(fill="both", expand=True, padx=12, pady=12)
        try:
            self.help_txt.insert("1.0", self.config.get_help_text())
        except Exception:
            self.help_txt.insert("1.0", "帮助文档未找到")
        self.help_txt.configure(state="disabled")

    # ==================================================================
    # 页面切换 / 基础回调
    # ==================================================================
    def _show_page(self, key):
        titles = {
            "home": ("主页", "准备开始今天的课程"),
            "settings": ("账号与设置", "账号、课程与高级选项"),
            "logs": ("运行日志", "每个识别、处理步骤的详细记录"),
            "record": ("刷课记录", "按课程查看已完成的任务点"),
            "score": ("测试成绩", "章节测验的得分记录"),
            "bank": ("题库缓存", "本地缓存 AI 已答题目，重复题目直接命中，节省 Token"),
            "errors": ("报错日志", "程序崩溃与运行错误"),
            "help": ("帮助", "使用说明与常见问题"),
        }
        prev_key = self._current_page_key
        self._current_page_key = key
        title, sub = titles.get(key, ("主页", ""))
        self.page_title.configure(text=title)
        self.page_sub.configure(text=sub)
        for k, frame in self.pages.items():
            if k != key:
                frame.place_forget()
        # 导航选中态：柒账 accent-soft 浅蓝底 + 克莱因蓝文字
        for k, btn in self.nav_buttons.items():
            active = (k == key)
            btn["frame"].configure(fg_color=SIDEBAR_ACTIVE if active else "transparent")
            fg = ACCENT if active else SIDEBAR_TEXT
            btn["icon"].configure(text_color=fg)
            btn["label"].configure(
                text_color=fg,
                font=("Microsoft YaHei UI", 13, "bold" if active else "normal"))
        target = self.pages[key]
        if prev_key is None:
            target.place(x=0, y=0, relwidth=1, relheight=1)
            target.lift()
        else:
            self._slide_in_page(target)
        if key == "record":
            self.show_record("刷课")
        elif key == "score":
            self.show_record("成绩")
        elif key == "bank":
            self.show_question_bank()
        elif key == "errors":
            self.show_error()

    def _slide_in_page(self, frame):
        """右滑入过渡：页面从右侧平滑滑入归位（约 160ms ease-out）。"""
        self._slide_token += 1
        token = self._slide_token
        w = max(int(self.page_host.winfo_width() or 0), 300)
        h = max(int(self.page_host.winfo_height() or 0), 200)
        offsets = [100, 58, 31, 14, 5, 0]

        def step(i):
            if token != self._slide_token:
                return
            try:
                if i >= len(offsets):
                    frame.tk.call('place', 'configure', frame._w,
                                  '-x', 0, '-y', 0, '-width', '', '-height', '',
                                  '-relwidth', 1.0, '-relheight', 1.0)
                    frame.lift()
                    return
                frame.tk.call('place', 'configure', frame._w,
                              '-x', offsets[i], '-y', 0, '-width', w, '-height', h)
                frame.lift()
                self.root.after(24, lambda: step(i + 1))
            except Exception:
                try:
                    frame.place(x=0, y=0, relwidth=1, relheight=1)
                except Exception:
                    pass

        step(0)

    def _get_font(self):
        try:
            raw = self.account_info.get("font_size")
            size = int(str(raw).strip())
            if size < 6 or size > 72:
                size = 13
        except (TypeError, ValueError):
            size = 13
        font_type = (self.account_info.get("font_type") or "").strip() or "Microsoft YaHei UI"
        return (font_type, size)

    def _get_colors(self):
        return [ACCENT, CARD, ACCENT_HOVER, "#F1F5F9"]

    def _get_theme(self):
        return self._get_colors()

    def change_font(self):
        try:
            self.font = self._get_font()
        except Exception:
            self.font = ("Microsoft YaHei UI", 13)

    def change_text_box(self, all_cour=None):
        self.all_cour = list(all_cour or self.all_cour or [""])
        try:
            values = tuple(dict.fromkeys([c for c in self.all_cour if c]))
            self.course_vido_entry.configure(values=values)
            self.course_score_entry.configure(values=values)
        except Exception:
            pass
        self._refresh_quick()

    def update_time(self):
        now = datetime.now()
        self.clock_label.configure(text=now.strftime("%Y-%m-%d %H:%M:%S"))
        if self.running and self.started_at:
            elapsed = int(time.time() - self.started_at)
            h, m, s = elapsed // 3600, (elapsed % 3600) // 60, elapsed % 60
            self.stat_labels["elapsed"].configure(text=f"{h:02d}:{m:02d}:{s:02d}")
            self.timer_label.configure(text=f"已运行 {h:02d}:{m:02d}:{s:02d}")
        elif self._timer_active:
            self.timer_label.configure(text=f"定时 {self._timer_start_time} ~ {self._timer_end_time}")
            # 到点自动开始 / 结束
            if not self.running and now.strftime("%H:%M:%S") == self._timer_start_time:
                self.start()
            elif self.running and now.strftime("%H:%M:%S") == self._timer_end_time:
                self.stop()
        else:
            self.timer_label.configure(text="")
        self.root.after(1000, self.update_time)

    # ==================================================================
    # 数据加载
    # ==================================================================
    def _load_data(self):
        try:
            self.account_info = self.config.load_account() or {}
        except Exception:
            self.account_info = {}
        try:
            self.data = self.config.load_courses(self.account_info.get("phone_number", "")) or []
        except Exception:
            self.data = []
        cour = self.account_info.get("cour") or [""]
        if not isinstance(cour, list) or not cour:
            cour = [""]
        # 去重保序：旧设置页会把同一门课保存两次
        cour = list(dict.fromkeys([str(c).strip() for c in cour if str(c).strip()])) or [""]
        self.account_info["cour"] = cour
        self.all_cour = cour
        self._course_mtime = self._course_file_mtime()
        self._timer_active = bool(self.account_info.get("timer_active"))
        self._timer_start_time = self.account_info.get("timer_start", "04:00:00")
        self._timer_end_time = self.account_info.get("timer_end", "03:00:00")
        try:
            self.settings_panel.load_data(self.data)
            self.settings_panel.function_choice()
        except Exception:
            write_gui_log("设置页数据加载失败:\n" + traceback.format_exc())
        try:
            vals = tuple(dict.fromkeys([c for c in self.all_cour if c])) or ("",)
            self.course_vido_entry.configure(values=vals)
            self.course_score_entry.configure(values=vals)
            self.course_vido_entry.set(vals[0])
            self.course_score_entry.set(vals[0])
        except Exception:
            pass
        self._refresh_quick()
        self._render_logs()
        # 用户须知：只显示一次
        if str(self.account_info.get("user_notice", "False")).lower() == "true":
            try:
                UserNotice(self.root, on_confirm=lambda: None,
                           on_cancel=self.root.destroy).show()
                self.account_info["user_notice"] = "False"
                self.config.save_account(self.account_info)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 课程列表：worker 登录后会把账号已有课程写入 task/tool/course_name.json，
    # GUI 需要自动刷新下拉框，否则首次登录后仍然只能看到旧课程/空课程。
    # ------------------------------------------------------------------
    def _course_file_path(self):
        return os.path.join(BASE_DIR, "task", "tool", "course_name.json")

    def _course_file_mtime(self):
        try:
            return os.path.getmtime(self._course_file_path())
        except Exception:
            return 0.0

    def _reload_courses(self, force=False, announce=True):
        path = self._course_file_path()
        mtime = self._course_file_mtime()
        if not force and mtime and abs(mtime - self._course_mtime) < 0.001:
            return self.data
        phone = str((self.account_info or {}).get("phone_number") or "").strip()
        if not phone:
            return self.data
        try:
            courses = self.config.load_courses(phone) or []
        except Exception:
            return self.data
        courses = [str(c).strip() for c in courses if str(c).strip()]
        # 去重保序
        courses = list(dict.fromkeys(courses))
        if not courses:
            self._course_mtime = mtime
            return self.data
        self._course_mtime = mtime
        self.data = courses
        try:
            self.settings_panel.set_course_values(courses)
        except Exception:
            pass
        try:
            vals = tuple(courses)
            self.course_vido_entry.configure(values=vals)
            self.course_score_entry.configure(values=vals)
            if not self.course_vido_entry.get().strip():
                self.course_vido_entry.set(courses[0])
            if not self.course_score_entry.get().strip():
                self.course_score_entry.set(courses[0])
        except Exception:
            pass
        self._refresh_quick()
        if announce:
            self._append_event({
                "level": "SUCCESS", "module": "course",
                "msg": f"已自动拉取账号课程 {len(courses)} 门",
                "data": {"count": len(courses), "courses": courses[:20]},
            })
        return courses

    def _watch_course_file(self):
        try:
            self._reload_courses(force=False, announce=True)
        except Exception:
            write_gui_log("刷新课程列表失败:\n" + traceback.format_exc())
        try:
            self._course_refresh_job = self.root.after(2000, self._watch_course_file)
        except Exception:
            pass

    def _refresh_quick(self, force=False):
        if not hasattr(self, "quick_label"):
            return
        account = self.account_info or {}
        sig = (self.running, self.current_course, self.current_chapter,
               account.get("phone_number"), account.get("browser"),
               account.get("speed"), account.get("choice"),
               tuple(account.get("cour") or []))
        if not force and sig == self._last_quick_sig:
            return
        self._last_quick_sig = sig
        phone = str(account.get("phone_number") or "未填写")
        if len(phone) >= 7:
            phone = phone[:3] + "****" + phone[-4:]
        courses = [c for c in (account.get("cour") or []) if c]
        text = (f"账号：{phone}\n"
                f"课程：{len(courses)} 门" + (f"（{', '.join(courses[:2])}…）" if len(courses) > 2 else
                                          (f"（{', '.join(courses)}）" if courses else "")) + "\n"
                f"浏览器：{account.get('browser') or 'edge'}   倍速：{account.get('speed') or '1'}X\n"
                f"章节测验：{account.get('choice') or '未设置'}")
        self.quick_label.configure(text=text)
        self.task_label.configure(text="尚未开始" if not self.running else
                                  f"正在处理：{self.current_course or '准备中'}\n"
                                  f"章节：{self.current_chapter or '检测中'}")

    def _install_crash_handler(self):
        def handler(exc_type, exc, tb):
            try:
                path = write_crash_log(exc)
            except Exception:
                path = ""
            try:
                messagebox.showerror("程序出错",
                                     f"界面发生异常，程序可能无法继续。\n\n{exc}\n\n"
                                     f"详细信息已写入：\n{path or 'logs 目录'}")
            except Exception:
                pass
        sys.excepthook = handler
        try:
            self.root.report_callback_exception = handler
        except Exception:
            pass

    # ==================================================================
    # 启动 / 停止
    # ==================================================================
    def check_info(self):
        try:
            self.account_info = self.config.load_account() or {}
        except Exception:
            self.account_info = {}
        if not self.account_info.get("phone_number"):
            messagebox.showwarning("请先填写账号", "请到「账号与设置」填写手机号和密码并保存。")
            self._show_page("settings")
            return False
        if not any(str(c).strip() for c in (self.account_info.get("cour") or [])):
            messagebox.showwarning("请先填写课程", "请到「账号与设置」填写课程名称并保存。")
            self._show_page("settings")
            return False
        return True

    def _worker_command(self):
        if getattr(sys, "frozen", False):
            return [sys.executable, "--run-main"]
        return [sys.executable, os.path.join(BASE_DIR, "start.py"), "--run-main"]

    def _launch_worker(self, course=""):
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        # 部分机器 %TEMP% 权限异常，统一让 worker/Edge 使用程序目录下的可写缓存
        try:
            tmp_dir = os.path.join(BASE_DIR, "cache", "tmp")
            os.makedirs(tmp_dir, exist_ok=True)
            env["TMP"] = tmp_dir
            env["TEMP"] = tmp_dir
            env["TMPDIR"] = tmp_dir
            # nffl1.0：Playwright 用 PLAYWRIGHT_BROWSERS_PATH 定位浏览器缓存（可选）
            env.setdefault("PLAYWRIGHT_BROWSERS_PATH", os.path.join(BASE_DIR, "cache", "ms-playwright"))
        except Exception:
            pass
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if getattr(sys, "frozen", False) else 0
        try:
            proc = subprocess.Popen(
                self._worker_command(),
                cwd=BASE_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                bufsize=0,
                creationflags=creationflags,
            )
        except Exception as e:
            log_path = write_crash_log(e, "启动 worker 失败")
            messagebox.showerror("启动失败", f"无法启动刷课进程：{e}\n\n{log_path}")
            return None
        self.processes[proc.pid] = {"proc": proc, "course": course}
        t = threading.Thread(target=self._reader, args=(proc,), daemon=True)
        t.start()
        self._reader_threads.append(t)
        self._append_event({
            "level": "INFO", "module": "gui",
            "msg": f"已启动刷课进程 (PID {proc.pid})" + (f" · 《{course}》" if course else ""),
            "data": {"course": course},
        })
        return proc

    def start(self):
        if self.running:
            return
        if not self.check_info():
            return
        courses = [c for c in (self.account_info.get("cour") or []) if str(c).strip()]
        if not courses:
            messagebox.showwarning("没有课程", "请先填写课程名称。")
            return
        self.running = True
        self.started_at = time.time()
        self._last_output_at = time.time()
        self._watchdog_warned = False
        self.metrics = {"pages": 0, "quizzes": 0, "questions": 0,
                        "answered": 0, "videos": 0, "errors": 0}
        self.current_course = courses[0] if len(courses) == 1 else ""
        self.current_chapter = ""
        self._set_running_ui(True)
        self._append_event({
            "level": "INFO", "module": "gui",
            "msg": "开始刷课任务",
            "data": {"courses": courses},
        })
        # nffl1.1：单 worker 顺序处理所有课程
        self._launch_worker("")

    def stop(self):
        if not self.processes:
            self.running = False
            self._set_running_ui(False)
            return
        self._append_event({"level": "WARN", "module": "gui", "msg": "正在结束刷课进程…"})
        for pid, info in list(self.processes.items()):
            proc = info["proc"]
            try:
                if os.name == "nt":
                    # 只结束 worker 进程，不连带 /T 关闭其启动的浏览器窗口（便于查看停在哪页）
                    subprocess.run(["taskkill", "/F", "/PID", str(proc.pid)],
                                   capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                else:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception as e:
                write_gui_log(f"结束进程 {pid} 失败: {e}")
            try:
                info["proc"].wait(timeout=2)
            except Exception:
                pass
        self.processes.clear()
        self.running = False
        self._set_running_ui(False)
        self._append_event({"level": "INFO", "module": "gui", "msg": "刷课已结束"})

    def toggle_pause(self):
        from core.pause_control import set_paused
        # 用独立布尔状态记录，不依赖按钮文字比较（空格差异会导致误判）
        target_paused = not bool(getattr(self, "_paused_ui", False))
        self._paused_ui = target_paused
        set_paused(target_paused)
        self.pause_btn.configure(text="▶ 继续刷课" if target_paused else "⏸ 暂停刷课")
        self.status_pill.configure(text="已暂停" if target_paused else "运行中",
                                   fg_color="#FBF3E4" if target_paused else "#E8F3EE",
                                   text_color=AMBER if target_paused else GREEN)
        self.hero_title.configure(text="已暂停（可随时继续）" if target_paused else "正在刷课…")
        self._append_event({"level": "WARN" if target_paused else "INFO", "module": "gui",
                            "msg": "用户暂停刷课" if target_paused else "用户恢复刷课"})

    def _set_running_ui(self, running):
        from core.pause_control import set_paused
        self.start_btn.configure(state="disabled" if running else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")
        self._paused_ui = False
        self.pause_btn.configure(state="normal" if running else "disabled",
                                 text="⏸ 暂停刷课")
        # 开始或结束任务时清除暂停标志，避免残留状态影响下一轮
        set_paused(False)
        self.status_pill.configure(text="运行中" if running else "空闲",
                                   fg_color="#E8F3EE" if running else WELL,
                                   text_color=GREEN if running else MUTED)
        self.side_status.configure(text="● 运行中" if running else "● 空闲",
                                   text_color=GREEN if running else MUTED)
        self.hero_title.configure(text="正在刷课…" if running else "准备开始刷课")
        self.bottom_label.configure(text="刷课进行中，请保持浏览器窗口不要最小化" if running else "就绪")
        self._refresh_quick()

    # ==================================================================
    # 进程输出
    # ==================================================================
    def _reader(self, proc):
        try:
            while True:
                raw = proc.stdout.readline()
                if not raw:
                    break
                if isinstance(raw, bytes):
                    try:
                        line = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        # 兼容旧包 / 第三方模块偶尔按 GBK 输出的情况
                        line = raw.decode("gbk", errors="replace")
                else:
                    line = raw
                self.output_queue.put(("line", line.rstrip("\r\n")))
        except Exception as e:
            self.output_queue.put(("line", f"[读取输出失败] {e}"))
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass
            try:
                code = proc.wait()
            except Exception:
                code = -1
            self.output_queue.put(("exit", {"pid": proc.pid, "code": code}))

    def _poll_output(self):
        processed = 0
        try:
            while processed < 300:
                kind, payload = self.output_queue.get_nowait()
                processed += 1
                if kind == "line":
                    self._last_output_at = time.time()  # 收到输出，刷新看门狗
                    self._watchdog_warned = False
                    self._handle_line(payload)
                elif kind == "exit":
                    self._handle_exit(payload)
        except queue.Empty:
            pass
        except Exception:
            write_gui_log("轮询输出失败:\n" + traceback.format_exc())

        # nffl1.1 GUI 看门狗：worker 存活但长时间无输出 → 提示（不自动杀，交用户决定）
        try:
            if self.running and self.processes and not self._watchdog_warned:
                silent = time.time() - self._last_output_at
                if silent > self.WORKER_STALL_SEC:
                    self._watchdog_warned = True
                    self._append_event({
                        "level": "WARN", "module": "watchdog",
                        "msg": f"刷课进程已 {int(silent)} 秒无输出，可能卡死；worker 内置看门狗会尝试自动恢复，如长时间无响应请点停止",
                    })
                    print(f"[GUI看门狗] worker 静默 {int(silent)}s", flush=True)
        except Exception:
            pass

        # 运行中保持高响应（80ms），空闲时降低轮询频率（300ms）以减小空转负载
        self._poll_job = self.root.after(80 if self.running else 300, self._poll_output)

    def _handle_line(self, line):
        line = ANSI_RE.sub("", line or "")
        if line.startswith(EV_PREFIX):
            try:
                rec = json.loads(line[len(EV_PREFIX):])
            except Exception:
                rec = {"level": "INFO", "module": "worker", "msg": line[len(EV_PREFIX):]}
            self._append_event(rec)
            return
        # 普通输出进“刷课日志”
        self._append_text(self.record_text, line + "\n", None)
        if self.running:
            self.bottom_label.configure(text=_short(line, 80))

    def _handle_exit(self, payload):
        pid = payload.get("pid")
        code = payload.get("code")
        info = self.processes.pop(pid, None)
        course = info.get("course") if info else ""
        level = "ERROR" if code not in (0, None) else "INFO"
        self._append_event({
            "level": level, "module": "gui",
            "msg": f"刷课进程已退出（PID {pid}，返回码 {code}）" + (f" · 《{course}》" if course else ""),
            "data": {"course": course, "code": code},
        })
        if not self.processes:
            self.running = False
            self._set_running_ui(False)
            self._append_event({"level": "SUCCESS", "module": "gui", "msg": "全部刷课进程已结束"})
            self._reload_courses(force=True, announce=False)
            self._refresh_progress()

    def _append_event(self, rec):
        rec = dict(rec or {})
        rec.setdefault("ts", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        rec.setdefault("level", "INFO")
        rec.setdefault("module", "app")
        rec.setdefault("msg", "")
        self.log_entries.append(rec)
        if len(self.log_entries) > 5000:
            self.log_entries = self.log_entries[-4000:]
        data = rec.get("data") or {}
        if isinstance(data, dict):
            if data.get("course"):
                self.current_course = str(data["course"])
            if data.get("chapter"):
                self.current_chapter = str(data["chapter"])
            if data.get("types"):
                self.metrics["pages"] += 1
            if rec.get("msg") == "题目数量识别完成":
                self.metrics["quizzes"] += 1
                try:
                    self.metrics["questions"] += int(data.get("count", 0) or 0)
                except Exception:
                    pass
            if rec.get("msg") == "已选择选项" or rec.get("msg") == "已选择多选项":
                self.metrics["answered"] += 1
            if rec.get("msg") == "视频处理完成" or "视频" in str(rec.get("msg", "")) and rec.get("level") == "SUCCESS":
                self.metrics["videos"] += 1
            if rec.get("level") == "ERROR":
                self.metrics["errors"] += 1
        self._update_metrics()
        # 合并批处理写入日志控件，避免每条事件都触发多次 Tk 文本更新
        self._log_batch.append(rec)
        if self._log_batch_job is None:
            try:
                self._log_batch_job = self.root.after(80, self._flush_log_batch)
            except Exception:
                self._flush_log_batch()
        # worker 登录后保存了课程列表：自动刷新 GUI 的课程下拉框
        msg = str(rec.get("msg") or "")
        if rec.get("module") == "course" and "保存课程列表成功" in msg:
            self.root.after(600, lambda: self._reload_courses(force=True, announce=False))
        if self.running:
            self._refresh_quick()
            if rec.get("level") in ("WARN", "ERROR"):
                self.bottom_label.configure(text=_short(rec.get("msg"), 90))

    def _update_metrics(self):
        try:
            shown = (self.metrics["pages"], self.metrics["quizzes"], self.metrics["questions"])
            if shown == self._last_metrics_shown:
                return
            self._last_metrics_shown = shown
            self.stat_labels["pages"].configure(text=str(shown[0]))
            self.stat_labels["quizzes"].configure(text=str(shown[1]))
            self.stat_labels["questions"].configure(text=str(shown[2]))
        except Exception:
            pass

    def _flush_log_batch(self):
        """批量刷新日志控件：一次事件循环内合并所有待写记录，减少 Tk 配置与滚动开销。"""
        self._log_batch_job = None
        batch = self._log_batch
        if not batch:
            return
        self._log_batch = []
        # 运行日志页
        if hasattr(self, "log_text"):
            try:
                self.log_text.configure(state="normal")
                for rec in batch:
                    self.log_text.insert("end", self._format_log(rec) + "\n", rec.get("level", "INFO"))
                if self.auto_scroll.get():
                    self.log_text.see("end")
                self.log_text.configure(state="disabled")
            except Exception:
                pass
        # 主页最近日志
        try:
            self.home_log.configure(state="normal")
            for rec in batch:
                self.home_log.insert("end", self._format_log(rec) + "\n", rec.get("level", "INFO"))
            lines = int(self.home_log.index("end-1c").split(".")[0])
            if lines > 80:
                self.home_log.delete("1.0", f"{lines - 80}.0")
            self.home_log.see("end")
            self.home_log.configure(state="disabled")
        except Exception:
            pass
        # 日志文件路径标签：每秒最多检查一次文件系统，避免每条事件都 listdir
        now = time.time()
        if hasattr(self, "log_path_label") and now - self._last_log_path_at >= 1.0:
            self._last_log_path_at = now
            try:
                path = latest_run_log() or "尚未生成"
                if path != self._last_log_path:
                    self._last_log_path = path
                    self.log_path_label.configure(text=f"日志文件：{path}")
            except Exception:
                pass

    def _format_log(self, rec):
        ts = _fmt_ts(rec.get("ts"))
        level = rec.get("level", "INFO")
        mod = rec.get("module", "app")
        msg = rec.get("msg", "")
        data = rec.get("data") or {}
        extra = ""
        if isinstance(data, dict):
            pairs = []
            for k, v in data.items():
                if k in ("traceback", "courses") or v in (None, "", [], {}):
                    continue
                pairs.append(f"{k}={_short(v, 40)}")
            if pairs:
                extra = "  " + " ".join(pairs[:6])
        return f"{ts}  [{level:<7}] [{mod:<8}] {msg}{extra}"

    def _render_logs(self):
        self._log_batch = []
        try:
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            threshold = {"全部": 0, "INFO+": 20, "WARN+": 30, "ERROR": 40}.get(
                self.level_filter.get(), 0)
            keyword = self.log_search.get().strip().lower() if hasattr(self, "log_search") else ""
            for rec in self.log_entries[-3000:]:
                if LEVEL_ORDER.get(rec.get("level", "INFO"), 20) < threshold:
                    continue
                line = self._format_log(rec)
                if keyword and keyword not in line.lower():
                    continue
                self.log_text.insert("end", line + "\n", rec.get("level", "INFO"))
            if self.auto_scroll.get():
                self.log_text.see("end")
            self.log_text.configure(state="disabled")
        except Exception:
            pass

    def clear_logs(self):
        self.log_entries = []
        self._log_batch = []
        self._render_logs()
        self.home_log.configure(state="normal")
        self.home_log.delete("1.0", "end")
        self.home_log.configure(state="disabled")

    def export_logs(self):
        try:
            os.makedirs("logs", exist_ok=True)
            path = os.path.join("logs", f"运行日志导出_{datetime.now():%Y%m%d_%H%M%S}.txt")
            with open(path, "w", encoding="utf-8") as f:
                for rec in self.log_entries:
                    f.write(self._format_log(rec) + "\n")
                    tb = (rec.get("data") or {}).get("traceback") if isinstance(rec.get("data"), dict) else None
                    if tb:
                        f.write(str(tb) + "\n")
            messagebox.showinfo("导出成功", f"已导出到：\n{os.path.abspath(path)}")
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    def open_log_dir(self):
        try:
            os.makedirs("logs", exist_ok=True)
            os.startfile(os.path.abspath("logs"))
        except Exception as e:
            messagebox.showerror("打开失败", str(e))

    # ==================================================================
    # 记录页面
    # ==================================================================
    def _append_text(self, widget, text, tag=None):
        try:
            widget.configure(state="normal")
            if tag:
                widget.insert("end", text, tag)
            else:
                widget.insert("end", text)
            lines = int(widget.index("end-1c").split(".")[0])
            if lines > 2000:
                widget.delete("1.0", f"{lines - 1500}.0")
            widget.see("end")
            widget.configure(state="disabled")
        except Exception:
            pass

    def show_record(self, name):
        entry = self.course_vido_entry if name == "刷课" else self.course_score_entry
        widget = self.record_text if name == "刷课" else self.score_txt
        course = entry.get()
        try:
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            path = fr"task\record\《{course}》的{name}记录.txt"
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    widget.insert("end", f.read())
            else:
                widget.insert("end", f"暂未查询到《{course}》的{name}记录")
            widget.configure(state="disabled")
        except Exception as e:
            try:
                widget.configure(state="normal")
                widget.insert("end", f"读取记录失败：{e}")
                widget.configure(state="disabled")
            except Exception:
                pass
        if name == "刷课":
            self._refresh_progress()

    def _refresh_progress(self):
        course = self.course_vido_entry.get() if hasattr(self, "course_vido_entry") else ""
        try:
            data = self.config.get_course_process()
            if course in data and isinstance(data[course], (list, tuple)) and len(data[course]) >= 2:
                done, total = data[course][0], max(1, data[course][1])
                pct = done / total
                self.course_progress_label.configure(text=f"课程进度：{done}/{total}  ({pct:.0%})")
                self.course_progress_bar.set(pct)
                self.progress_label.configure(text=f"课程进度：{done}/{total}  ({pct:.0%})")
                self.progress.set(pct)
            else:
                self.course_progress_label.configure(text="未查询到该课程的进度")
                self.course_progress_bar.set(0)
        except Exception:
            pass

    def delete_record(self, name):
        entry = self.course_vido_entry if name == "刷课" else self.course_score_entry
        path = fr"task\record\《{entry.get()}》的{name}记录.txt"
        if os.path.exists(path):
            if messagebox.askyesno("确认", "确定要删除吗？删除后无法恢复"):
                try:
                    os.remove(path)
                    messagebox.showinfo("提示", f"{name}记录已删除")
                except Exception as e:
                    messagebox.showerror("删除失败", str(e))
        else:
            messagebox.showwarning("提示", f"《{entry.get()}》的{name}记录不存在")
        self.show_record(name)

    def delete_huancun(self):
        from task.tool import question_cache as qcache
        items = qcache.list_items()
        if not items:
            messagebox.showinfo("题库缓存", "当前没有缓存的题目。")
            return
        if not messagebox.askyesno("清空题库缓存", f"确定删除全部 {len(items)} 条本地缓存题目吗？\n"
                                                 "清空后再次遇到这些题会重新请求 AI。"):
            return
        try:
            count = qcache.clear()
            messagebox.showinfo("题库缓存", f"已清空 {count} 条缓存题目")
        except Exception as e:
            messagebox.showerror("删除失败", str(e))
        self.show_question_bank()

    def show_question_bank(self):
        try:
            from task.tool import question_cache as qcache
            kw = ""
            try:
                kw = self.bank_search_var.get().strip().lower()
            except Exception:
                pass
            items = qcache.list_items()
            filtered = []
            for it in items:
                blob = (str(it.get('title', '')) + ' ' + str(it.get('qtype', '')) + ' ' +
                        ' '.join(it.get('options') or [])).lower()
                if not kw or kw in blob:
                    filtered.append(it)
            if hasattr(self, 'bank_count_label'):
                total = len(items)
                self.bank_count_label.configure(
                    text=f"共 {total} 题" if not kw else f"筛选 {len(filtered)} / {total} 题")
            self.tiku_text.configure(state="normal")
            self.tiku_text.delete("1.0", "end")
            blocks = []
            for it in filtered:
                qtype = it.get('qtype') or '题目'
                title = it.get('title') or ''
                opts = it.get('options') or []
                ans = it.get('answer') or []
                lines = [f"【{qtype}】{title}"]
                for idx, o in enumerate(opts):
                    letter = chr(ord('A') + idx) if idx < 26 else str(idx + 1)
                    mark = " ✓" if letter in ans or (len(opts) and o in [a for a in ans]) else ""
                    lines.append(f"    {letter}. {o}{mark}")
                ans_txt = '、'.join(str(a) for a in ans)
                lines.append(f"    答案：{ans_txt}   ｜   命中 {it.get('hits', 0)} 次   ｜   "
                             f"{it.get('created_at', '')}")
                blocks.append('\n'.join(lines))
            body = "\n\n" + ("─" * 68 + "\n\n").join(blocks) if blocks else "暂无缓存的题目"
            if not kw and not items:
                body = ("暂无缓存的题目\n\n"
                        "使用 DeepSeek AI 答题后，AI 成功作答的题目会自动保存到本地缓存（task/tool/question_cache.json）。\n"
                        "再次遇到相同题目时优先命中缓存直接作答，不再重复消耗 AI Token。")
            self.tiku_text.insert("end", body)
            self.tiku_text.configure(state="disabled")
        except Exception:
            write_gui_log("显示题库缓存失败:\n" + traceback.format_exc())

    def show_error(self):
        try:
            self.error_text.configure(state="normal")
            self.error_text.delete("1.0", "end")
            chunks = []
            for path in ("error.log",):
                if os.path.exists(path):
                    chunks.append(f"===== {path} =====\n")
                    with open(path, "r", encoding="utf-8", errors="replace") as f:
                        chunks.append(f.read()[-20000:])
            if os.path.isdir("logs"):
                crashes = sorted([f for f in os.listdir("logs") if f.startswith("崩溃日志")],
                                 reverse=True)[:3]
                for f in crashes:
                    chunks.append(f"\n===== logs/{f} =====\n")
                    with open(os.path.join("logs", f), "r", encoding="utf-8",
                              errors="replace") as fh:
                        chunks.append(fh.read()[-10000:])
            self.error_text.insert("end", "".join(chunks) or "暂无报错记录")
            self.error_text.configure(state="disabled")
        except Exception:
            pass

    # ---- 定时器回调 ----
    def _on_timer_set(self, start_str, end_str):
        self._timer_active = True
        self._timer_start_time = start_str
        self._timer_end_time = end_str
        self.account_info["timer_start"] = start_str
        self.account_info["timer_end"] = end_str
        self.account_info["timer_active"] = 1
        try:
            self.config.save_account(self.account_info)
        except Exception:
            pass
        self._append_event({"level": "INFO", "module": "gui",
                            "msg": f"定时刷课已开启：{start_str} ~ {end_str}"})

    def _on_timer_cancel(self):
        self._timer_active = False
        self.account_info["timer_active"] = 0
        try:
            self.config.save_account(self.account_info)
        except Exception:
            pass

    def _on_close(self):
        if self.processes:
            if not messagebox.askyesno("退出", "刷课仍在进行，确定要结束并退出吗？"):
                return
            self.stop()
        self.root.destroy()


def main():
    try:
        app = Start()
    except Exception as e:
        path = write_crash_log(e, "界面初始化失败")
        try:
            messagebox.showerror(
                "启动失败",
                f"界面初始化失败：\n{e}\n\n详细信息已写入：\n{path or 'logs 目录'}")
        except Exception:
            pass
        raise
    try:
        app.root.mainloop()
    except Exception as e:
        path = write_crash_log(e, "界面运行异常")
        try:
            messagebox.showerror("程序异常", f"{e}\n\n详细信息：{path}")
        except Exception:
            pass


if __name__ == "__main__":
    main()
