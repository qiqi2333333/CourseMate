"""设置页面 — 配置、账号、功能、高级设置的全部 UI 和交互逻辑"""
import json
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
from PIL import Image
from gui.tooltip import ToolTip

class SettingsPanel:
    def __init__(self, parent, config_manager, change_font,change_text_box,
                 get_font, get_colors, get_theme, root,_timer, on_refresh_courses=None):
        self.timer_end_time = '03:00:00'
        self.timer_start_time = '04:00:00'
        self.parent = parent
        self.config = config_manager
        self.change_font = change_font
        self.change_text_box=change_text_box
        self._get_font = get_font
        self._get_colors = get_colors
        self._get_theme = get_theme
        self.root = root
        self._timer=_timer
        self.on_refresh_courses = on_refresh_courses
        # v3：标准窗口行为——默认不再置顶，由用户在设置里自行开启
        self.is_topmost = False
        self.root.wm_attributes("-topmost", False)
        self.radio_var = tk.IntVar(value=1)
        self.dynamic_rows = []
        self.next_row = 4
        self.all_courses = []
        self.data = []
        self.pady = 7
        self._build_ui()

    @property
    def _font(self): return self._get_font()

    @property
    def _colors(self): return self._get_colors()

    @property
    def _theme_colors(self): return self._get_theme()

    def _build_ui(self):
        c = self._colors
        f = self._font
        bg = self._theme_colors[1]

        # 设置页整体放入可滚动容器：内容超出高度时出现滚动条，不再被裁剪
        self._scroll = ctk.CTkScrollableFrame(self.parent, fg_color='transparent',
                                              corner_radius=0, scrollbar_button_color='#EAEAEA')
        # 用 place 强制填满父容器，否则内容会把滚动容器撑大而失去滚动效果
        self._scroll.place(x=0, y=0, relwidth=1, relheight=1)
        host = self._scroll
        # 两列等宽 + 内容区可纵向拉伸：设置页不再缩在左上角
        try:
            host.grid_columnconfigure(0, weight=1, uniform="setcol")
            host.grid_columnconfigure(1, weight=1, uniform="setcol")
            host.grid_rowconfigure(2, weight=1)
        except Exception:
            pass

        cfg = ctk.CTkFrame(host, corner_radius=16, border_width=1,
                           fg_color='#FFFFFF', border_color="#E6E9F0")
        cfg.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        ctk.CTkLabel(cfg, text="⚙ 配置设置", font=("Microsoft YaHei", 13, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(8, 4))

        ctk.CTkLabel(cfg, text="浏览器:", font=f).grid(row=1, column=0, padx=6, pady=4, sticky="w")
        self.browser_entry = ctk.CTkComboBox(
            cfg, values=['复用登录态(Edge)', '复用登录态(Chrome)', 'edge', 'chrome', '不指定浏览器'], state='readonly',
            font=f, corner_radius=6, dropdown_fg_color=bg,
            dropdown_hover_color=c[0], button_color=c[0],
            button_hover_color=c[2], command=self._auto_fill_browser_driver)
        self.browser_entry.grid(row=1, column=1, padx=6, pady=4, sticky="w")

        ctk.CTkLabel(cfg, text="驱动:", font=f).grid(row=2, column=0, padx=6, pady=4, sticky="w")
        self.browser_driver_entry = ctk.CTkEntry(cfg, corner_radius=6, width=140)
        self.browser_driver_entry.grid(row=2, column=1, padx=6, pady=4, sticky="w")
        self.open_file_button = ctk.CTkButton(
            cfg, text="📁  选择文件", width=140, fg_color=c[0],
            hover_color=c[2], corner_radius=6, command=self._select_file)
        self.open_file_button.grid(row=3, column=1, padx=6, pady=4, sticky="w")

        ui = ctk.CTkFrame(host, corner_radius=16, border_width=1,
                          fg_color='#FFFFFF', border_color="#E6E9F0")
        ui.grid(row=1, column=0, sticky="nsew", padx=6, pady=6)
        ctk.CTkLabel(ui, text="🖥 界面设置", font=("Microsoft YaHei", 13, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=6, pady=(8, 4))

        ctk.CTkLabel(ui, text="字体设置:", font=f).grid(row=1, column=0, padx=6, pady=4, sticky="w")
        self.font_entry = ctk.CTkComboBox(
            ui, values=["Helvetica", "Microsoft YaHei", '微软雅黑', '宋体', '楷体', '黑体'],
            dropdown_fg_color=bg, dropdown_hover_color=c[0], state='readonly',
            font=f, corner_radius=6, button_color=c[0], button_hover_color=c[2])
        self.font_entry.grid(row=1, column=1, padx=6, pady=4, sticky="w")

        ctk.CTkLabel(ui, text="大小设置:", font=f).grid(row=2, column=0, padx=6, pady=4, sticky="w")
        self.size_entry = ctk.CTkComboBox(
            ui, values=['9','10','11','12','13','14','15','16'],
            dropdown_fg_color=bg, dropdown_hover_color=c[0], state='readonly',
            font=f, corner_radius=6, button_color=c[0], button_hover_color=c[2])
        self.size_entry.grid(row=2, column=1, padx=6, pady=4, sticky="w")

        ctk.CTkLabel(ui, text="窗口置顶:", font=f).grid(row=3, column=0, padx=6, pady=4, sticky="w")
        self.topmost_check = ctk.CTkSwitch(ui, text="", command=self._toggle_topmost)
        self.topmost_check.grid(row=3, column=1, padx=6, pady=4, sticky="w")
        # v3：默认关闭置顶（标准窗口），需要时用户自行打开

        self._build_account_section(bg, c, f)
        self._build_function_section(bg, c, f)
        self._build_detail_section(bg, c, f)
        self._build_ai_section(bg, c, f)

        self.save_button = ctk.CTkButton(
            host, text="💾 保存设置", command=self.save,
            font=("Microsoft YaHei", 13, "bold"), height=40,
            corner_radius=20, fg_color=c[0], hover_color=c[2])
        self.save_button.grid(row=4, column=0, columnspan=2, pady=20, padx=12)
        ui.rowconfigure(3, weight=1)

    def _build_ai_section(self, bg, c, f):
        """AI 接口设置（DeepSeek 官方 / OpenAI 兼容中转平台）"""
        from task.tool.api_settings import DEFAULT_MODEL, PRESET_MODELS
        host = self._scroll
        ai = ctk.CTkFrame(host, corner_radius=16, border_width=1,
                          fg_color='#FFFFFF', border_color="#E6E9F0")
        ai.grid(row=3, column=0, columnspan=2, sticky="nsew", padx=6, pady=6)
        ctk.CTkLabel(ai, text="🤖 AI 接口设置（DeepSeek / OpenAI 兼容）",
                     font=("Microsoft YaHei", 13, "bold")).grid(
            row=0, column=0, columnspan=4, sticky="w", padx=6, pady=(8, 4))

        ctk.CTkLabel(ai, text="API Key:", font=f).grid(row=1, column=0, padx=6, pady=4, sticky="w")
        self.api_key_entry = ctk.CTkEntry(ai, show='*', corner_radius=6, width=300)
        self.api_key_entry.grid(row=1, column=1, padx=6, pady=4, sticky="w")
        self.show_api_key_btn = ctk.CTkButton(
            ai, text="显示", fg_color='transparent', text_color=c[0],
            hover_color=bg, width=44, height=24, font=("Microsoft YaHei", 11),
            command=self._show_api_key)
        self.show_api_key_btn.grid(row=1, column=2, padx=2, pady=4, sticky="w")
        self.test_api_btn = ctk.CTkButton(
            ai, text="测试连接", fg_color=c[0], hover_color=c[2],
            corner_radius=6, width=88, height=24, font=("Microsoft YaHei", 11),
            command=self._test_api_connection)
        self.test_api_btn.grid(row=1, column=3, padx=6, pady=4, sticky="w")

        ctk.CTkLabel(ai, text="接口地址:", font=f).grid(row=2, column=0, padx=6, pady=4, sticky="w")
        self.api_base_entry = ctk.CTkEntry(
            ai, corner_radius=6, width=300,
            placeholder_text="留空使用 https://api.deepseek.com")
        self.api_base_entry.grid(row=2, column=1, columnspan=3, padx=6, pady=4, sticky="w")

        ctk.CTkLabel(ai, text="模型名称:", font=f).grid(row=3, column=0, padx=6, pady=4, sticky="w")
        self.api_model_entry = ctk.CTkComboBox(
            ai, values=list(PRESET_MODELS), state='normal',
            dropdown_fg_color=bg, dropdown_hover_color=c[0], font=f,
            corner_radius=6, button_color=c[0], button_hover_color=c[2])
        self.api_model_entry.set(DEFAULT_MODEL)
        self.api_model_entry.grid(row=3, column=1, columnspan=3, padx=6, pady=4, sticky="w")
        ToolTip(self.api_base_entry, "DeepSeek 官方留空即可；中转平台填 Base URL（通常需以 /v1 结尾）")
        self.ai_panel = ai

    def _toggle_topmost(self):
        self.is_topmost = bool(self.topmost_check.get())
        self.root.wm_attributes("-topmost", self.is_topmost)

    def _build_account_section(self, bg, c, f):
        host = self._scroll
        msg = ctk.CTkFrame(host, corner_radius=16, border_width=1,
                           fg_color='#FFFFFF', border_color="#E6E9F0")
        msg.grid(row=2, column=0, sticky="nsew", padx=6, pady=6)
        ctk.CTkLabel(msg, text="👤 账号信息", font=("Microsoft YaHei", 13, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=6, pady=(8, 4))

        ctk.CTkLabel(msg, text="账号:", font=f).grid(row=1, column=0, padx=6, pady=4, sticky="w")
        self.phone_number_entry = ctk.CTkEntry(msg, corner_radius=6, width=140)
        self.phone_number_entry.grid(row=1, column=1, padx=6, pady=4, sticky="w")

        ctk.CTkLabel(msg, text="密码:", font=f).grid(row=2, column=0, padx=6, pady=4, sticky="w")
        self.password_entry = ctk.CTkEntry(msg, show='*', corner_radius=6, width=140)
        self.password_entry.grid(row=2, column=1, padx=(6, 0), pady=4, sticky="w")
        show_img = ctk.CTkImage(light_image=Image.open(r"task\img\show.png"), size=(16, 12))
        self.show_pwd_btn = ctk.CTkButton(msg, text="", fg_color='transparent',
                                          image=show_img, command=self._show_password,
                                          font=f, width=5, height=10)
        self.show_pwd_btn.grid(row=2, column=2, padx=0, pady=4, sticky=tk.W)

        ctk.CTkLabel(msg, text="课程名称:", font=f).grid(row=3, column=0, padx=6, pady=4, sticky="w")
        self.cour_entry = ctk.CTkComboBox(
            msg, values=[], state='normal', dropdown_fg_color=bg,
            dropdown_hover_color=c[0], font=f, corner_radius=6, button_color=c[0])
        self.cour_entry.grid(row=3, column=1, padx=6, pady=4, sticky="w")
        add_img = ctk.CTkImage(light_image=Image.open(r"task\img\add.png"), size=(18, 19))
        self.add_course_btn = ctk.CTkButton(
            msg, text="", fg_color='transparent', image=add_img,
            command=lambda: self.add_course(''), width=5, height=5)
        self.add_course_btn.grid(row=3, column=2, padx=1, pady=4, sticky=tk.W)
        ToolTip(self.add_course_btn, "添加课程")
        self.refresh_course_btn = ctk.CTkButton(
            msg, text="刷新课程", fg_color='transparent', width=64, height=24,
            font=("Microsoft YaHei", 11), text_color=c[0],
            hover_color=bg, command=self.refresh_courses)
        self.refresh_course_btn.grid(row=3, column=3, padx=(2, 4), pady=4, sticky=tk.W)
        ToolTip(self.refresh_course_btn, "从 task/tool/course_name.json 重新读取账号已有课程")
        self.message_set_frame = msg

    def _build_function_section(self, bg, c, f):
        host = self._scroll
        func = ctk.CTkFrame(host, corner_radius=16, border_width=1,
                            fg_color='#FFFFFF', border_color="#E6E9F0")
        func.grid(row=0, column=1, sticky="nsew", padx=6, pady=6)
        ctk.CTkLabel(func, text="🚀 功能设置", font=("Microsoft YaHei", 13, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=6, pady=(8, 4))
        self.radio_button_1 = ctk.CTkRadioButton(
            func, text="自动刷课答题", variable=self.radio_var, value=1,
            command=self.function_choice, font=f)
        self.radio_button_2 = ctk.CTkRadioButton(
            func, text="自动完成作业", variable=self.radio_var, value=2,
            command=self.function_choice, font=f)
        self.radio_button_3 = ctk.CTkRadioButton(
            func, text="自动完成考试", variable=self.radio_var, value=3,
            command=self.function_choice, font=f)
        self.radio_button_1.grid(row=1, column=1, columnspan=3, padx=12, pady=6, sticky="w")
        self.radio_button_2.grid(row=2, column=1, columnspan=3, padx=12, pady=6, sticky="w")
        self.radio_button_3.grid(row=3, column=1, columnspan=3, padx=12, pady=6, sticky="w")
        self.function_set_frame = func

    def _build_detail_section(self, bg, c, f):
        host = self._scroll
        det = ctk.CTkFrame(host, corner_radius=16, border_width=1,
                           fg_color='#FFFFFF', border_color="#E6E9F0")
        det.grid(row=1, column=1, rowspan=2, sticky="nsew", padx=6, pady=6)
        ctk.CTkLabel(det, text="🔧 高级设置", font=("Microsoft YaHei", 13, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=6, pady=(8, 4))

        self.question_label = ctk.CTkLabel(det, text="章节测验:", font=f)
        self.question_entry = ctk.CTkComboBox(
            det, values=['DeepSeek AI', '随机答题', "不刷题"],
            dropdown_fg_color=bg, dropdown_hover_color=c[0], font=f,
            corner_radius=6, state='readonly', button_color=c[0],
            command=self.shua_ti_choice)

        self.after_finish_question = ctk.CTkLabel(det, text="提交方式:", font=f)
        self.after_finish_question_entry = ctk.CTkComboBox(
            det, values=["仅自动保存", '强制自动提交', '搜到60%的题自动提交',
                         '搜到70%的题自动提交', '搜到80%的题自动提交',
                         '搜到90%的题自动提交', '搜到100%的题自动提交'],
            dropdown_fg_color=bg, dropdown_hover_color=c[0], font=f,
            corner_radius=6, state='readonly', button_color=c[0])
        ToolTip(self.after_finish_question_entry,
                "仅自动保存：只保存不提交\n搜到 xx% 的题自动提交：答出比例达到 xx% 才提交，否则仅保存")

        self.vido_question_label = ctk.CTkLabel(det, text="视频题目:", font=f)
        self.vido_question_entry = ctk.CTkComboBox(
            det, values=['DeepSeek AI', '随机答题'],
            dropdown_fg_color=bg, dropdown_hover_color=c[0], font=f,
            corner_radius=6, state='readonly', button_color=c[0],
            command=lambda _: self.shua_ti_choice('视频题目'))

        self.discussion_label = ctk.CTkLabel(det, text="讨论:", font=f)
        self.discussion_entry = ctk.CTkComboBox(
            det, values=['DeepSeek AI', '复制已有回复', '跳过讨论'],
            dropdown_fg_color=bg, dropdown_hover_color=c[0], font=f,
            corner_radius=6, state='readonly', button_color=c[0],
            command=lambda _: self.shua_ti_choice('讨论'))

        self.speed_label = ctk.CTkLabel(det, text="倍速设置:", font=f)
        self.speed_entry = ctk.CTkComboBox(
            det, values=['1','2','3','4','5','6','8','10','16'],
            dropdown_fg_color=bg, dropdown_hover_color=c[0], font=f,
            corner_radius=6, state='readonly', command=self._hint, button_color=c[0])

        self.pass_face_label = ctk.CTkLabel(det, text="跳过人脸:", font=f)
        self.pass_face_check = ctk.CTkSwitch(det, text="", progress_color=c[0])
        ToolTip(self.pass_face_check, "只有当你的课程需要人脸认证时才开启")

        self.pass_vido_label = ctk.CTkLabel(det, text='秒过视频:', font=f)
        self.pass_vido_check = ctk.CTkSwitch(det, text="", command=self._change_speed, progress_color=c[0])
        ToolTip(self.pass_vido_check, "只有在视频可以拖动进度条的情况下\n才会有效")

        self.lock_screen_label = ctk.CTkLabel(det, text="防锁屏:", font=f)
        self.lock_screen_check = ctk.CTkSwitch(det, text="",width=20, progress_color=c[0])

        self.timer_label=ctk.CTkLabel(det,text='定时刷课:',font=f)
        self.timer_check=ctk.CTkSwitch(det, text="",command=self.open_timer_window,)

        self.keep_browser_label = ctk.CTkLabel(det, text="结束后浏览器:", font=f)
        self.keep_browser_entry = ctk.CTkComboBox(
            det, values=['保留浏览器窗口', '自动关闭浏览器'],
            dropdown_fg_color=bg, dropdown_hover_color=c[0], font=f,
            corner_radius=6, state='readonly', button_color=c[0])
        ToolTip(self.keep_browser_entry,
                "保留浏览器窗口：刷完或出错时保留浏览器页面，方便查看停在哪一步\n"
                "自动关闭浏览器：刷完或出错时自动关闭浏览器，并让任务自动结束回到空闲")

        self.homework_label = ctk.CTkLabel(det, text="选择作业:", font=f)
        self.homework_entry = ctk.CTkComboBox(
            det, values=['手动选择', '自动选择'],
            dropdown_fg_color=bg, dropdown_hover_color=c[0], state='readonly',
            font=f, corner_radius=6, command=self._prompt, button_color=c[0])
        self.detail_set_frame = det

    def open_timer_window(self):
        if self.timer_check.get():
            self._timer.open(self.timer_start_time, self.timer_end_time)
        else:
            self._timer.cancel()


    def _change_speed(self):
        if self.pass_vido_check.get():
            self.speed_entry.set('1')
            self.speed_entry.configure(state='disabled')
            messagebox.showinfo('提示', '只有在视频可以拖动进度条的情况下才会有效')
        else:
            self.speed_entry.configure(state='normal')

    def set_course_values(self, courses):
        """刷新课程下拉框（登录后自动拉取的课程列表）。"""
        courses = list(dict.fromkeys([str(c).strip() for c in (courses or [])
                                      if str(c).strip()]))
        if not courses:
            return
        self.data = courses
        self.cour_entry.configure(values=tuple(courses))
        # 只在用户没填课程时自动填入第一门，避免覆盖用户已选课程
        if not self.cour_entry.get().strip():
            self.cour_entry.set(courses[0])

    def refresh_courses(self):
        """手动刷新：优先走主窗口回调（同时刷新所有下拉框）。"""
        try:
            if self.on_refresh_courses is not None:
                courses = self.on_refresh_courses()
                if not courses:
                    messagebox.showinfo("提示", "还没有拉取到课程。请先登录并开始一次刷课，\n"
                                                "程序会自动保存账号内的课程列表。")
                return
            phone = self.phone_number_entry.get().strip()
            courses = self.config.load_courses(phone) if phone else []
            if courses:
                self.set_course_values(courses)
            else:
                messagebox.showinfo("提示", "还没有拉取到课程。请先登录并开始一次刷课。")
        except Exception as e:
            messagebox.showerror("刷新失败", str(e))

    def add_course(self, cour_name):
        row = self.next_row
        self.next_row += 1
        if row >= 6:
            messagebox.showwarning('警告', '最多只能添加3门课程')
            self.next_row -= 1
            return
        c, f, bg = self._colors, self._font, self._theme_colors[1]
        entry = ctk.CTkComboBox(
            self.message_set_frame, values=self.data, state='normal',
            dropdown_fg_color=bg, dropdown_hover_color=c[0],
            font=f, corner_radius=6, button_color=c[0])
        entry.set(cour_name)
        entry.grid(row=row, column=1, padx=6, pady=4, sticky="w")
        del_btn = ctk.CTkButton(
            self.message_set_frame, text="✖", width=20,
            fg_color="#F87171", hover_color="#EF4444",
            command=lambda: self._delete_course_row(entry, del_btn, row))
        del_btn.grid(row=row, column=2, padx=2, pady=4, sticky=tk.W)
        tip = ToolTip(del_btn, "删除该课程")
        self.dynamic_rows.append((entry, del_btn, row, tip))
        if row == 5 and len(self.dynamic_rows) >= 2:
            prev_entry, prev_del_btn, prev_row, prev_tip = self.dynamic_rows[-2]
            prev_del_btn.configure(state='disabled')
            prev_tip.set_text("请先删除最后一个课程")

    def _delete_course_row(self, entry, del_btn, row):
        entry.destroy()
        del_btn.destroy()
        for i, (e, d, r, tip) in enumerate(self.dynamic_rows):
            if e == entry:
                self.dynamic_rows.pop(i)
                break
        self.next_row -= 1
        if self.next_row == 5 and len(self.dynamic_rows) >= 1:
            last_entry, last_del_btn, last_row, last_tip = self.dynamic_rows[-1]
            last_del_btn.configure(state='normal')
            last_tip.set_text("删除该课程")

    def function_choice(self):
        if self.radio_var.get() == 1:
            self._show_brush_mode()
        elif self.radio_var.get() == 2:
            self._show_homework_mode()
        else:
            messagebox.showinfo('提示', '该功能还在开发中...,敬请期待')
            self.radio_var.set(1)
            self.function_choice()

    def _show_brush_mode(self):
        self.question_label.configure(text='章节测验:')
        self.question_label.grid(row=4, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.question_entry.grid(row=4, column=2, padx=5, pady=self.pady, sticky=tk.W)
        self.after_finish_question_entry.configure(values=[
            "仅自动保存", '强制自动提交', '搜到60%的题自动提交',
            '搜到70%的题自动提交', '搜到80%的题自动提交',
            '搜到90%的题自动提交', '搜到100%的题自动提交'])
        self.vido_question_label.grid(row=6, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.vido_question_entry.grid(row=6, column=2, padx=5, pady=self.pady, sticky=tk.W)
        self.discussion_label.grid(row=7, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.discussion_entry.grid(row=7, column=2, padx=5, pady=self.pady, sticky=tk.W)
        self.question_entry.configure(values=['DeepSeek AI', '随机答题', '不刷题'])
        # 提交方式在章节测验模式同样显示，作为独立选项
        self.after_finish_question.grid(row=5, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.after_finish_question_entry.grid(row=5, column=2, padx=5, pady=self.pady, sticky=tk.W)
        self.speed_label.grid(row=9, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.speed_entry.grid(row=9, column=2, padx=5, pady=self.pady, sticky=tk.W)
        self.pass_face_label.grid(row=10, column=1, padx=5, pady=5, sticky=tk.W)
        self.pass_face_check.grid(row=10, column=2, padx=0, pady=5, sticky=tk.W)
        self.pass_vido_label.grid(row=11, column=1, padx=5, pady=5, sticky=tk.W)
        self.pass_vido_check.grid(row=11, column=2, padx=0, pady=5, sticky=tk.W)
        self.lock_screen_label.grid(row=11, column=2, padx=5, pady=5, sticky=tk.E)
        self.lock_screen_check.grid(row=11, column=3, padx=0, pady=5, sticky=tk.W)
        self.timer_label.grid(row=12, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.timer_check.grid(row=12, column=2, padx=0, pady=5, sticky=tk.W)
        self.keep_browser_label.grid(row=13, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.keep_browser_entry.grid(row=13, column=2, padx=5, pady=self.pady, sticky=tk.W)
        self.homework_label.grid_forget()
        self.homework_entry.grid_forget()

    def _show_homework_mode(self):
        self.question_label.configure(text='作业答题')
        self.question_label.grid(row=4, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.question_entry.grid(row=4, column=2, padx=5, pady=self.pady, sticky=tk.W)
        self.question_entry.set('随机答题')
        self.question_entry.configure(values=['DeepSeek AI', '随机答题'])
        self.after_finish_question.grid(row=5, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.after_finish_question_entry.grid(row=5, column=2, padx=5, pady=self.pady, sticky=tk.W)
        # 不再强制覆盖为“仅自动保存”：保存不提交不会增加章节进度。
        if not self.after_finish_question_entry.get():
            self.after_finish_question_entry.set('强制自动提交')
        self.after_finish_question_entry.configure(
            values=["仅自动保存", '强制自动提交', '搜到60%的题自动提交',
                    '搜到70%的题自动提交', '搜到80%的题自动提交',
                    '搜到90%的题自动提交', '搜到100%的题自动提交'])
        self.homework_label.grid(row=9, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.homework_entry.grid(row=9, column=2, padx=5, pady=self.pady, sticky=tk.W)
        self.keep_browser_label.grid(row=13, column=1, padx=5, pady=self.pady, sticky=tk.W)
        self.keep_browser_entry.grid(row=13, column=2, padx=5, pady=self.pady, sticky=tk.W)
        for w in [self.speed_label, self.speed_entry, self.lock_screen_label,
                  self.lock_screen_check, self.vido_question_label,
                  self.vido_question_entry, self.discussion_label,
                  self.discussion_entry, self.pass_vido_label, self.pass_vido_check]:
            w.grid_forget()

    def shua_ti_choice(self, event=None):
        if self.question_entry.get() == '随机答题' and event not in ('视频题目', '讨论'):
            messagebox.showinfo('提示', '请谨慎选择，只有在章节测验不计入总成绩的情况下才能使用...')

    def _show_api_key(self):
        self.api_key_entry.configure(show='' if self.api_key_entry.cget('show') == '*' else '*')
        self.show_api_key_btn.configure(text='隐藏' if self.api_key_entry.cget('show') == '' else '显示')

    def _test_api_connection(self):
        from task.tool.api_settings import test_connection
        key = self.api_key_entry.get().strip()
        base = self.api_base_entry.get().strip()
        model = self.api_model_entry.get().strip()

        def worker():
            ok, msg = test_connection(key, base, model)
            self.root.after(0, lambda: messagebox.showinfo('连接成功' if ok else '连接失败', msg))

        threading.Thread(target=worker, daemon=True).start()

    def _auto_fill_browser_driver(self, choice):
        self.browser_driver_entry.configure(state='normal')
        self.browser_driver_entry.delete(0, tk.END)
        if choice in ("复用登录态(Edge)", "复用登录态(Chrome)", "不指定浏览器"):
            # nffl1.0：Playwright 不需要独立驱动文件
            self.browser_driver_entry.insert(0, "无需填写（Playwright）")
            self.browser_driver_entry.configure(state='disabled')
        else:
            self.browser_driver_entry.insert(0, "无需填写（Playwright）")
            self.browser_driver_entry.configure(state='disabled')

    def _select_file(self):
        path = filedialog.askopenfilename(title="选择文件", filetypes=[("", "*.exe")])
        if path:
            self.browser_driver_entry.delete(0, tk.END)
            self.browser_driver_entry.insert(tk.END, path)

    def _show_password(self):
        self.password_entry.configure(
            show='' if self.password_entry.cget('show') == '*' else '*')

    def _hint(self, speed):
        if int(speed) > 2:
            messagebox.showinfo('提示', '倍数过高，已完成的任务点可能会被清空，请谨慎使用')

    def _prompt(self, choice):
        if choice == '自动选择':
            messagebox.showinfo('提示', '默认会从第一个未完成的作业开始刷...')
        else:
            messagebox.showinfo('提示', '到达作业页面后请手动选择您要刷的作业...')

    def save(self):
        account = self.config.get_account()
        if not self._validate():
            return
        account['user_notice'] = 'False'
        account['browser'] = self.browser_entry.get()
        account['phone_number'] = self.phone_number_entry.get().replace('\n', '').strip()
        account['password'] = self.password_entry.get().replace('\n', '').strip()
        courses = [self.cour_entry.get().replace('\n', '').strip()]
        courses += [e.get().replace('\n', '').strip() for e, _, _, _ in self.dynamic_rows
                    if e.get().strip()]
        courses = list(dict.fromkeys([c for c in courses if c]))
        self.all_courses = courses
        account['cour'] = courses
        account['choice'] = self.question_entry.get()
        account['after_finish_question'] = self.after_finish_question_entry.get()
        account['video_title_choice'] = self.vido_question_entry.get()
        account['discussion_choice'] = self.discussion_entry.get()
        account['speed'] = self.speed_entry.get()
        account['homework'] = self.homework_entry.get()
        account['task_type'] = '章节' if self.radio_var.get() == 1 else '作业'
        account['font_type'] = self.font_entry.get()
        account['font_size'] = self.size_entry.get()
        account['pass_face'] = self.pass_face_check.get()
        account['pass_vido'] = self.pass_vido_check.get()
        account['lock_screen'] = self.lock_screen_check.get()
        account['radio_var'] = self.radio_var.get()
        account['API_KEY'] = self.api_key_entry.get().replace('\n', '').strip()
        account['API_BASE'] = self.api_base_entry.get().replace('\n', '').strip()
        account['API_MODEL'] = self.api_model_entry.get().replace('\n', '').strip()
        account['keep_browser_open'] = self.keep_browser_entry.get() != '自动关闭浏览器'

        if messagebox.askokcancel('确认保存', '你确定要保存吗？'):
            if self.config.save_account(account):
                self.config.save_courses(account['phone_number'], courses)
                messagebox.showinfo('', '保存成功')
                self.change_font()
                self.change_text_box(self.all_courses)
                self.root.update()
            else:
                messagebox.showerror('警告', '保存失败，请以管理员权限运行')

    def _validate(self):
        checks = [
            (self.browser_entry.get(), '请选择浏览器'),
            (self.phone_number_entry.get(), '请填写手机号'),
            (self.password_entry.get(), '请填写密码'),
            (self.cour_entry.get(), '请填写课程名称'),
            (self.question_entry.get(), '请完成章节测验刷题设置'),
        ]
        for val, msg in checks:
            if not val:
                messagebox.showerror('警告', msg)
                return False
        if self.radio_var.get() == 1:
            if not self.vido_question_entry.get():
                messagebox.showerror('警告', '请完成视频题目设置')
                return False
            if not self.discussion_entry.get():
                messagebox.showerror('警告', '请完成讨论设置')
                return False
            if not self.speed_entry.get():
                messagebox.showerror('警告', '请填写倍数')
                return False
        if self.radio_var.get() == 2 and not self.homework_entry.get():
            messagebox.showerror('警告', '请填写作业选择形式')
            return False
        ai_choices = (self.question_entry.get(), self.vido_question_entry.get(),
                      self.discussion_entry.get())
        if 'DeepSeek AI' in ai_choices and not self.api_key_entry.get().strip():
            messagebox.showerror('警告', '已选择 DeepSeek AI 答题，请在「AI 接口设置」填写 API Key')
            return False
        return True

    def load_data(self, data):
        self.data = data or []
        account = self.config.get_account() or {}
        self.cour_entry.configure(values=tuple(self.data))
        browser = account.get('browser') or '复用登录态(Edge)'
        if browser not in ('复用登录态(Edge)', '复用登录态(Chrome)', 'edge', 'chrome', '不指定浏览器'):
            browser = '复用登录态(Edge)'
        self.browser_entry.set(browser)
        # nffl1.0：Playwright 不需要驱动文件
        self.browser_driver_entry.insert(0, '无需填写（Playwright）')
        self.browser_driver_entry.configure(state=tk.DISABLED)
        self.speed_entry.set(account.get('speed') or '1')
        self.phone_number_entry.insert(0, account.get('phone_number', ''))
        self.password_entry.insert(0, account.get('password', ''))
        cour_list = account.get('cour') or ['']
        cour_list = list(dict.fromkeys([str(c).strip() for c in cour_list if str(c).strip()])) or ['']
        self.cour_entry.set(cour_list[0] if cour_list else '')
        self.question_entry.set(account.get('choice') or '不刷题')
        self.after_finish_question_entry.set(
            account.get('after_finish_question') or '强制自动提交')
        self.timer_start_time = account.get('timer_start', '04:00:00')
        self.timer_end_time = account.get('timer_end', '03:00:00')
        self.vido_question_entry.set(account.get('video_title_choice') or '随机答题')
        self.discussion_entry.set(account.get('discussion_choice') or '跳过讨论')
        self.homework_entry.set(account.get('homework') or '自动选择')
        from task.tool.api_settings import DEFAULT_MODEL
        self.api_key_entry.insert(0, account.get('API_KEY', ''))
        self.api_base_entry.insert(0, account.get('API_BASE', ''))
        self.api_model_entry.set(account.get('API_MODEL') or DEFAULT_MODEL)
        self.radio_var.set(account.get('radio_var') or 1)
        keep_raw = account.get('keep_browser_open', True)
        keep_bool = str(keep_raw).lower() not in ('false', '0', 'no')
        self.keep_browser_entry.set('保留浏览器窗口' if keep_bool else '自动关闭浏览器')
        for attr, key in [('pass_face_check', 'pass_face'),
                          ('pass_vido_check', 'pass_vido'), ('lock_screen_check', 'lock_screen'),
                          ('timer_check', 'timer_active')]:
            getattr(self, attr).select() if account.get(key, 0) else getattr(self, attr).deselect()
        try:
            self.font_entry.set(account.get('font_type') or 'Microsoft YaHei')
            self.size_entry.set(account.get('font_size') or '13')
            self.change_font()
        except Exception:
            pass
        for name in cour_list[1:]:
            self.add_course(name)

    @property
    def comboboxes(self):
        return [self.speed_entry, self.question_entry, self.cour_entry,
                self.size_entry, self.homework_entry, self.font_entry,
                self.browser_entry, self.vido_question_entry,
                self.discussion_entry, self.after_finish_question_entry,
                self.api_model_entry]

    @property
    def switches(self):
        return [self.topmost_check, self.pass_face_check,self.timer_check,
                self.lock_screen_check, self.pass_vido_check]

    @property
    def buttons(self):
        return [self.save_button, self.open_file_button, self.show_api_key_btn,
                self.test_api_btn]