"""管理本地项目并运行 Git bundle 同步的桌面窗口。"""

import sys
import tkinter as tk
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from time import perf_counter
from tkinter import filedialog, font, ttk

sys.dont_write_bytecode = True

from bundle_git import SyncError, list_local_branches
from desktop_settings import AppSettings, Connection, CredentialStore, Project, SettingsStore
from desktop_sync import default_project_name, find_repository, inspect_folder, inspect_repository
from desktop_worker import SyncWorker
from sync_bundle import KIND_FOLDER, KIND_GIT
from desktop_widgets import (
    ButtonIcon, CheckItem, PasswordEntry, ProjectList, RoundedPanel, ScrollThumb,
    ToggleSwitch, adopt_macos_window_chrome, attach_tooltip, brand_logo, button_style, draw_glow,
    ellipsize, empty_state_icon, entry_style, gradient_color, vector_icon, wrap_two_lines,
)


BACKGROUND = "#f8f9fb"
PANEL = "#ffffff"
INK = "#211f2e"
TEXT = "#374151"
MUTED = "#6b7280"
FAINT = "#9ca3af"
SIDEBAR = "#f5f2fb"
SIDEBAR_HOVER = "#ece7f8"
SIDEBAR_LINE = "#e6e7eb"
SIDEBAR_DIVIDER = "#e8eaee"
SIDEBAR_MUTED = "#8b86a0"
SIDEBAR_ICON = "#8f929a"
SEARCH_HINT = FAINT
BORDER = "#ececef"
BUTTON_BORDER = "#dedfe1"
INPUT_BORDER = "#dbdcde"
DIVIDER = "#efeff1"
FIELD_FILL = "#fbfafe"
MENU_FIELD = "#f3f1f9"
MENU_FIELD_FOCUS = "#ddd6ee"
MENU_BORDER = "#e4ddf2"
ACCENT = "#6a5cf5"
ACCENT_ACTIVE = "#5847e8"
TINT = "#eae5f9"
NAV_ACTIVE = "#e8e6f6"
ICON_TILE = "#f0eefb"
PILL_FILL = "#f4f4f5"
PILL_BORDER = "#ececef"
GRADIENT = ("#5a54e9", "#9150f2")
GRADIENT_HOVER = ("#4f49dc", "#8646e6")
GLOW = "#7a63ee"
ERROR = "#c0392f"
ERROR_FILL = "#fdf0ef"
ERROR_BORDER = "#f0cbc7"
SUCCESS = "#12a150"
SUCCESS_FILL = "#f0faf3"
SUCCESS_BORDER = "#d9f0e1"
READY_FILL = "#e8f8ee"
READY_BORDER = "#c6ead6"
READY_TEXT = "#2f8f5f"
READY_DOT = "#34b17a"
BUSY_FILL = "#eeecfd"
BUSY_BORDER = "#dcd7fa"


class SyncApp:
    def __init__(self, root, settings_store=None, credential_store=None):
        self.root = root
        self.settings_store = settings_store if settings_store is not None else SettingsStore()
        self.credential_store = credential_store if credential_store is not None else CredentialStore()
        self.settings = AppSettings()
        self.ready = False
        self.busy = False
        self.branch = ""
        self.kind = KIND_GIT
        # 项目可用（仓库或文件夹有效）时才允许上传／拉取。
        self.target_ready = False
        self.events = Queue()
        self.worker = None
        self.stopping = False
        self.closing = False
        self.project_logs = {}
        self.operation_started = None
        self.success_notice = None
        self.success_notice_after = None
        self.title = tk.StringVar(root, "选择项目")
        self.display_title = tk.StringVar(root, "选择项目")
        self.breadcrumb = tk.StringVar(root, "项目管理")
        self.project_count = tk.StringVar(root, "0")
        self.heading_status_text = tk.StringVar(root)
        self.project_query = tk.StringVar(root)
        self.repo_path = tk.StringVar(root)
        self.repo_display = tk.StringVar(root)
        self.repo_title = tk.StringVar(root, "本地仓库")
        self.repo_badge = tk.StringVar(root, "Git 已就绪")
        self.branch_text = tk.StringVar(root)
        self.branch_display = tk.StringVar(root)
        self.sync_name = tk.StringVar(root)
        self.sync_display = tk.StringVar(root)
        self.target_path = tk.StringVar(root)
        self.target_display = tk.StringVar(root)
        self.connection_summary = tk.StringVar(root)
        self.hint_text = tk.StringVar(root)
        self.branch_menu = None
        self.branch_menu_anchor = None
        self.branch_menu_buttons = []
        self.branch_menu_branches = []
        self.branch_menu_canvas = None
        self.branch_menu_inner = None
        self.branch_menu_search = None
        self.branch_menu_active = 0
        self.branch_menu_root_size = None

        root.title("ZFile 代码同步")
        root.geometry("1180x822")
        root.minsize(980, 760)
        root.configure(background=BACKGROUND)
        self.app_icon = tk.PhotoImage(file=str(Path(__file__).resolve().parent / "assets" / "app-icon.png"))
        # 同时设置运行中的 Dock／任务栏图标，避免 Python 的默认空白图标。
        root.iconphoto(True, self.app_icon)
        # macOS 让内容延伸到交通灯下方，窗口高度补回被标题栏占用的部分。
        self.titlebar_offset = adopt_macos_window_chrome(root, hide_title=True)
        if self.titlebar_offset:
            root.geometry(f"1180x{822 + self.titlebar_offset}")
            root.minsize(980, 760 + self.titlebar_offset)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Control-o>", lambda event: self.add_project())
        if sys.platform == "darwin":
            root.bind("<Command-o>", lambda event: self.add_project())
            # Mac 菜单和 Dock 的“退出”也走同一清理流程，不能直接销毁窗口。
            root.createcommand("tk::mac::Quit", self.close)
        self.configure_styles()
        self.build()
        root.bind("<Button-1>", self.on_root_click, add="+")
        root.bind("<Configure>", self.on_root_configure, add="+")
        root.bind("<Escape>", self.on_root_escape, add="+")
        self.project_query.trace_add("write", lambda *args: (self.render_project_list(), self.update_search_hint()))
        self.set_busy(False)
        root.after_idle(self.restore_settings)

    def configure_styles(self):
        """浅薰衣草侧栏配浅灰内容区与白色卡片，按钮继续使用可键盘操作的 ttk.Button。"""
        style = ttk.Style(self.root)
        style.theme_use("clam")
        self.body_font = font.nametofont("TkDefaultFont")
        self.body_font.configure(size=-15)
        families = set(font.families(self.root))
        # macOS 保留系统字体：拉丁字符与数字使用 SF，中文自动回退到苹方，和设计稿一致。
        if sys.platform == "win32":
            text_family = next((name for name in ("Microsoft YaHei UI",) if name in families), None)
            if text_family:
                self.body_font.configure(family=text_family)

        def sized(size, weight="normal"):
            # 字号用像素（负值）：Tk 在 Mac 与 Windows 都以 96 dpi 为基准，像素字号才能和设计稿一一对应。
            typeface = self.body_font.copy()
            typeface.configure(size=-size, weight=weight)
            return typeface

        self.title_font = sized(38, "bold")
        self.brand_font = sized(22, "bold")
        self.section_font = sized(18, "bold")
        self.log_font = sized(18, "bold")
        self.action_font = sized(18, "bold")
        self.status_font = sized(17, "bold")
        self.tool_font = sized(16, "bold")
        self.pill_font = sized(13, "bold")
        self.badge_font = sized(12, "bold")
        self.list_font = sized(18, "bold")
        self.list_item_font = sized(17)
        self.crumb_font = sized(17)
        self.small_font = sized(14)
        self.fine_font = sized(16)
        self.label_font = sized(14)
        self.url_font = sized(13)
        self.footer_font = sized(16)
        self.menu_caption_font = sized(13, "bold")
        self.nav_font = self.body_font
        self.nav_active_font = sized(15, "bold")
        self.mono_font = font.Font(
            self.root, family=next((name for name in ("Menlo", "Consolas", "Courier New") if name in families), "Courier"),
            size=10,
        )

        style.configure(".", font=self.body_font)
        style.configure("TFrame", background=BACKGROUND)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("Side.TFrame", background=SIDEBAR)
        style.configure("TLabel", background=BACKGROUND, foreground=INK)
        style.configure("PageTitle.TLabel", background=BACKGROUND, font=self.title_font)
        style.configure("Side.TLabel", background=SIDEBAR, foreground=INK)
        style.configure("SideCaption.TLabel", background=SIDEBAR, foreground=SIDEBAR_MUTED)
        style.configure("Panel.TLabel", background=PANEL)
        style.configure("Card.TLabel", background=PANEL)
        style.configure("Field.TLabel", background=FIELD_FILL, foreground=INK)
        style.configure("CardCaption.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Caption.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Section.TLabel", background=PANEL, font=self.section_font)
        style.configure("Failure.TLabel", foreground=ERROR)
        self.button_images = []
        # 紧凑控件用更矮的圆角底图，最小高度才不会撑大 40 像素左右的小按钮。
        compact = {"Ghost.TButton", "Tool.TButton", "Quiet.TButton", "Side.TButton", "Nav.TButton",
                   "NavIdle.TButton", "Add.TButton", "Branch.TButton", "Field.TButton",
                   "FieldLink.TButton", "Stop.TButton", "BranchRow.TButton"}
        for name, fill, edge, text_color, hover, backdrop, typeface, disabled, disabled_fg, focus in (
            ("TButton", PANEL, BUTTON_BORDER, INK, "#f6f7f9", BACKGROUND, self.body_font,
             ("#eeecf5", "#e9e5f0"), "#a6a1b4", ACCENT),
            ("Ghost.TButton", PANEL, BUTTON_BORDER, INK, "#f6f7f9", BACKGROUND, self.tool_font,
             ("#eeecf5", "#e9e5f0"), "#a6a1b4", ACCENT),
            ("Tool.TButton", PANEL, BUTTON_BORDER, INK, "#f6f7f9", BACKGROUND, self.tool_font,
             ("#eeecf5", "#e9e5f0"), "#a6a1b4", ACCENT),
            ("Primary.TButton", GRADIENT[0], GRADIENT[0], "#ffffff", GRADIENT_HOVER[0], BACKGROUND, self.action_font,
             ("#dcd9ea", "#dcd9ea"), "#9a95ab", ACCENT),
            ("Pull.TButton", PANEL, BUTTON_BORDER, INK, "#f6f7f9", BACKGROUND, self.action_font,
             ("#dcd9ea", "#dcd9ea"), "#9a95ab", ACCENT),
            ("Quiet.TButton", PANEL, BUTTON_BORDER, TEXT, "#f6f7f9", PANEL, self.fine_font,
             (PANEL, BUTTON_BORDER), "#b3aec2", ACCENT),
            ("Link.TButton", PANEL, PANEL, ACCENT, TINT, PANEL, self.label_font,
             (PANEL, PANEL), "#b3aec2", ACCENT),
            ("Side.TButton", SIDEBAR, SIDEBAR, TEXT, SIDEBAR_HOVER, SIDEBAR, self.footer_font,
             (SIDEBAR, SIDEBAR), SIDEBAR_MUTED, ACCENT),
            ("Nav.TButton", NAV_ACTIVE, NAV_ACTIVE, ACCENT, "#e2dff3", SIDEBAR, self.nav_active_font,
             (NAV_ACTIVE, NAV_ACTIVE), SIDEBAR_MUTED, ACCENT),
            ("NavIdle.TButton", SIDEBAR, SIDEBAR, TEXT, SIDEBAR_HOVER, SIDEBAR, self.nav_font,
             (SIDEBAR, SIDEBAR), SIDEBAR_MUTED, ACCENT),
            ("Add.TButton", PANEL, INPUT_BORDER, INK, "#f6f7f9", SIDEBAR, self.body_font,
             (PANEL, INPUT_BORDER), SIDEBAR_MUTED, ACCENT),
            ("Project.TButton", SIDEBAR, SIDEBAR, "#4b5563", SIDEBAR_HOVER, SIDEBAR, self.list_item_font,
             (SIDEBAR, SIDEBAR), SIDEBAR_MUTED, SIDEBAR),
            ("SelectedProject.TButton", PANEL, "#e9e9e9", "#2f303a", PANEL, SIDEBAR, self.list_item_font,
             (PANEL, "#e9e9e9"), SIDEBAR_MUTED, "#e9e9e9"),
            ("Branch.TButton", PANEL, BUTTON_BORDER, INK, "#f6f7f9", BACKGROUND, self.nav_font,
             ("#eeecf5", "#e9e5f0"), "#a6a1b4", ACCENT),
            ("Field.TButton", "#f3f1fb", "#e4e1f1", "#4a4460", "#ece9fa", PANEL, self.body_font,
             ("#f3f1fb", "#e4e1f1"), "#b3aec2", ACCENT),
            ("FieldLink.TButton", FIELD_FILL, FIELD_FILL, MUTED, TINT, FIELD_FILL, self.body_font,
             (FIELD_FILL, FIELD_FILL), "#c4bfd0", ACCENT),
            ("Stop.TButton", "#fdecec", "#f0c6c6", ERROR, "#f9dcdc", BACKGROUND, self.body_font,
             None, "#c9a2a2", "#e08e8e"),
            ("BranchRow.TButton", PANEL, PANEL, INK, TINT, PANEL, self.body_font,
             (PANEL, PANEL), "#b3aec2", ACCENT),
        ):
            round12 = {"Nav.TButton", "NavIdle.TButton", "Add.TButton", "SelectedProject.TButton",
                       "Project.TButton"}
            self.button_images.extend(button_style(
                style, self.root, name, fill=fill, border=edge, foreground=text_color,
                hover=hover, canvas_background=backdrop, font=typeface,
                disabled=disabled, disabled_foreground=disabled_fg, focus_border=focus,
                gradient=GRADIENT if name == "Primary.TButton" else None,
                hover_gradient=GRADIENT_HOVER if name == "Primary.TButton" else None,
                image_height=18 if name in compact else 26,
                radius=12 if name in round12 else 10,
            ))
        # 圆角底图自带 8 像素边框：按钮高度 = 行高 + 16 + 上下内边距，宽度 = 图标文字宽 + 16 + 左右内边距。
        # ttk 在图标和文字之间固定留 4 像素，图标宽度按「图标 + 间距 + 4」计入。
        frame = 16
        line = self.body_font.metrics("linespace")
        footer_line = self.footer_font.metrics("linespace")
        tool_width = self.tool_font.measure("刷新仓库") + 18 + 6 + 4
        clear_width = self.fine_font.measure("清空日志") + 19 + 5 + 4
        action_line = self.action_font.metrics("linespace")
        nav_line = self.nav_active_font.metrics("linespace")
        style.configure("Primary.TButton", padding=(14, (58 - frame - action_line) // 2))
        style.configure("Pull.TButton", padding=(14, (58 - frame - action_line) // 2))
        style.configure("Ghost.TButton", padding=((152 - frame - tool_width) // 2, (42 - frame - line) // 2))
        style.configure("Tool.TButton", padding=((180 - frame - tool_width) // 2, (42 - frame - line) // 2))
        style.configure("Quiet.TButton", padding=((116 - frame - clear_width) // 2, (40 - frame - line) // 2))
        style.configure("Link.TButton", anchor="w", padding=(0, 0))
        style.configure("Nav.TButton", anchor="w", padding=(3, (58 - frame - nav_line) // 2))
        style.configure("NavIdle.TButton", anchor="w", padding=(3, (43 - frame - line) // 2))
        style.configure("Side.TButton", anchor="w", padding=(4, (42 - frame - footer_line) // 2))
        style.configure("Add.TButton", padding=(3, (41 - frame - line) // 2))
        # 分支选择器右侧留出下拉箭头的位置：左、上、右、下。
        style.configure("Branch.TButton", anchor="w",
                        padding=(0, (43 - frame - line) // 2, 35, (43 - frame - line) // 2))
        style.configure("BranchRow.TButton", anchor="w", padding=(10, 0))
        list_line = self.list_item_font.metrics("linespace")
        for name in ("Project.TButton", "SelectedProject.TButton"):
            style.configure(name, anchor="w", padding=(0, (56 - frame - list_line) // 2))
        for name, backdrop, fill, edge, text_color, focus, pad, height in (
            ("Search.TEntry", SIDEBAR, PANEL, INPUT_BORDER, INK, ACCENT, (27, (39 - line - 11) // 2), 18),
            ("Field.TEntry", PANEL, FIELD_FILL, "#dedbe9", INK, ACCENT, (4, 4), 26),
            # 下拉浮层的搜索框自带放大镜，横向留出图标位；聚焦只加深一圈浅紫描边。
            ("Dropdown.TEntry", PANEL, MENU_FIELD, MENU_FIELD, INK, MENU_FIELD_FOCUS, (34, 0), 26),
        ):
            self.button_images.extend(entry_style(
                style, self.root, name, background=backdrop, fill=fill, border=edge,
                foreground=text_color, focus_border=focus, image_height=height,
                radius=11 if name == "Search.TEntry" else 10,
            ))
            style.configure(name, padding=pad)

    def build(self):
        self.root.columnconfigure(2, weight=1)
        self.root.rowconfigure(0, weight=1)
        self.build_sidebar()
        # 侧栏与内容区之间保留 1 像素分隔线，浅色侧栏也有明确边界。
        tk.Frame(self.root, background=SIDEBAR_DIVIDER, width=1).grid(row=0, column=1, sticky="ns")
        self.build_project_panel()

    def build_sidebar(self):
        sidebar = tk.Frame(self.root, background=SIDEBAR, width=303)
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.grid_propagate(False)
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(3, weight=1)

        top = ttk.Frame(sidebar, style="Side.TFrame", padding=(6, 21 + self.titlebar_offset, 18, 25))
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        brand = tk.Frame(top, background=SIDEBAR)
        brand.grid(row=0, column=0, sticky="ew", pady=(0, 25))
        brand_logo(brand, 40, background=SIDEBAR).pack(side="left")
        ttk.Label(brand, text="ZFile 代码同步", font=self.brand_font, style="Side.TLabel").pack(
            side="left", padx=(10, 0), pady=(0, 2),
        )
        self.nav_projects = ttk.Button(
            top, text="项目管理", style="Nav.TButton", command=self.focus_project,
        )
        self.nav_projects.grid(row=1, column=0, sticky="ew")
        ButtonIcon(
            self.nav_projects, "folder", size=22, color=ACCENT, font=self.nav_active_font,
            bg=NAV_ACTIVE, hover_bg="#e2dff3", gap=15, padx=14, anchor="w",
        )
        self.nav_settings = ttk.Button(top, text="设置", style="NavIdle.TButton", command=self.show_settings)
        self.nav_settings.grid(row=2, column=0, sticky="ew", pady=(11, 0))
        ButtonIcon(
            self.nav_settings, "gear", size=19, color=SIDEBAR_ICON, font=self.nav_font,
            bg=SIDEBAR, hover_bg=SIDEBAR_HOVER, gap=17, padx=15, anchor="w",
        )

        tk.Frame(sidebar, background=SIDEBAR_LINE, height=1).grid(row=1, column=0, sticky="ew")
        middle = ttk.Frame(sidebar, style="Side.TFrame", padding=(6, 16, 18, 0))
        middle.grid(row=2, column=0, sticky="ew")
        middle.columnconfigure(0, weight=1)
        project_heading = tk.Frame(middle, background=SIDEBAR)
        project_heading.grid(row=0, column=0, sticky="ew")
        ttk.Label(project_heading, text="项目列表", style="Side.TLabel", font=self.list_font).pack(side="left")
        count = RoundedPanel(project_heading, background=SIDEBAR, fill=NAV_ACTIVE, border=NAV_ACTIVE,
                             padding=(12, 1), radius=8)
        count.pack(side="left", padx=(5, 0))
        tk.Label(count.content, textvariable=self.project_count, background=NAV_ACTIVE, foreground="#65608a",
                 font=self.badge_font).pack()
        self.add_button = ttk.Button(
            project_heading, text="", width=0, style="Add.TButton", command=self.add_project,
        )
        self.add_button.pack(side="right")
        ButtonIcon(
            self.add_button, "plus", size=16, color=INK, font=self.body_font,
            bg=PANEL, hover_bg="#f6f7f9", gap=0, padx=8,
        )
        self.search_entry = ttk.Entry(middle, textvariable=self.project_query, width=1, style="Search.TEntry")
        self.search_entry.grid(row=1, column=0, sticky="ew", pady=(13, 0))
        self.search_entry.bind("<Escape>", lambda event: self.project_query.set(""))
        vector_icon(self.search_entry, 19, background=PANEL, kind="search", color=FAINT).place(
            x=8, rely=0.5, y=-1, anchor="w",
        )
        # 占位提示只覆盖显示，不写入搜索变量，避免把提示词当成筛选条件。
        self.search_hint = tk.Label(self.search_entry, text="搜索项目...", background=PANEL,
                                    foreground=SEARCH_HINT, font=self.body_font)
        self.search_hint.place(x=32, rely=0.5, y=-1, anchor="w")
        self.search_hint.bind("<Button-1>", lambda event: self.search_entry.focus_set())
        self.search_entry.bind("<FocusIn>", lambda event: self.update_search_hint())
        self.search_entry.bind("<FocusOut>", lambda event: self.update_search_hint())

        project_panel = ttk.Frame(sidebar, style="Side.TFrame", padding=(6, 18, 18, 0))
        project_panel.grid(row=3, column=0, sticky="nsew")
        project_panel.columnconfigure(0, weight=1)
        project_panel.rowconfigure(0, weight=1)
        self.project_list = ProjectList(
            project_panel, background=SIDEBAR, color=FAINT, selected_color=ACCENT,
            typeface=self.list_item_font, on_select=self.select_project, on_remove=self.remove_project,
            icon_kind="folder", selected_icon_kind="dot", selected_fill=PANEL, hover_fill=SIDEBAR_HOVER,
            selected_hover_fill=PANEL, selected_icon_padx=8, icon_size=18, icon_padx=8,
            icon_gap=13, text_reserve=56,
        )
        self.project_list.grid(row=0, column=0, sticky="nsew")
        self.list_empty = ttk.Label(project_panel, style="SideCaption.TLabel", wraplength=200)

        tk.Frame(sidebar, background=SIDEBAR_LINE, height=1).grid(row=4, column=0, sticky="ew")
        footer = ttk.Frame(sidebar, style="Side.TFrame", padding=(0, 16, 0, 15))
        footer.grid(row=5, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.default_button = ttk.Button(
            footer, text="默认 ZFile 设置", style="Side.TButton", command=self.show_settings,
        )
        self.default_button.grid(row=0, column=0, sticky="ew")
        ButtonIcon(
            self.default_button, "user-cog", size=21, color=FAINT, font=self.footer_font,
            bg=SIDEBAR, hover_bg=SIDEBAR_HOVER, gap=17, padx=15, anchor="w",
        )
        self.footer_chevron = vector_icon(self.default_button, 16, background=SIDEBAR,
                                          kind="chevron-right", color=FAINT)
        self.footer_chevron.place(relx=1, x=-21, rely=0.5, anchor="e")
        self.default_button.bind(
            "<Enter>", lambda event: self.footer_chevron.configure(background=SIDEBAR_HOVER), add="+",
        )
        self.default_button.bind(
            "<Leave>", lambda event: self.footer_chevron.configure(background=SIDEBAR), add="+",
        )

    def update_search_hint(self):
        if self.project_query.get() or self.root.focus_get() is self.search_entry:
            self.search_hint.place_forget()
        else:
            self.search_hint.place(x=32, rely=0.5, y=-1, anchor="w")

    def focus_project(self):
        self.project_list.focus_set()

    def build_project_panel(self):
        layout = ttk.Frame(self.root, padding=(33, 19 + self.titlebar_offset, 2, 3))
        layout.grid(row=0, column=2, sticky="nsew")
        layout.columnconfigure(0, weight=1)
        layout.rowconfigure(8, weight=1)

        toolbar = ttk.Frame(layout)
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.columnconfigure(0, weight=1)
        self.breadcrumb_label = ttk.Label(toolbar, textvariable=self.breadcrumb, foreground=MUTED,
                                          font=self.crumb_font)
        self.breadcrumb_label.grid(row=0, column=0, sticky="w", pady=(2, 0))
        self.refresh_button = ttk.Button(toolbar, text="刷新仓库", style="Ghost.TButton",
                                         command=self.refresh_project)
        self.refresh_button.grid(row=0, column=1, sticky="e", padx=(0, 15))
        ButtonIcon(
            self.refresh_button, "refresh", size=18, color=INK, font=self.tool_font,
            bg=PANEL, hover_bg="#f6f7f9", gap=6, padx=8,
        )
        self.project_button = ttk.Button(
            toolbar, text="项目设置", style="Tool.TButton",
            command=lambda: self.show_settings(self.active_project()),
        )
        self.project_button.grid(row=0, column=2, sticky="e")
        ButtonIcon(
            self.project_button, "sliders", size=18, color=INK, font=self.tool_font,
            bg=PANEL, hover_bg="#f6f7f9", gap=6, padx=8,
        )
        toolbar.bind("<Configure>", self.resize_heading)

        tk.Frame(layout, background=DIVIDER, height=1).grid(row=1, column=0, sticky="ew", pady=(13, 0))

        # 标题行高度按设计稿固定：标题文字和状态胶囊靠上摆放，与下方分支选择器的间距才和设计稿一致。
        # 子控件不能画到父容器之外，这里让标题行整体上移并容纳探出的部分。
        self.heading = heading = tk.Frame(layout, background=BACKGROUND, height=67)
        heading.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        heading.grid_propagate(False)
        self.title_label = ttk.Label(heading, textvariable=self.display_title, style="PageTitle.TLabel",
                                     anchor="w")
        self.title_label.place(x=0, y=1, anchor="nw")
        self.heading_tools = tk.Frame(heading, background=BACKGROUND)
        self.heading_tools.place(relx=1, x=0, y=3, anchor="ne")
        self.stop_button = ttk.Button(self.heading_tools, text="■  停止", style="Stop.TButton",
                                      command=self.stop)
        self.stop_button.pack(side="left", padx=(0, 10))
        self.stop_button.pack_forget()
        # 状态胶囊只放短状态，颜色区分就绪、进行中和失败；完整进度保留在同步日志中。
        self.status_pill = RoundedPanel(self.heading_tools, background=BACKGROUND, fill=READY_FILL,
                                        border=READY_BORDER, padding=(19, 8), radius=23)
        self.status_pill.pack(side="left")
        self.pill_row = tk.Frame(self.status_pill.content, background=READY_FILL)
        self.pill_row.pack(pady=(0, 4))
        self.status_dot = tk.Canvas(self.pill_row, width=10, height=10, background=READY_FILL,
                                    highlightthickness=0, takefocus=False)
        self.status_dot.pack(side="left", padx=(0, 10), pady=(2, 0))
        self.status_label = tk.Label(self.pill_row, textvariable=self.heading_status_text, background=READY_FILL,
                                     foreground=READY_TEXT, font=self.status_font)
        self.status_label.pack(side="left")
        self.draw_status_dot(READY_DOT)
        heading.bind("<Configure>", self.resize_heading)

        self.branch_row = ttk.Frame(layout)
        self.branch_row.grid(row=3, column=0, sticky="ew")
        self.branch_button = ttk.Button(self.branch_row, textvariable=self.branch_display, width=0,
                                        style="Branch.TButton", command=self.choose_branch)
        self.branch_button.grid(row=0, column=0, sticky="w")
        ButtonIcon(
            self.branch_button, "branch", size=18, color=FAINT, font=self.nav_font,
            bg=PANEL, hover_bg="#f6f7f9", gap=11, padx=14, anchor="w",
        )
        self.branch_chevron = vector_icon(self.branch_button, 16, background=PANEL,
                                          kind="chevron-down", color=FAINT)
        self.branch_chevron.place(relx=1, x=-17, rely=0.5, y=-1, anchor="e")
        self.branch_button.bind(
            "<Enter>", lambda event: self.branch_chevron.configure(background="#f6f7f9"), add="+",
        )
        self.branch_button.bind(
            "<Leave>", lambda event: self.branch_chevron.configure(background=PANEL), add="+",
        )
        attach_tooltip(self.branch_button, lambda: f"{self.branch_text.get()}\n点击切换本地分支",
                       typeface=self.label_font)

        self.detail = RoundedPanel(layout, background=BACKGROUND, fill=PANEL, border=BORDER, padding=0, radius=12)
        self.detail.grid(row=4, column=0, sticky="ew", pady=(15, 0))
        detail = self.detail.content
        detail.columnconfigure(0, weight=1)

        top = tk.Frame(detail, background=PANEL)
        top.grid(row=0, column=0, sticky="ew", padx=(18, 22), pady=(20, 18))
        top.columnconfigure(0, minsize=337)
        top.columnconfigure(1, minsize=109)
        top.columnconfigure(2, weight=1)
        repo = tk.Frame(top, background=PANEL)
        repo.grid(row=0, column=0, sticky="new")
        repo_tile = RoundedPanel(repo, background=PANEL, fill=ICON_TILE, border=ICON_TILE, padding=9, radius=12)
        repo_tile.pack(side="left", anchor="n")
        vector_icon(repo_tile.content, 28, background=ICON_TILE, kind="folder-filled", color=ACCENT).pack()
        repo_text = tk.Frame(repo, background=PANEL)
        repo_text.pack(side="left", padx=(16, 0), anchor="n")
        ttk.Label(repo_text, textvariable=self.repo_title, style="Section.TLabel").pack(anchor="w")
        self.repo_label = tk.Label(repo_text, textvariable=self.repo_display, background=PANEL, foreground=MUTED,
                                   font=self.label_font, justify="left", anchor="w")
        self.repo_label.pack(anchor="w", pady=(4, 0))
        attach_tooltip(self.repo_label, self.repo_path.get, typeface=self.label_font)
        repo_badge = RoundedPanel(repo_text, background=PANEL, fill=PILL_FILL, border=PILL_FILL,
                                  padding=(5, 0), radius=10)
        repo_badge.pack(anchor="w", padx=(1, 0), pady=(10, 0))
        tk.Label(repo_badge.content, textvariable=self.repo_badge, background=PILL_FILL, foreground=TEXT,
                 font=self.label_font).pack()

        link = tk.Canvas(top, width=109, height=90, background=PANEL, highlightthickness=0, takefocus=False)
        link.grid(row=0, column=1, sticky="new")
        self.draw_link(link)

        target = tk.Frame(top, background=PANEL)
        target.grid(row=0, column=2, sticky="nsew")
        target_tile = RoundedPanel(target, background=PANEL, fill=ICON_TILE, border=ICON_TILE, padding=9, radius=12)
        target_tile.pack(side="left", anchor="n")
        vector_icon(target_tile.content, 28, background=ICON_TILE, kind="cloud", color=ACCENT).pack()
        target_text = tk.Frame(target, background=PANEL)
        target_text.pack(side="left", padx=(16, 0), anchor="n", fill="x", expand=True)
        ttk.Label(target_text, text="ZFile 目录", style="Section.TLabel").pack(anchor="w", pady=(7, 0))
        self.url_row = tk.Frame(target_text, background=PANEL)
        self.url_row.pack(anchor="w", fill="x", pady=(10, 0))
        self.target_label = tk.Label(self.url_row, textvariable=self.target_display, background=PANEL,
                                     foreground=MUTED, font=self.url_font, anchor="w")
        self.target_label.pack(side="left")
        attach_tooltip(self.target_label, lambda: self.target_path.get(), typeface=self.label_font)
        self.url_arrow = vector_icon(self.url_row, 18, background=PANEL, kind="arrow-up-right", color=FAINT)
        self.url_arrow.place(x=273, rely=0.5, anchor="w")
        self.target_label.bind("<Configure>", lambda event: self.url_arrow.place(
            x=self.target_label.winfo_width(), rely=0.5, anchor="w",
        ), add="+")
        self.url_row.bind("<Configure>", self.fit_target, add="+")

        tk.Frame(detail, background=DIVIDER, height=1).grid(row=1, column=0, sticky="ew", padx=(18, 24))
        name_row = tk.Frame(detail, background=PANEL)
        name_row.grid(row=2, column=0, sticky="ew", padx=16, pady=(12, 16))
        tk.Label(name_row, text="同步名称", background=PANEL, foreground=MUTED, font=self.label_font).pack(
            side="left",
        )
        name_group = tk.Frame(name_row, background=PANEL)
        name_group.pack(side="left", padx=(12, 0))
        name_pill = RoundedPanel(name_group, background=PANEL, fill=PILL_FILL, border=PILL_BORDER,
                                 padding=(6, 1), radius=13)
        name_pill.pack(side="left")
        tk.Label(name_pill.content, textvariable=self.sync_display, background=PILL_FILL, foreground=INK,
                 font=self.pill_font).pack()
        # 铅笔入口放在名称行内跟随胶囊右侧，避免超出父容器被裁剪。
        self.name_edit = ttk.Button(name_row, text="", width=0, style="Link.TButton",
                                    command=lambda: self.show_settings(self.active_project()))
        ButtonIcon(
            self.name_edit, "pencil", size=19, color=FAINT, font=self.label_font,
            bg=PANEL, hover_bg=TINT, gap=0, padx=8,
        )
        name_group.bind("<Configure>", lambda event: self.name_edit.place(
            x=name_group.winfo_x() + name_group.winfo_width(), rely=0.5, anchor="w",
        ), add="+")
        attach_tooltip(self.name_edit, lambda: "修改同步名称", typeface=self.label_font)

        tk.Frame(detail, background=DIVIDER, height=1).grid(row=3, column=0, sticky="ew", padx=(18, 24))
        settings_row = tk.Frame(detail, background=PANEL)
        settings_row.grid(row=4, column=0, sticky="ew", padx=16, pady=(7, 14))
        self.connection_label = ttk.Label(settings_row, textvariable=self.connection_summary,
                                          background=PANEL, foreground=MUTED, font=self.small_font)
        self.connection_label.pack(side="left")
        link_group = tk.Frame(settings_row, background=PANEL)
        link_group.pack(side="left", padx=(30, 0))
        self.settings_link = ttk.Button(link_group, text="去设置", style="Link.TButton",
                                        command=self.open_connection_settings)
        self.settings_link.pack(side="left")
        self.settings_arrow = vector_icon(settings_row, 20, background=PANEL, kind="arrow-right", color=ACCENT)
        self.settings_arrow.place(x=622, rely=0.5, anchor="w")
        link_group.bind("<Configure>", lambda event: self.settings_arrow.place(
            x=link_group.winfo_x() + 55, rely=0.5, anchor="w",
        ), add="+")
        for widget in (link_group, self.settings_arrow):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda event: self.open_connection_settings())

        self.actions = ttk.Frame(layout)
        self.actions.grid(row=5, column=0, sticky="ew", pady=(20, 0))
        self.actions.columnconfigure((0, 1), weight=1, uniform="actions")
        # 上传按钮下方带一层紫色柔光：画在按钮后面的画布上，按钮自身仍用可键盘操作的 ttk.Button。
        upload_holder = tk.Frame(self.actions, background=BACKGROUND)
        upload_holder.grid(row=0, column=0, sticky="ew", padx=(0, 11))
        upload_holder.columnconfigure(0, weight=1)
        upload_holder.rowconfigure(1, minsize=8)
        self.upload_glow = tk.Canvas(upload_holder, background=BACKGROUND, highlightthickness=0, takefocus=False)
        self.upload_glow.place(x=0, y=0, relwidth=1, relheight=1)
        self.upload_glow.bind("<Configure>", lambda event: draw_glow(
            self.upload_glow, event.width, event.height, 12, GLOW, BACKGROUND,
        ))
        self.upload_button = ttk.Button(
            upload_holder, text="上传本地提交", style="Primary.TButton", command=lambda: self.start("upload"),
        )
        self.upload_button.grid(row=0, column=0, sticky="ew")
        self.pull_button = ttk.Button(
            self.actions, text="拉取远端提交", style="Pull.TButton", command=lambda: self.start("pull"),
        )
        self.pull_button.grid(row=0, column=1, sticky="new", padx=(11, 0))
        # 按钮图标用矢量叠加，避免位图在 Retina 下被平滑放大而发糊。
        self.upload_icon = ButtonIcon(
            self.upload_button, "cloud-up", size=25, color="#ffffff", font=self.action_font,
            bg=GRADIENT[0], hover_bg=GRADIENT_HOVER[0], gap=6, offset_y=2,
        )
        self.pull_icon = ButtonIcon(
            self.pull_button, "cloud-down", size=25, color=INK, font=self.action_font,
            bg=PANEL, hover_bg="#f6f7f9", gap=6, offset_y=2,
        )

        self.hint_row = ttk.Frame(layout)
        self.hint_row.grid(row=6, column=0, sticky="ew", pady=(5, 0))
        vector_icon(self.hint_row, 17, background=BACKGROUND, kind="info", color=FAINT).pack(side="left")
        ttk.Label(self.hint_row, textvariable=self.hint_text, foreground=MUTED,
                  font=self.label_font).pack(side="left", padx=(6, 0))

        self.banner = RoundedPanel(layout, background=BACKGROUND, fill=SUCCESS_FILL,
                                   border=SUCCESS_BORDER, padding=(14, 10), radius=12)
        self.banner.grid(row=7, column=0, sticky="ew", pady=(14, 0))
        self.banner.grid_remove()
        banner_body = self.banner.content
        banner_body.columnconfigure(0, weight=1)
        self.banner_title = tk.Label(banner_body, anchor="w", font=self.log_font,
                                     background=SUCCESS_FILL, foreground="#137a3d")
        self.banner_title.grid(row=0, column=0, sticky="ew")
        self.banner_caption = tk.Label(banner_body, anchor="w", font=self.small_font,
                                       background=SUCCESS_FILL, foreground="#4f7f62")
        self.banner_caption.grid(row=1, column=0, sticky="ew", pady=(4, 0))

        log_card = RoundedPanel(layout, background=BACKGROUND, fill=PANEL, border=BORDER, padding=0, radius=12)
        log_card.grid(row=8, column=0, sticky="nsew", pady=(22, 0))
        log_panel = log_card.content
        log_panel.columnconfigure(0, weight=1)
        log_panel.rowconfigure(2, weight=1)
        log_head = tk.Frame(log_panel, background=PANEL, height=66)
        log_head.grid(row=0, column=0, sticky="ew", padx=(17, 21))
        log_head.grid_propagate(False)
        log_head.rowconfigure(0, weight=1)
        log_head.columnconfigure(1, weight=1)
        vector_icon(log_head, 21, background=PANEL, kind="terminal", color=INK).grid(row=0, column=0, sticky="w")
        ttk.Label(log_head, text="同步日志", style="Section.TLabel", font=self.log_font).grid(
            row=0, column=1, sticky="w", padx=(5, 0),
        )
        self.clear_log_button = ttk.Button(log_head, text="清空日志", style="Quiet.TButton",
                                           command=self.clear_log)
        self.clear_log_button.grid(row=0, column=2, sticky="e")
        ButtonIcon(
            self.clear_log_button, "trash", size=19, color=FAINT, font=self.fine_font,
            bg=PANEL, hover_bg="#f6f7f9", gap=5,
        )
        tk.Frame(log_panel, background=DIVIDER, height=1).grid(row=1, column=0, sticky="ew")

        log_body = tk.Frame(log_panel, background=PANEL)
        log_body.grid(row=2, column=0, sticky="nsew", padx=18, pady=(14, 16))
        log_body.columnconfigure(0, weight=1)
        log_body.rowconfigure(0, weight=1)
        self.log = tk.Text(
            log_body, state="disabled", wrap="char", width=1, height=3, padx=2, pady=3,
            borderwidth=0, highlightthickness=1, highlightbackground=PANEL, highlightcolor=ACCENT,
            font=self.body_font, background=PANEL, foreground=INK, takefocus=True, spacing1=5, spacing3=7,
        )
        self.log.grid(row=0, column=0, sticky="nsew")
        self.log.tag_configure("time", foreground=MUTED, font=self.mono_font)
        self.log.tag_configure("ok", foreground=SUCCESS)
        self.log.tag_configure("error", foreground=ERROR)
        self.log.tag_configure("hint", foreground=MUTED)
        self.log.tag_configure("chip", background=TINT, foreground=ACCENT)
        scroll = ScrollThumb(log_body, background=PANEL, thumb="#cbc7d4", active="#a9a4b6",
                             command=self.log.yview, width=7)
        scroll.grid(row=0, column=1, sticky="ns", padx=(5, 0))
        self.log.configure(yscrollcommand=scroll.set)
        # 空日志时显示居中的插画和提示，写入第一条记录后自动收起。
        self.log_empty = tk.Frame(log_body, background=PANEL)
        empty_state_icon(self.log_empty, 90, 48, background=PANEL).pack()
        tk.Label(self.log_empty, text="同步操作开始后，进度会显示在这里。", background=PANEL,
                 foreground=MUTED, font=self.fine_font).pack(pady=(14, 0))
        self.write_log(reset=True)

    def draw_status_dot(self, color):
        self.status_dot.delete("all")
        self.status_dot.create_oval(1, 1, 9, 9, fill=color, outline="")

    def draw_link(self, canvas):
        """配置卡中间的连接示意：两侧虚线夹一个带双向箭头的圆形按钮。"""
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width <= 1:
            canvas.after_idle(lambda: self.draw_link(canvas))
            return
        center_x, center_y, radius = 63.5, 51, 22
        for start, end in ((14, center_x - radius - 3), (center_x + radius + 3, width - 2)):
            canvas.create_line(start, center_y, end, center_y, fill="#d9d7e5", width=1.2, dash=(3, 4))
        # 圆外的浅色圈模拟柔和投影。
        for step, color in enumerate(("#f6f5fc", "#efedfa", "#e9e6f8")):
            grow = 3 - step
            canvas.create_oval(center_x - radius - grow, center_y - radius - grow + 1,
                               center_x + radius + grow, center_y + radius + grow + 1,
                               fill=color, outline=color)
        canvas.create_oval(center_x - radius, center_y - radius, center_x + radius, center_y + radius,
                           fill=PANEL, outline="#ddd9f5", width=1.5)
        vector_icon(canvas, 18, background=PANEL, kind="swap", color=ACCENT).place(
            x=center_x - 9, y=center_y - 9,
        )

    def open_connection_settings(self):
        """连接行只展示当前生效的设置来源；项目自定义时打开项目设置，否则打开默认设置。"""
        project = self.active_project()
        if project is not None and project.connection is not None:
            self.show_settings(project)
        else:
            self.show_settings()

    def fit_target(self, event=None):
        width = self.url_row.winfo_width() - 17
        if width > 8:
            self.target_display.set(ellipsize(self.target_path.get(), self.url_font, width))

    def fit_repo(self, event=None):
        """路径最多两行，按左列宽度折行，超出部分省略；完整值保留给提示和同步。"""
        self.repo_display.set(wrap_two_lines(self.repo_path.get(), self.label_font, 272))

    def resize_heading(self, event=None):
        tools_width = self.heading_tools.winfo_reqwidth()
        available = max(120, self.heading.winfo_width() - tools_width - 24)
        self.display_title.set(ellipsize(self.title.get(), self.title_font, available))
        toolbar_width = self.breadcrumb_label.master.winfo_width()
        breadcrumb_width = max(100, toolbar_width - self.refresh_button.winfo_reqwidth()
                               - self.project_button.winfo_reqwidth() - 40)
        crumb = f"项目管理  /  {self.title.get()}" if self.active_project() else "项目管理"
        self.breadcrumb.set(ellipsize(crumb, self.crumb_font, breadcrumb_width))
        self.branch_display.set(ellipsize(self.branch, self.nav_font, 220))

    def restore_settings(self):
        try:
            self.settings = self.settings_store.load()
        except (SyncError, OSError, ValueError) as error:
            self.set_status("读取本机设置失败", failed=True)
            self.write_log(str(error))
            return
        self.ready = True
        if not self.active_project() and self.settings.projects:
            self.settings = replace(self.settings, selected=self.settings.projects[0].path)
        self.render_project_list()
        self.refresh_project()
        (self.project_list if self.settings.projects else self.add_button).focus_set()

    def active_project(self):
        return next((project for project in self.settings.projects if project.path == self.settings.selected), None)

    def render_project_list(self):
        """只筛选可见项目，不改动已保存的项目列表与当前选择。"""
        folders = [Path(project.path).name or project.name for project in self.settings.projects]
        counts = Counter(folder.casefold() for folder in folders)
        query = self.project_query.get().strip().casefold()
        self.project_count.set(str(len(self.settings.projects)))
        rows = []
        for project, folder in zip(self.settings.projects, folders):
            if query and query not in f"{folder} {project.name} {project.path}".casefold():
                continue
            name = folder
            if counts[folder.casefold()] > 1 and folder != project.name:
                name = f"{folder}  ·  {project.name}"
            rows.append((name, project.path))
        self.project_list.set_rows(rows, self.settings.selected)
        if rows:
            self.list_empty.place_forget()
        else:
            self.list_empty.configure(
                text="没有匹配的项目。" if self.settings.projects else "点击「添加」选择 Git 仓库或普通文件夹。",
            )
            self.list_empty.place(x=10, y=12)

    def refresh_project(self, *, update_status=True):
        project = self.active_project()
        self.close_branch_menu()
        self.branch = ""
        self.kind = KIND_GIT
        self.target_ready = False
        self.title.set((Path(project.path).name or project.name) if project else "选择项目")
        self.repo_path.set(project.path if project else "")
        self.repo_title.set("本地仓库")
        self.repo_badge.set("Git 已就绪")
        self.branch_text.set("")
        self.sync_name.set(project.name if project else "")
        self.sync_display.set(project.name if project else "")
        self.target_path.set("")
        self.target_display.set("")
        self.connection_summary.set("")
        self.hint_text.set("仅上传已提交到 Git 的代码")
        self.hide_banner()
        self.fit_repo()
        self.fit_target()
        self.resize_heading()
        self.set_busy(self.busy)
        if project is None:
            self.detail.grid_remove()
            self.actions.grid_remove()
            self.branch_row.grid_remove()
            self.hint_row.grid_remove()
            if update_status:
                self.set_status("添加本地文件夹后即可同步。")
            # 没有项目时不显示状态胶囊。
            self.status_pill.pack_forget()
            return
        self.detail.grid()
        self.actions.grid()
        self.hint_row.grid()

        connection = project.connection or self.settings.default
        source = "项目自定义设置" if project.connection else "默认 ZFile 设置"
        storage = connection.storage.strip("/")
        folder = connection.folder if connection.folder.startswith("/") else "/" + connection.folder
        self.target_path.set(f"{connection.site.rstrip('/')}/{storage}{folder}")
        # 只展示真实保存的账号；公共目录没有账号时不补任何内容。
        account = f" · 账号 {connection.username}" if connection.username else ""
        self.connection_summary.set(f"{source}{account}")
        self.kind = project.kind
        if self.kind == KIND_GIT:
            self.branch_row.grid()
        else:
            self.branch_row.grid_remove()
        self.refresh_button.configure(
            text="刷新仓库" if self.kind == KIND_GIT else "刷新文件夹",
        )
        if not self.busy:
            self.upload_button.configure(text=self.upload_label())
            self.pull_button.configure(text=self.pull_label())
            self.upload_icon.layout()
            self.pull_icon.layout()
        if self.kind == KIND_FOLDER:
            # 文件夹项目没有分支，配置卡改为显示文件夹标题和就绪标记。
            self.repo_title.set("本地文件夹")
            self.repo_badge.set("文件夹已就绪")
            self.hint_text.set("直接打包文件夹中的现有文件")
            try:
                inspect_folder(project.path)
            except (SyncError, OSError, ValueError) as error:
                if update_status:
                    self.set_status("当前文件夹不可同步", failed=True)
                    self.write_log(str(error))
                return
            self.target_ready = True
            if update_status:
                self.set_status("文件夹已就绪", completed=True)
            self.set_busy(self.busy)
            return
        try:
            repo, branch = inspect_repository(project.path)
            if repo != Path(project.path):
                raise SyncError("原 Git 仓库已不存在。请核对项目目录，再添加正确的仓库。")
        except (SyncError, OSError, ValueError) as error:
            if update_status:
                self.set_status("当前仓库不可同步", failed=True)
                self.write_log(str(error))
            return
        self.target_ready = True
        self.branch = branch
        self.branch_text.set(branch)
        self.resize_heading()
        if update_status:
            self.set_status("仓库已就绪", completed=True)
        self.set_busy(self.busy)

    def set_busy(self, busy):
        self.busy = busy
        if busy:
            self.close_branch_menu()
            if self.status_pill.winfo_manager():
                self.stop_button.pack(side="left", before=self.status_pill, padx=(0, 10))
            else:
                self.stop_button.pack(side="left", padx=(0, 10))
            self.stop_button.state(("disabled",) if self.stopping else ("!disabled",))
        else:
            self.stop_button.pack_forget()
        can_edit = self.ready and not busy
        for widget in (self.add_button, self.default_button, self.nav_settings, self.project_list,
                       self.search_entry):
            widget.state(("!disabled",) if can_edit else ("disabled",))
        has_project = self.active_project() is not None
        self.project_button.state(("!disabled",) if can_edit and has_project else ("disabled",))
        self.refresh_button.state(("!disabled",) if can_edit and has_project else ("disabled",))
        self.branch_button.state(("!disabled",) if can_edit and self.kind == KIND_GIT else ("disabled",))
        self.name_edit.state(("!disabled",) if can_edit and has_project else ("disabled",))
        self.settings_link.state(("!disabled",) if can_edit else ("disabled",))
        self.clear_log_button.state(("!disabled",) if not busy else ("disabled",))
        target_ready = can_edit and self.target_ready
        for button in (self.upload_button, self.pull_button):
            button.state(("!disabled",) if target_ready else ("disabled",))
        # 禁用时按钮背景变浅灰，图标底色与文字颜色一起切换，避免残留彩色方块。
        if target_ready:
            self.upload_icon.set_background(
                GRADIENT[0], GRADIENT_HOVER[0],
                lambda x, width, hover: gradient_color(x, width, *(GRADIENT_HOVER if hover else GRADIENT)),
            )
            self.pull_icon.set_background(PANEL, "#f6f7f9")
        else:
            self.upload_icon.set_background("#dcd9ea")
            self.pull_icon.set_background("#dcd9ea")
        self.upload_icon.set_color("#ffffff" if target_ready else "#9a95ab")
        self.pull_icon.set_color(INK if target_ready else "#9a95ab")

    def write_log(self, text="", *, reset=False, failed=False):
        """按所选项目保存本次打开期间的真实日志，切换项目时不混入别的仓库。"""
        key = self.settings.selected
        if reset:
            self.project_logs[key] = []
        entries = self.project_logs.setdefault(key, [])
        if text:
            entries.append((datetime.now().astimezone().strftime("%H:%M:%S"), text, failed, self.branch))
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        if entries:
            self.log_empty.place_forget()
        else:
            self.log_empty.place(relx=0.5, rely=0.5, x=-1, y=-1, anchor="center")
        for timestamp, message, is_error, branch in entries:
            self.log.insert("end", f"{timestamp}   ", "time")
            if branch and branch in message:
                before, _, after = message.partition(branch)
                self.log.insert("end", before, "error" if is_error else ())
                self.log.insert("end", branch, "chip")
                self.log.insert("end", after + "\n", "error" if is_error else ())
            else:
                self.log.insert("end", message + "\n", "error" if is_error else ())
        self.log.see("end")
        self.log.configure(state="disabled")
        # 写入时布局可能尚未完成，布局稳定后再定位，避免留下裁剪掉首行的旧滚动位置。
        self.root.after_idle(self.reveal_log_end)

    def reveal_log_end(self):
        if self.log.winfo_exists():
            self.log.see("end")

    def clear_log(self):
        if not self.busy:
            self.write_log(reset=True)

    def set_status(self, text, failed=False, completed=False):
        """标题右侧的状态胶囊只放短状态，完整进度和错误详情保留在同步日志中。"""
        if failed:
            fill, border, foreground, dot = ERROR_FILL, ERROR_BORDER, ERROR, ERROR
        elif completed:
            fill, border, foreground, dot = READY_FILL, READY_BORDER, READY_TEXT, READY_DOT
        else:
            fill, border, foreground, dot = BUSY_FILL, BUSY_BORDER, ACCENT, ACCENT
        self.heading_status_text.set(ellipsize(text, self.status_font, 300))
        self.status_pill.set_colors(fill, border)
        self.pill_row.configure(background=fill)
        self.status_label.configure(background=fill, foreground=foreground)
        self.status_dot.configure(background=fill)
        self.draw_status_dot(dot)
        self.status_pill.pack(side="left")

    def show_result_banner(self, kind, title, caption):
        """结果横幅保留到下一次操作，颜色与标题图标区分成功、失败和停止。"""
        if kind == "success":
            fill, border, foreground, caption_color, icon = (
                SUCCESS_FILL, SUCCESS_BORDER, "#137a3d", "#4f7f62", "✓  ")
        elif kind == "error":
            fill, border, foreground, caption_color, icon = (
                ERROR_FILL, ERROR_BORDER, ERROR, "#8a5a55", "✕  ")
        else:
            fill, border, foreground, caption_color, icon = ("#f4f3fa", "#e5e2f0", INK, MUTED, "■  ")
        self.banner.set_colors(fill, border)
        self.banner_title.configure(text=icon + title, background=fill, foreground=foreground)
        self.banner_caption.configure(text=caption, background=fill, foreground=caption_color)
        self.banner.grid()

    def hide_banner(self):
        if hasattr(self, "banner"):
            self.banner.grid_remove()

    def show_success_notice(self, label, project, branch, elapsed):
        """成功提醒停留三秒，不创建模态窗口、不抢焦点，后续操作可立即继续。"""
        self.dismiss_success_notice()
        notice = RoundedPanel(
            self.root, background=BACKGROUND, fill=SUCCESS_FILL, border=SUCCESS_BORDER, padding=14,
        )
        tk.Label(
            notice.content, text=f"✓  {label}成功", background=SUCCESS_FILL,
            foreground="#137a3d", font=self.section_font, anchor="w",
        ).pack(anchor="w")
        # 浮层只省略展示文本，完整项目和分支继续保留在同步日志中。
        details = [ellipsize(f"项目：{project}", self.body_font, 360)]
        if branch:
            details.append(ellipsize(f"分支：{branch}", self.body_font, 360))
        if elapsed is not None:
            details.append(f"用时：{elapsed:.1f} 秒")
        tk.Label(
            notice.content, text="\n".join(details), background=SUCCESS_FILL,
            foreground="#137a3d", font=self.body_font, justify="left", anchor="w",
        ).pack(anchor="w", pady=(5, 0))
        notice.place(relx=1, rely=1, x=-22, y=-22, anchor="se")
        notice.lift()
        self.success_notice = notice
        self.success_notice_after = self.root.after(3000, self.dismiss_success_notice)

    def dismiss_success_notice(self):
        """替换提醒、开始新任务或关闭窗口时，一并回收浮层和旧计时器。"""
        if self.success_notice_after is not None:
            self.root.after_cancel(self.success_notice_after)
            self.success_notice_after = None
        if self.success_notice is not None:
            self.success_notice.destroy()
            self.success_notice = None

    def add_project(self):
        if not self.ready or self.busy:
            return
        kind = self.choose_project_kind()
        if kind is None:
            return
        selected = filedialog.askdirectory(
            parent=self.root,
            title="添加本地 Git 仓库" if kind == KIND_GIT else "添加普通文件夹",
            initialdir=str(Path.home()), mustexist=True,
        )
        if not selected:
            return
        try:
            target = find_repository(selected) if kind == KIND_GIT else inspect_folder(selected)
        except (SyncError, OSError, ValueError) as error:
            self.set_status("添加项目失败", failed=True)
            self.write_log(str(error))
            return

        projects = self.settings.projects
        stored = next((project for project in projects if Path(project.path) == target), None)
        if stored is None:
            # 同名目录仍可添加，并用独立同步名称区分它们上传的同步包。
            base_name = default_project_name(target)
            names = {project.name.casefold() for project in projects}
            name = base_name
            index = 2
            while name.casefold() in names:
                suffix = f"-{index}"
                name = base_name[:64 - len(suffix)] + suffix
                index += 1
            stored = Project(path=str(target), name=name, kind=kind)
            projects = [*projects, stored]
        if self.save_project_choice(replace(self.settings, projects=projects, selected=stored.path)):
            self.project_list.focus_set()

    def choose_project_kind(self):
        """添加前先确定项目类型；取消或按 Esc 返回 None。"""
        dialog = tk.Toplevel(self.root, background=BACKGROUND)
        dialog.title("添加项目")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        offset = adopt_macos_window_chrome(dialog)
        panel = ttk.Frame(dialog, padding=(22, 18 + offset, 22, 16))
        panel.grid()
        panel.columnconfigure((0, 1), weight=1, uniform="kinds")
        ttk.Label(panel, text="添加哪种项目？", font=self.section_font).grid(
            row=0, column=0, columnspan=2, sticky="w",
        )
        ttk.Label(
            panel, foreground=MUTED, justify="left", wraplength=460,
            text="Git 仓库只同步已提交的代码；普通文件夹直接打包现有文件，两端各准备一个同名文件夹。",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 16))
        chosen = []

        def choose(kind):
            chosen.append(kind)
            dialog.destroy()

        ttk.Button(panel, text="Git 仓库", style="Primary.TButton",
                   command=lambda: choose(KIND_GIT)).grid(row=2, column=0, sticky="ew", padx=(0, 8))
        ttk.Button(panel, text="普通文件夹", style="Pull.TButton",
                   command=lambda: choose(KIND_FOLDER)).grid(row=2, column=1, sticky="ew", padx=(8, 0))
        ttk.Button(panel, text="取消", style="Quiet.TButton", command=dialog.destroy).grid(
            row=3, column=0, columnspan=2, sticky="e", pady=(12, 0),
        )
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.grab_set()
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - dialog.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - dialog.winfo_reqheight()) // 3)
        dialog.geometry(f"+{x}+{y}")
        dialog.wait_window()
        return chosen[0] if chosen else None

    def remove_project(self, path=None):
        """从项目列表移除项目：只清理本机记录，不删除本地文件夹、凭据或远端同步包。"""
        if not self.ready or self.busy:
            return
        path = self.settings.selected if path is None else path
        project = next((item for item in self.settings.projects if item.path == path), None)
        if project is None:
            return
        folder = Path(project.path).name or project.name
        if not self.confirm_remove_project(project, folder):
            return
        remaining = [item for item in self.settings.projects if item.path != project.path]
        selected = self.settings.selected
        if selected == project.path:
            selected = remaining[0].path if remaining else ""
        if not self.save_project_choice(replace(self.settings, projects=remaining, selected=selected)):
            return
        # 已移除项目的会话日志不再保留，避免残留在内存中。
        self.project_logs.pop(project.path, None)
        self.set_status(f"已从列表移除「{folder}」，本地文件夹未改动。", completed=True)
        if remaining:
            self.project_list.focus_set()
        else:
            self.add_button.focus_set()

    def confirm_remove_project(self, project, folder):
        """移除确认框：明确只清列表，本地文件夹、共享目录和已上传的同步包都不受影响。"""
        dialog = tk.Toplevel(self.root, background=BACKGROUND)
        dialog.title("移除项目")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        offset = adopt_macos_window_chrome(dialog)
        panel = ttk.Frame(dialog, padding=(22, 18 + offset, 22, 16))
        panel.grid()
        panel.columnconfigure(0, weight=1)
        ttk.Label(panel, text=f"从项目列表移除「{folder}」？", font=self.section_font).grid(sticky="w")
        ttk.Label(panel, text=project.path, foreground=MUTED, wraplength=460, justify="left").grid(
            sticky="w", pady=(6, 10),
        )
        ttk.Label(
            panel, foreground=MUTED, wraplength=460, justify="left",
            text="只移除本机项目列表中的记录，不会删除本地文件夹、共享目录或已上传的同步包；"
                 "路径失效的项目也可以这样清理，之后重新添加同一路径即可恢复。",
        ).grid(sticky="w", pady=(0, 16))
        chosen = []

        def choose(remove):
            chosen.append(remove)
            dialog.destroy()

        footer = ttk.Frame(panel)
        footer.grid(sticky="ew")
        footer.columnconfigure(0, weight=1)
        cancel_button = ttk.Button(footer, text="取消", style="TButton", command=lambda: choose(False))
        cancel_button.grid(row=0, column=1, padx=(0, 8))
        ttk.Button(footer, text="从列表移除", style="Stop.TButton",
                   command=lambda: choose(True)).grid(row=0, column=2)
        dialog.bind("<Escape>", lambda event: choose(False))
        dialog.grab_set()
        dialog.update_idletasks()
        height = dialog.winfo_reqheight()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - dialog.winfo_reqwidth()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - height) // 3)
        dialog.geometry(f"+{x}+{y}")
        # 默认焦点留在取消上，回车不会直接移除项目。
        cancel_button.focus_set()
        dialog.wait_window()
        return bool(chosen and chosen[0])

    def choose_branch(self, anchor=None):
        """在分支选择器下方展开本地分支下拉列表，点选即由后台进程执行 git checkout。"""
        project = self.active_project()
        if not self.ready or self.busy or not project or project.kind != KIND_GIT:
            return
        anchor = self.branch_button if anchor is None else anchor
        if self.branch_menu is not None:
            same_anchor = self.branch_menu_anchor is anchor
            self.close_branch_menu()
            if same_anchor:
                return
        try:
            branches = list_local_branches(project.path)
        except (SyncError, OSError, ValueError) as error:
            self.set_status("读取本地分支失败", failed=True)
            self.write_log(str(error))
            return
        if not branches:
            self.set_status("没有可切换的本地分支", failed=True)
            self.write_log("仓库中还没有本地分支，请先在 Git 中创建分支。")
            return
        self.open_branch_menu(anchor, branches)

    def open_branch_menu(self, anchor, branches):
        """贴着触发控件展开：顶部搜索框实时筛选，当前分支打勾，点选或回车切换。"""
        menu_padding, row_gap, max_visible = 8, 2, 8
        # 柔和投影画在面板内侧，宽度与位置按投影厚度回补，白色面板才能和触发字段对齐。
        menu_shadow = 5
        overflowing = len(branches) > max_visible
        scroll_width = 11 if overflowing else 0
        # 每行固定占用：左内边距 10 + 分支图标 15 + 间距 7 + 右侧勾选与留白 32。
        fixed_width = 64
        width_cap = 440
        cap_text = width_cap - 2 * menu_padding - scroll_width - fixed_width
        widest = max(self.body_font.measure(ellipsize(branch, self.body_font, cap_text)) for branch in branches)
        needed = 2 * menu_padding + scroll_width + fixed_width + widest
        anchor_width = anchor.winfo_width() if anchor is not None and anchor.winfo_exists() else 0
        inner_width = max(220, min(width_cap, max(needed, anchor_width if anchor_width > 1 else 0)))
        menu_width = inner_width + 2 * menu_shadow
        text_width = inner_width - 2 * menu_padding - scroll_width - fixed_width

        panel = RoundedPanel(self.root, background=PANEL, fill=PANEL, border=MENU_BORDER,
                             padding=menu_padding, radius=13, shadow=menu_shadow - 1)
        content = panel.content
        content.columnconfigure(0, weight=1)
        content.rowconfigure(2, weight=1)

        query = tk.StringVar(panel)
        search = ttk.Entry(content, textvariable=query, width=1, style="Dropdown.TEntry")
        search.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        vector_icon(search, 15, background=MENU_FIELD, kind="search", color=SEARCH_HINT).place(
            x=12, rely=0.5, anchor="w",
        )
        # 占位提示只覆盖显示，不写入搜索变量；有焦点也保留，避免展开瞬间是一个空框。
        hint = tk.Label(search, text="搜索分支", background=MENU_FIELD, foreground=SEARCH_HINT,
                        font=self.body_font)
        hint.bind("<Button-1>", lambda event: search.focus_set())

        def update_hint(*args):
            if query.get():
                hint.place_forget()
            else:
                hint.place(x=46, rely=0.5, anchor="w")

        search.bind("<FocusIn>", update_hint, add="+")
        search.bind("<FocusOut>", update_hint, add="+")

        caption = tk.Label(content, text="本地分支", background=PANEL, foreground=MUTED,
                           font=self.menu_caption_font, anchor="w")
        caption.grid(row=1, column=0, sticky="w", padx=(10, 0), pady=(0, 2))

        holder = tk.Frame(content, background=PANEL)
        holder.grid(row=2, column=0, sticky="nsew")
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        canvas = tk.Canvas(holder, background=PANEL, highlightthickness=0, takefocus=False, width=1, height=1)
        canvas.grid(row=0, column=0, sticky="nsew")
        inner = tk.Frame(canvas, background=PANEL)
        inner.columnconfigure(0, weight=1)
        window = canvas.create_window(0, 0, window=inner, anchor="nw")
        scroll = None

        def sync_scroll(event=None):
            if not canvas.winfo_exists():
                return
            canvas.configure(scrollregion=canvas.bbox("all"))
            # 这里不强制回到顶部：初次展开的布局事件会把当前分支的定位冲掉，筛选重建在 rebuild 里已回到顶部。
            if scroll is not None:
                scroll.set(*canvas.yview())

        inner.bind("<Configure>", sync_scroll)
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window, width=event.width))
        if overflowing:
            scroll = ScrollThumb(holder, background=PANEL, thumb="#d8d2ea", active="#bdb3dd",
                                 command=canvas.yview, width=7)
            scroll.grid(row=0, column=1, sticky="ns", padx=(4, 0))
            canvas.configure(yscrollcommand=scroll.set)
        empty_label = ttk.Label(inner, text="没有匹配的分支。", style="CardCaption.TLabel")

        buttons = []
        visible = []
        self.branch_menu = panel
        self.branch_menu_anchor = anchor
        self.branch_menu_canvas = canvas
        self.branch_menu_inner = inner
        self.branch_menu_search = search
        self.branch_menu_buttons = buttons
        self.branch_menu_branches = visible
        layout = {}

        def rebuild(*args):
            wanted = query.get().strip().casefold()
            filtered = [branch for branch in branches if not wanted or wanted in branch.casefold()]
            for button in buttons:
                button.destroy()
            buttons.clear()
            visible[:] = filtered
            if filtered:
                empty_label.grid_remove()
            else:
                empty_label.grid(row=0, column=0, sticky="w", padx=10, pady=6)
            for index, branch in enumerate(filtered):
                current = branch == self.branch
                label_text = ellipsize(branch, self.body_font, text_width)
                button = ttk.Button(
                    inner, text=label_text, width=1, style="BranchRow.TButton",
                    command=lambda value=branch: self.pick_branch(value),
                )
                button.grid(row=index, column=0, sticky="ew", pady=(0, row_gap))
                ButtonIcon(
                    button, "branch", size=15, color=ACCENT if current else MUTED, font=self.body_font,
                    bg=PANEL, hover_bg=TINT, gap=7, padx=10, anchor="w",
                )
                if current:
                    check = tk.Label(button, text="✓", background=PANEL, foreground=ACCENT, font=self.body_font)
                    check.place(relx=1.0, x=-12, rely=0.5, anchor="e")
                    button.bind("<Enter>", lambda event, label=check: label.configure(background=TINT), add="+")
                    button.bind("<Leave>", lambda event, label=check: label.configure(background=PANEL), add="+")
                if label_text != branch:
                    attach_tooltip(button, lambda value=branch: value, typeface=self.body_font)
                button.bind("<Up>", lambda event, item=index: (
                    self.move_branch_menu(item - 1) if item else self.focus_branch_search()
                ))
                button.bind("<Down>", lambda event, item=index: self.move_branch_menu(item + 1))
                button.bind("<Home>", lambda event: self.move_branch_menu(0))
                button.bind("<End>", lambda event: self.move_branch_menu(len(visible) - 1))
                button.bind("<Return>", lambda event, value=branch: self.pick_branch(value))
                button.bind("<Escape>", self.dismiss_branch_menu)
                button.bind("<MouseWheel>", self.scroll_branch_menu)
                buttons.append(button)
            # 未输入关键词时默认停在当前分支；有筛选时停在第一条匹配上。
            self.branch_menu_active = (
                filtered.index(self.branch) if not wanted and self.branch in filtered else 0
            )
            canvas.yview_moveto(0)
            update_hint()
            if layout:
                rows = max(1, min(len(filtered), max_visible))
                panel.place_configure(height=layout["height_for"](rows))
            # 筛选后内容或面板高度变化，等布局稳定再重算滚动区域，避免残留旧滑块。
            panel.after_idle(sync_scroll)

        def focus_active_row(event=None):
            if buttons:
                index = min(self.branch_menu_active, len(buttons) - 1)
                buttons[index].focus_set()
                self.reveal_branch_row(index)
            return "break"

        def pick_active(event=None):
            if visible and 0 <= self.branch_menu_active < len(visible):
                self.pick_branch(visible[self.branch_menu_active])
            return "break"

        search.bind("<Down>", focus_active_row)
        search.bind("<Return>", pick_active)
        search.bind("<Escape>", self.dismiss_branch_menu)
        canvas.bind("<MouseWheel>", self.scroll_branch_menu)
        inner.bind("<MouseWheel>", self.scroll_branch_menu)

        rebuild()
        self.root.update_idletasks()
        row_height = buttons[0].winfo_reqheight() if buttons else 0
        if row_height <= 1:
            row_height = self.body_font.metrics("linespace") + 12
        search_height = search.winfo_reqheight()
        if search_height <= 1:
            search_height = self.body_font.metrics("linespace") + 12
        caption_height = caption.winfo_reqheight()
        if caption_height <= 1:
            caption_height = self.menu_caption_font.metrics("linespace")

        def height_for(rows):
            # 每行按钮都带底部 row_gap，内容高度与面板高度对齐后筛选结果才不会多出 2 像素滚动条。
            inner_height = (2 * menu_padding + search_height + 8 + caption_height + 2
                            + rows * (row_height + row_gap))
            return inner_height + 2 * menu_shadow

        layout["height_for"] = height_for
        menu_height = height_for(min(len(branches), max_visible))

        root_width = max(self.root.winfo_width(), menu_width + 24)
        root_height = max(self.root.winfo_height(), menu_height + 24)
        if anchor is not None and anchor.winfo_exists():
            ax = anchor.winfo_rootx() - self.root.winfo_rootx()
            ay = anchor.winfo_rooty() - self.root.winfo_rooty()
            aw, ah = anchor.winfo_width(), anchor.winfo_height()
        else:
            ax, ay, aw, ah = 16, 16, 0, 0
        # 分支选择器左对齐展开；超出窗口时夹在边界内。
        # 投影占掉外层几像素，位置与尺寸都回补，白色面板才和触发控件严格对齐。
        x = ax - menu_shadow
        x = max(12, min(x, root_width - menu_width - 12))
        y = ay + ah + 8 - menu_shadow
        if y + menu_height - menu_shadow > root_height - 12:
            above = ay - menu_height - 8 + menu_shadow
            y = above if above >= 12 else max(12, root_height - menu_height - 12)
        panel.place(x=x, y=y, width=menu_width, height=menu_height)
        panel.lift()
        # 只记录展开时的窗口尺寸：焦点切换等触发的同名事件不应把菜单收起。
        self.branch_menu_root_size = (self.root.winfo_width(), self.root.winfo_height())
        query.trace_add("write", rebuild)
        update_hint()
        search.focus_set()
        self.reveal_branch_row(self.branch_menu_active)

    def close_branch_menu(self):
        """收起分支下拉列表并解除引用；调用方负责把焦点还给触发入口。"""
        menu, self.branch_menu = self.branch_menu, None
        self.branch_menu_anchor = None
        self.branch_menu_buttons = []
        self.branch_menu_branches = []
        self.branch_menu_canvas = None
        self.branch_menu_inner = None
        self.branch_menu_search = None
        self.branch_menu_root_size = None
        if menu is not None:
            menu.destroy()

    def focus_branch_search(self):
        search = self.branch_menu_search
        if search is not None and search.winfo_exists():
            search.focus_set()
        return "break"

    def focus_branch_trigger(self):
        if self.branch_button.winfo_exists() and not self.busy:
            self.branch_button.focus_set()

    def pick_branch(self, branch):
        """点选分支：与当前分支相同则仅收起，否则交给后台进程执行 checkout。"""
        if self.branch_menu is None:
            return
        self.close_branch_menu()
        if branch != self.branch:
            self.switch_branch(branch)
        else:
            self.focus_branch_trigger()

    def dismiss_branch_menu(self, event=None):
        self.close_branch_menu()
        self.focus_branch_trigger()
        return "break"

    def move_branch_menu(self, index):
        """方向键在分支行之间移动焦点，列表较长时把目标行滚入可见区域。"""
        if self.branch_menu is None or not self.branch_menu_buttons:
            return "break"
        index = max(0, min(len(self.branch_menu_buttons) - 1, index))
        self.branch_menu_active = index
        self.branch_menu_buttons[index].focus_set()
        self.reveal_branch_row(index)
        return "break"

    def reveal_branch_row(self, index):
        canvas, inner = self.branch_menu_canvas, self.branch_menu_inner
        if canvas is None or inner is None or not canvas.winfo_exists():
            return
        buttons = self.branch_menu_buttons
        if index < 0 or index >= len(buttons):
            return
        canvas.update_idletasks()
        height, total = canvas.winfo_height(), inner.winfo_height()
        if height <= 1 or total <= height:
            return
        top = canvas.canvasy(0)
        y = buttons[index].winfo_y()
        bottom = y + buttons[index].winfo_height()
        if y < top:
            canvas.yview_moveto(max(0.0, y / total))
        elif bottom > top + height:
            canvas.yview_moveto(max(0.0, (bottom - height) / total))

    def scroll_branch_menu(self, event):
        canvas, inner = self.branch_menu_canvas, self.branch_menu_inner
        if canvas is not None and inner is not None and canvas.winfo_exists():
            if inner.winfo_height() > canvas.winfo_height() and event.delta:
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def _descends_from(self, widget, ancestor):
        while widget is not None:
            if widget is ancestor:
                return True
            widget = getattr(widget, "master", None)
        return False

    def on_root_click(self, event):
        """点击下拉面板及分支入口以外的区域时收起列表，入口本身的点击由开关逻辑处理。"""
        if self.branch_menu is None or event.widget is None:
            return
        if self._descends_from(event.widget, self.branch_menu):
            return
        if self._descends_from(event.widget, self.branch_button):
            return
        self.close_branch_menu()

    def on_root_configure(self, event):
        if event.widget is not self.root or self.branch_menu is None:
            return
        size = (self.root.winfo_width(), self.root.winfo_height())
        if size != self.branch_menu_root_size:
            self.close_branch_menu()

    def on_root_escape(self, event):
        if self.branch_menu is not None:
            self.close_branch_menu()
            self.focus_branch_trigger()
            return "break"

    def select_project(self, path):
        if not self.ready or self.busy:
            return
        if path != self.settings.selected and any(project.path == path for project in self.settings.projects):
            self.save_project_choice(replace(self.settings, selected=path))
            self.project_list.focus_set()

    def save_project_choice(self, candidate):
        try:
            self.settings_store.save(candidate)
        except (SyncError, OSError, ValueError) as error:
            self.render_project_list()
            self.set_status("保存项目列表失败", failed=True)
            self.write_log(str(error))
            return False
        self.settings = candidate
        # 新添加的项目即使不匹配上次的搜索词，也应立即在侧栏显示出来。
        self.project_query.set("")
        self.render_project_list()
        self.write_log()
        self.refresh_project()
        return True

    def show_settings(self, project=None):
        if not self.ready or self.busy:
            return
        connection = (project.connection if project else None) or self.settings.default
        saved_login, saved_folder = "", ""
        credential_error = ""
        try:
            saved_login, saved_folder = self.credential_store.read(connection)
        except (SyncError, OSError, ValueError) as error:
            credential_error = f"无法读取已保存的密码，请检查系统凭据库或重新输入。{error}"
        dialog = tk.Toplevel(self.root, background=BACKGROUND)
        dialog.title("项目设置" if project else "默认 ZFile 设置")
        dialog.transient(self.root)
        dialog.resizable(True, False)
        dialog.columnconfigure(0, weight=1)
        offset = adopt_macos_window_chrome(dialog)
        panel = ttk.Frame(dialog, padding=(22, 18 + offset, 22, 16))
        panel.grid(row=0, column=0, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        project_name = tk.StringVar(dialog, project.name if project else "")
        inherited = tk.BooleanVar(dialog, bool(project and project.connection is None))
        account_required = tk.BooleanVar(dialog, bool(connection.username))
        clear_folder_password = tk.BooleanVar(dialog)
        entries = []
        variables = []
        account_variables = []
        account_entries = []

        def add_card(title):
            wrapper = RoundedPanel(panel, background=BACKGROUND, fill=PANEL, border=BORDER, padding=16, radius=14)
            wrapper.grid(sticky="ew", pady=(0, 12))
            content = wrapper.content
            content.columnconfigure(0, weight=1, uniform="fields")
            content.columnconfigure(1, weight=1, uniform="fields")
            head = tk.Frame(content, background=PANEL)
            head.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
            ttk.Label(head, text=title, style="Card.TLabel", font=self.section_font).pack(side="left")
            return content, head

        project_entry = None
        if project:
            content, _ = add_card("项目")
            ttk.Label(content, text="项目名称（两端保持一致）", style="Card.TLabel").grid(
                row=1, column=0, columnspan=2, sticky="w",
            )
            project_entry = ttk.Entry(content, textvariable=project_name, width=1, style="Field.TEntry")
            project_entry.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 12))
            inherit_row = tk.Frame(content, background=PANEL)
            inherit_row.grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 2))
            inherit_switch = ToggleSwitch(inherit_row, variable=inherited, background=PANEL)
            inherit_switch.pack(side="left")
            inherit_label = tk.Label(inherit_row, text="使用默认 ZFile 设置", background=PANEL, foreground=INK,
                                     font=self.body_font, cursor="hand2")
            inherit_label.pack(side="left", padx=(10, 0))
            inherit_label.bind("<Button-1>", lambda event: inherit_switch.invoke())

        content, _ = add_card("连接")
        site_var = tk.StringVar(dialog, connection.site)
        storage_var = tk.StringVar(dialog, connection.storage)
        folder_var = tk.StringVar(dialog, connection.folder)
        folder_password_var = tk.StringVar(dialog, saved_folder)
        variables.extend((site_var, storage_var, folder_var, folder_password_var))
        ttk.Label(content, text="站点地址", style="Card.TLabel").grid(row=1, column=0, columnspan=2, sticky="w")
        site_entry = ttk.Entry(content, textvariable=site_var, width=1, style="Field.TEntry")
        site_entry.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 12))
        ttk.Label(content, text="存储源", style="Card.TLabel").grid(row=3, column=0, sticky="w")
        ttk.Label(content, text="共享目录", style="Card.TLabel").grid(row=3, column=1, sticky="w", padx=(14, 0))
        storage_entry = ttk.Entry(content, textvariable=storage_var, width=1, style="Field.TEntry")
        storage_entry.grid(row=4, column=0, sticky="ew", pady=(6, 12))
        folder_entry = ttk.Entry(content, textvariable=folder_var, width=1, style="Field.TEntry")
        folder_entry.grid(row=4, column=1, sticky="ew", padx=(14, 0), pady=(6, 12))
        ttk.Label(content, text="共享目录密码（网页的文件夹访问密码，留空保留）",
                  style="Card.TLabel").grid(row=5, column=0, columnspan=2, sticky="w")
        folder_password_entry = PasswordEntry(content, textvariable=folder_password_var)
        folder_password_entry.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(6, 10))
        clear_item = CheckItem(
            content, text="清除已保存的共享目录密码", variable=clear_folder_password,
            background=PANEL, typeface=self.body_font,
        )
        clear_item.grid(row=7, column=0, columnspan=2, sticky="w")
        entries.extend((site_entry, storage_entry, folder_entry, folder_password_entry))

        content, head = add_card("账号验证")
        account_switch = ToggleSwitch(head, variable=account_required, background=PANEL)
        account_switch.pack(side="right")
        account_hint = tk.Label(head, text="站点需要账号验证", background=PANEL, foreground=INK,
                                font=self.body_font, cursor="hand2")
        account_hint.pack(side="right", padx=(0, 10))
        account_hint.bind("<Button-1>", lambda event: account_switch.invoke())
        account_panel = tk.Frame(content, background=PANEL)
        account_panel.grid(row=1, column=0, columnspan=2, sticky="ew")
        account_panel.columnconfigure(0, weight=1, uniform="fields")
        account_panel.columnconfigure(1, weight=1, uniform="fields")
        ttk.Label(account_panel, text="ZFile 账号", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(account_panel, text="登录密码（留空保留）", style="Card.TLabel").grid(
            row=0, column=1, sticky="w", padx=(14, 0),
        )
        username_var = tk.StringVar(dialog, connection.username)
        password_var = tk.StringVar(dialog, saved_login)
        account_variables.extend((username_var, password_var))
        username_entry = ttk.Entry(account_panel, textvariable=username_var, width=1, style="Field.TEntry")
        username_entry.grid(row=1, column=0, sticky="ew", pady=(6, 2))
        login_entry = PasswordEntry(account_panel, textvariable=password_var)
        login_entry.grid(row=1, column=1, sticky="ew", padx=(14, 0), pady=(6, 2))
        account_entries.extend((username_entry, login_entry))

        error_text = tk.StringVar(dialog, credential_error)
        error_label = tk.Label(panel, textvariable=error_text, background=BACKGROUND, foreground=ERROR,
                               font=self.body_font, justify="left", anchor="w", wraplength=560)
        error_label.grid(sticky="ew", pady=(0, 6))

        def sync_error_visibility(*args):
            if error_text.get():
                error_label.grid()
            else:
                error_label.grid_remove()

        error_text.trace_add("write", sync_error_visibility)
        sync_error_visibility()

        def resize_dialog():
            dialog.update_idletasks()
            width = max(640, dialog.winfo_width())
            dialog.geometry(f"{width}x{dialog.winfo_reqheight()}")

        def update_connection_fields(*args):
            use_default = inherited.get()
            state = ("disabled",) if use_default else ("!disabled",)
            for entry in entries:
                entry.state(state)
            clear_item.state(state)
            account_switch.state(state)
            if account_required.get():
                account_panel.grid()
            else:
                account_panel.grid_remove()
            for entry in account_entries:
                entry.state(state)
            if not use_default and clear_folder_password.get():
                entries[-1].state(("disabled",))
            resize_dialog()

        inherited.trace_add("write", update_connection_fields)
        clear_folder_password.trace_add("write", update_connection_fields)
        account_required.trace_add("write", update_connection_fields)
        update_connection_fields()

        def clear_previous_passwords(*args):
            # 地址或账号变化时，不能把回填的旧密码误保存到另一个连接。
            site, storage, folder = (item.get().strip() for item in variables[:3])
            username = account_variables[0].get().strip() if account_required.get() else ""
            login_changed = (site.rstrip("/"), username) != (connection.site.rstrip("/"), connection.username)
            folder_changed = login_changed or (storage, folder) != (connection.storage, connection.folder)
            if login_changed and account_variables[1].get() == saved_login:
                account_variables[1].set("")
            if folder_changed and variables[-1].get() == saved_folder:
                variables[-1].set("")

        for variable in (*variables[:3], account_variables[0], account_required):
            variable.trace_add("write", clear_previous_passwords)

        def accept():
            use_default = inherited.get()
            name = project_name.get().strip()
            site, storage, folder, folder_password = (item.get() for item in variables)
            username, login_password = (item.get() for item in account_variables) if account_required.get() else ("", "")
            try:
                custom = None
                if not use_default:
                    custom = Connection(site.strip(), storage.strip(), folder.strip(), username.strip())
                    if account_required.get() and not custom.username:
                        raise SyncError("站点需要账号验证时，请填写 ZFile 账号。")
                    if login_password and not custom.username:
                        raise SyncError("请先填写 ZFile 账号，再保存登录密码。")
                if project:
                    projects = [
                        replace(item, name=name, connection=custom) if item.path == project.path else item
                        for item in self.settings.projects
                    ]
                    candidate = replace(self.settings, projects=projects)
                else:
                    candidate = replace(self.settings, default=custom)

                self.settings_store.save(candidate)
            except (SyncError, OSError, ValueError) as error:
                error_text.set(str(error))
                resize_dialog()
                return

            self.settings = candidate
            self.render_project_list()
            self.refresh_project()
            # 只有项目设置有效并已落盘时，才更新系统凭据。留空不动对应的旧凭据。
            if custom is not None:
                login_update = login_password or None
                folder_update = "" if clear_folder_password.get() else (folder_password or None)
                if login_update is not None or folder_update is not None:
                    try:
                        self.credential_store.save(custom, login_password=login_update, folder_password=folder_update)
                    except (SyncError, OSError, ValueError) as error:
                        self.set_status("设置已保存，密码未全部保存", failed=True)
                        error_text.set(f"请重试保存密码。{error}")
                        resize_dialog()
                        return
            dialog.destroy()

        tk.Frame(panel, background="#e9e6f2", height=1).grid(sticky="ew", pady=(4, 12))
        footer = tk.Frame(panel, background=BACKGROUND)
        footer.grid(sticky="ew")
        footer.columnconfigure(0, weight=1)
        if project:
            def remove_then_close():
                # 先关闭设置弹窗释放 grab，移除确认框才能正常获得焦点。
                path = project.path
                dialog.destroy()
                self.remove_project(path)

            ttk.Button(footer, text="移除项目", style="Stop.TButton",
                       command=remove_then_close).grid(row=0, column=0, sticky="w")
        ttk.Button(footer, text="取消", style="TButton", command=dialog.destroy).grid(
            row=0, column=1, padx=(0, 8),
        )
        ttk.Button(footer, text="保存设置", style="Primary.TButton", command=accept).grid(row=0, column=2)
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.grab_set()
        dialog.update_idletasks()
        height = dialog.winfo_reqheight()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - 640) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - height) // 2)
        dialog.geometry(f"640x{height}+{x}+{y}")
        (project_entry if project else entries[0]).focus_set()

    def switch_branch(self, branch):
        """在后台进程执行 git checkout，不阻塞窗口，完成后刷新项目状态。"""
        project = self.active_project()
        if (
            self.busy or not self.ready or not project or project.kind != KIND_GIT
            or not branch or branch == self.branch
        ):
            return
        connection = project.connection or self.settings.default
        label = "切换分支"
        self.dismiss_success_notice()
        self.hide_banner()
        self.stopping = False
        self.closing = False
        self.events = Queue()
        self.operation_started = perf_counter()
        self.set_busy(True)
        self.set_status(f"正在切换到 {branch}…")
        self.write_log(f"开始切换分支  {project.name} · {branch}")
        try:
            self.worker = SyncWorker("switch", project, branch, connection)
            self.events = self.worker.events
        except (OSError, ValueError):
            self.events.put(("error", "无法启动同步进程，请点击重试。"))
        self.root.after(100, self.poll_results, label)

    def upload_label(self):
        return "上传文件夹" if self.kind == KIND_FOLDER else "上传本地提交"

    def pull_label(self):
        return "拉取远端文件夹" if self.kind == KIND_FOLDER else "拉取远端提交"

    def start(self, action):
        project = self.active_project()
        if self.busy or not self.ready or not project or not self.target_ready:
            return
        self.dismiss_success_notice()
        self.hide_banner()
        connection = project.connection or self.settings.default

        label = "上传" if action == "upload" else "拉取"
        self.stopping = False
        self.closing = False
        self.events = Queue()
        self.operation_started = perf_counter()
        self.set_busy(True)
        self.upload_button.configure(text="正在上传…" if action == "upload" else self.upload_label())
        self.pull_button.configure(text="正在拉取…" if action == "pull" else self.pull_label())
        self.upload_icon.layout()
        self.pull_icon.layout()
        self.set_status(f"正在{label}…")
        detail = f"{project.name} · {self.branch}" if self.branch else project.name
        self.write_log(f"开始{label}  {detail}")
        try:
            self.worker = SyncWorker(action, project, self.branch, connection)
            self.events = self.worker.events
        except (OSError, ValueError):
            self.events.put(("error", "无法启动同步进程，请点击重试。"))
        self.root.after(100, self.poll_results, label)

    def stop(self):
        """点击后立即终止同步，并忽略取消期间到达的旧进度和完成事件。"""
        if not self.busy or self.stopping:
            return
        self.stopping = True
        self.stop_button.state(("disabled",))
        self.set_status("正在停止…")
        if self.worker is not None:
            self.worker.stop()
        else:
            self.events.put(("stopped", ""))

    def poll_results(self, label):
        try:
            while True:
                event, message = self.events.get_nowait()
                if event == "stop_error":
                    self.stopping = False
                    self.closing = False
                    self.stop_button.state(("!disabled",))
                    self.write_log(message, failed=True)
                    self.set_status(message, failed=True)
                    continue
                if self.stopping and event != "stopped":
                    continue
                if event == "progress":
                    self.write_log(message)
                    self.set_status(message)
                    continue
                if event == "error":
                    self.write_log(message, failed=True)
                # 刷新会重新读取外部 Git 状态，成功提醒保留本次任务实际操作的项目与分支。
                project = self.active_project()
                completed_project = project.name if project else "当前项目"
                completed_branch = self.branch
                completed_kind = self.kind
                self.refresh_project()
                if label == "切换分支" and event == "done":
                    # 切换成功后刷新得到的是新分支，提醒与横幅按新分支展示。
                    completed_branch = self.branch
                elapsed = perf_counter() - self.operation_started if self.operation_started is not None else None
                if event == "stopped":
                    result = f"{label}已停止"
                else:
                    result = f"{label}失败" if event == "error" else f"{label}成功"
                if elapsed is not None:
                    result += f" · 用时 {elapsed:.1f} 秒"
                self.write_log(result, failed=event == "error")
                if event == "done":
                    if label == "切换分支":
                        caption = f"已执行 git checkout {completed_branch}；上传和拉取使用这个分支。"
                    elif completed_kind == KIND_FOLDER:
                        caption = "已按远端覆盖同名文件；本地其他文件保留。"
                    else:
                        caption = "上传仅包含已提交代码；两端使用相同的同步名称和分支。"
                    self.show_result_banner("success", result, caption)
                elif event == "error":
                    self.show_result_banner("error", result, "详细错误见下方同步日志。")
                else:
                    caption = ("已终止本次分支切换；请确认仓库状态。" if label == "切换分支"
                               else "已终止本次同步；重新操作前请确认仓库状态。")
                    self.show_result_banner("stopped", result, caption)
                if self.worker is not None:
                    self.worker.cleanup()
                    self.worker = None
                self.set_busy(False)
                self.render_project_list()
                self.upload_button.configure(
                    text="重试上传" if event == "error" and label == "上传" else self.upload_label(),
                )
                self.pull_button.configure(
                    text="重试拉取" if event == "error" and label == "拉取" else self.pull_label(),
                )
                self.upload_icon.layout()
                self.pull_icon.layout()
                if self.closing:
                    self.root.destroy()
                elif event == "done":
                    # 回收任务并恢复按钮后显示非阻塞提醒；停止和退出不提示成功。
                    self.show_success_notice(label, completed_project, completed_branch, elapsed)
                return
        except Empty:
            self.root.after(100, self.poll_results, label)

    def close(self):
        """先结束当前同步及其 Git 子进程，再关闭窗口并退出应用。"""
        self.dismiss_success_notice()
        if self.busy:
            self.closing = True
            self.stop()
        else:
            self.root.destroy()


def main():
    if sys.platform == "darwin" and tk.TkVersion < 8.6:
        print("当前 Tk 版本在 macOS 上可能白屏。请双击 ZFile 代码同步.app 启动。", file=sys.stderr)
        return 1
    try:
        root = tk.Tk()
    except tk.TclError as error:
        print(f"无法启动图形界面。{error}", file=sys.stderr)
        return 1
    app = SyncApp(root)
    try:
        root.mainloop()
    finally:
        # mainloop 若被其他退出入口结束，也不让同步进程留在后台继续操作仓库。
        if app.worker is not None:
            app.worker.terminate()
            app.worker.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
