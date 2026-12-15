"""管理本地项目并运行 Git bundle 同步的桌面窗口。"""

import sys
import tkinter as tk
import webbrowser
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from time import perf_counter
from tkinter import filedialog, font, ttk

sys.dont_write_bytecode = True

from bundle_git import SyncError
from desktop_settings import AppSettings, Connection, CredentialStore, Project, SettingsStore
from desktop_sync import default_project_name, find_repository, inspect_repository
from desktop_worker import SyncWorker
from desktop_widgets import (
    AutoScrollbar, ButtonIcon, CheckItem, PasswordEntry, ProjectList, RoundedPanel,
    ToggleSwitch, attach_tooltip, button_style, ellipsize, entry_style,
    vector_icon, wrap_two_lines,
)


BACKGROUND = "#f6f6fa"
PANEL = "#ffffff"
INK = "#211f2e"
MUTED = "#6e6c7e"
SIDEBAR = "#eae6f5"
SIDEBAR_HOVER = "#e0daf0"
SIDEBAR_LINE = "#d9d2ec"
SIDEBAR_DIVIDER = "#dcd6ee"
SIDEBAR_TEXT = "#211f2e"
SIDEBAR_MUTED = "#7a7590"
SIDEBAR_ICON = "#8f88a8"
SEARCH_HINT = "#8b84a1"
BORDER = "#e7e4f0"
ACCENT = "#6a5cf5"
ACCENT_ACTIVE = "#5847e8"
TINT = "#eeecfd"
TINT_BORDER = "#e2ddfa"
TILE_FILL = "#f1effe"
ERROR = "#c0392f"
SUCCESS = "#189a4a"
SUCCESS_FILL = "#e6f6ec"
SUCCESS_BORDER = "#bfe6cd"


class SyncApp:
    def __init__(self, root, settings_store=None, credential_store=None):
        self.root = root
        self.settings_store = settings_store if settings_store is not None else SettingsStore()
        self.credential_store = credential_store if credential_store is not None else CredentialStore()
        self.settings = AppSettings()
        self.ready = False
        self.busy = False
        self.branch = ""
        self.events = Queue()
        self.worker = None
        self.stopping = False
        self.closing = False
        self.project_logs = {}
        self.last_sync = {}
        self.sync_ok = {}
        self.operation_started = None
        self.success_notice = None
        self.success_notice_after = None
        self.title = tk.StringVar(root, "选择项目")
        self.display_title = tk.StringVar(root, "选择项目")
        self.breadcrumb = tk.StringVar(root, "项目管理")
        self.project_count = tk.StringVar(root, "0")
        self.last_sync_text = tk.StringVar(root)
        self.project_query = tk.StringVar(root)
        self.repo_path = tk.StringVar(root)
        self.repo_display = tk.StringVar(root)
        self.branch_text = tk.StringVar(root)
        self.branch_display = tk.StringVar(root)
        self.sync_name = tk.StringVar(root)
        self.sync_display = tk.StringVar(root)
        self.target_path = tk.StringVar(root)
        self.target_display = tk.StringVar(root)
        self.target_summary = tk.StringVar(root)
        self.status = tk.StringVar(root, "正在读取项目列表…")

        root.title("ZFile 代码同步")
        root.geometry("1160x800")
        root.minsize(880, 720)
        root.configure(background=BACKGROUND)
        self.app_icon = tk.PhotoImage(file=str(Path(__file__).resolve().parent / "assets" / "app-icon.png"))
        # 同时设置运行中的 Dock／任务栏图标，避免 Python 的默认空白图标。
        root.iconphoto(True, self.app_icon)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Control-o>", lambda event: self.add_project())
        if sys.platform == "darwin":
            root.bind("<Command-o>", lambda event: self.add_project())
            # Mac 菜单和 Dock 的“退出”也走同一清理流程，不能直接销毁窗口。
            root.createcommand("tk::mac::Quit", self.close)
        self.configure_styles()
        self.build()
        self.project_query.trace_add("write", lambda *args: (self.render_project_list(), self.update_search_hint()))
        self.set_busy(False)
        root.after_idle(self.restore_settings)

    def configure_styles(self):
        """浅薰衣草侧栏配浅灰内容区与白色卡片，按钮继续使用可键盘操作的 ttk.Button。"""
        style = ttk.Style(self.root)
        style.theme_use("clam")
        self.body_font = font.nametofont("TkDefaultFont")
        self.body_font.configure(size=11)
        families = set(font.families(self.root))
        text_family = next((name for name in ("PingFang SC", "Microsoft YaHei UI") if name in families), None)
        if text_family:
            self.body_font.configure(family=text_family)
        self.title_font = self.body_font.copy()
        display_font = next((name for name in ("Avenir Next", "Bahnschrift") if name in families), None)
        if display_font:
            self.title_font.configure(family=display_font)
        self.title_font.configure(size=26, weight="bold")
        self.section_font = self.body_font.copy()
        self.section_font.configure(size=13, weight="bold")
        self.small_font = self.body_font.copy()
        self.small_font.configure(size=10)
        self.brand_font = self.body_font.copy()
        self.brand_font.configure(size=15, weight="bold")
        self.nav_font = self.body_font.copy()
        self.nav_font.configure(weight="bold")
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
        style.configure("Side.TLabel", background=SIDEBAR, foreground=SIDEBAR_TEXT)
        style.configure("SideCaption.TLabel", background=SIDEBAR, foreground=SIDEBAR_MUTED, font=self.small_font)
        style.configure("Panel.TLabel", background=PANEL)
        style.configure("Card.TLabel", background=PANEL)
        style.configure("CardCaption.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Caption.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Section.TLabel", background=PANEL, font=self.section_font)
        style.configure("Failure.TLabel", foreground=ERROR)
        for name, trough, thumb, active in (
            ("Slim.Vertical.TScrollbar", SIDEBAR, "#cfc9e2", "#b3a9d9"),
            ("Log.Vertical.TScrollbar", PANEL, "#cfcade", "#a89fc9"),
        ):
            hidden = name.replace(".Vertical.TScrollbar", "Hidden.Vertical.TScrollbar")
            layout = [("Vertical.Scrollbar.trough", {
                "sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})],
            })]
            for style_name, face, face_active in ((name, thumb, active), (hidden, trough, trough)):
                style.layout(style_name, layout)
                style.configure(style_name, background=face, troughcolor=trough,
                                bordercolor=trough, lightcolor=face, darkcolor=face,
                                borderwidth=0, arrowsize=8, width=8)
                style.map(style_name, background=[("active", face_active)])
        self.button_images = []
        for name, fill, edge, text_color, hover, backdrop, typeface, disabled, disabled_fg, focus in (
            ("TButton", PANEL, BORDER, INK, "#f5f4fc", BACKGROUND, self.body_font,
             ("#eeecf5", "#e9e5f0"), "#a6a1b4", ACCENT),
            ("Ghost.TButton", BACKGROUND, BORDER, INK, "#edebf7", BACKGROUND, self.body_font,
             ("#eeecf5", "#e9e5f0"), "#a6a1b4", ACCENT),
            ("Primary.TButton", ACCENT, ACCENT, "#ffffff", ACCENT_ACTIVE, BACKGROUND, self.section_font,
             ("#dcd9ea", "#dcd9ea"), "#9a95ab", ACCENT),
            ("Pull.TButton", PANEL, BORDER, INK, "#f5f4fc", BACKGROUND, self.section_font,
             ("#dcd9ea", "#dcd9ea"), "#9a95ab", ACCENT),
            ("Quiet.TButton", PANEL, BORDER, MUTED, "#f5f4fc", PANEL, self.small_font,
             (PANEL, BORDER), "#b3aec2", ACCENT),
            ("Link.TButton", PANEL, PANEL, ACCENT, TINT, PANEL, self.body_font,
             (PANEL, PANEL), "#b3aec2", ACCENT),
            ("Side.TButton", SIDEBAR, SIDEBAR, INK, SIDEBAR_HOVER, SIDEBAR, self.body_font,
             (SIDEBAR, SIDEBAR), SIDEBAR_MUTED, ACCENT),
            ("Nav.TButton", PANEL, PANEL, INK, "#f7f5fd", SIDEBAR, self.nav_font,
             (PANEL, PANEL), SIDEBAR_MUTED, ACCENT),
            ("NavQuiet.TButton", SIDEBAR, SIDEBAR, "#4d4863", SIDEBAR_HOVER, SIDEBAR, self.nav_font,
             (SIDEBAR, SIDEBAR), SIDEBAR_MUTED, ACCENT),
            ("Add.TButton", PANEL, "#d6cff0", ACCENT, "#f3f0fc", SIDEBAR, self.body_font,
             (PANEL, "#d6cff0"), SIDEBAR_MUTED, ACCENT),
            ("Project.TButton", SIDEBAR, SIDEBAR, "#3c3753", SIDEBAR_HOVER, SIDEBAR, self.body_font,
             (SIDEBAR, SIDEBAR), SIDEBAR_MUTED, ACCENT),
            ("SelectedProject.TButton", PANEL, ACCENT, INK, "#fbfaff", SIDEBAR, self.body_font,
             (PANEL, ACCENT), SIDEBAR_MUTED, ACCENT),
            ("Field.TButton", "#f3f1fb", "#e4e1f1", "#4a4460", "#ece9fa", PANEL, self.body_font,
             ("#f3f1fb", "#e4e1f1"), "#b3aec2", ACCENT),
            ("Stop.TButton", "#fdecec", "#f0c6c6", ERROR, "#f9dcdc", BACKGROUND, self.body_font,
             None, "#c9a2a2", "#e08e8e"),
        ):
            self.button_images.extend(button_style(
                style, self.root, name, fill=fill, border=edge, foreground=text_color,
                hover=hover, canvas_background=backdrop, font=typeface,
                disabled=disabled, disabled_foreground=disabled_fg, focus_border=focus,
            ))
        style.configure("Primary.TButton", padding=(16, 12))
        style.configure("Pull.TButton", padding=(16, 12))
        style.configure("Quiet.TButton", padding=(9, 3))
        style.configure("Add.TButton", padding=(7, 1))
        style.configure("Ghost.TButton", padding=(11, 4))
        style.configure("Field.TButton", padding=(8, 3))
        for name in ("Nav.TButton", "NavQuiet.TButton"):
            style.configure(name, anchor="w", padding=(12, 9))
        style.configure("Side.TButton", anchor="w", padding=(10, 8))
        for name in ("Project.TButton", "SelectedProject.TButton"):
            style.configure(name, anchor="w", padding=(6, 9))
        for name, backdrop, fill, edge, text_color, focus in (
            ("Search.TEntry", SIDEBAR, PANEL, "#d9d3ee", INK, ACCENT),
            ("Field.TEntry", PANEL, "#fbfafe", "#dedbe9", INK, ACCENT),
        ):
            self.button_images.extend(entry_style(
                style, self.root, name, background=backdrop, fill=fill, border=edge,
                foreground=text_color, focus_border=focus,
            ))
        style.configure("Search.TEntry", padding=(30, 4))
        style.configure("Field.TEntry", padding=(4, 4))

    def build(self):
        self.root.columnconfigure(2, weight=1)
        self.root.rowconfigure(0, weight=1)
        self.build_sidebar()
        # 侧栏与内容区之间保留 1 像素分隔线，浅色侧栏也有明确边界。
        tk.Frame(self.root, background=SIDEBAR_DIVIDER, width=1).grid(row=0, column=1, sticky="ns")
        self.build_project_panel()

    def build_sidebar(self):
        sidebar = ttk.Frame(self.root, style="Side.TFrame", padding=(16, 22), width=300)
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.grid_propagate(False)
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(6, weight=1)
        brand = ttk.Frame(sidebar, style="Side.TFrame")
        brand.grid(row=0, column=0, sticky="ew", pady=(0, 24))
        badge = RoundedPanel(brand, background=SIDEBAR, fill=ACCENT, border=ACCENT, padding=8, radius=12)
        badge.grid(row=0, column=0, padx=(0, 11))
        vector_icon(badge.content, 22, background=ACCENT, kind="layers", color="#ffffff").pack()
        ttk.Label(brand, text="ZFile 代码同步", font=self.brand_font, style="Side.TLabel").grid(
            row=0, column=1, sticky="w",
        )
        self.nav_projects = ttk.Button(
            sidebar, text="项目管理", style="Nav.TButton", command=self.focus_project,
        )
        self.nav_projects.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        ButtonIcon(
            self.nav_projects, "folder", size=18, color=ACCENT, font=self.nav_font,
            bg=PANEL, hover_bg="#f7f5fd", padx=12, anchor="w",
        )
        self.nav_settings = ttk.Button(sidebar, text="设置", style="NavQuiet.TButton", command=self.show_settings)
        self.nav_settings.grid(row=2, column=0, sticky="ew")
        ButtonIcon(
            self.nav_settings, "sliders", size=18, color=SIDEBAR_ICON, font=self.nav_font,
            bg=SIDEBAR, hover_bg=SIDEBAR_HOVER, padx=12, anchor="w",
        )
        tk.Frame(sidebar, background=SIDEBAR_LINE, height=1).grid(row=3, column=0, sticky="ew", pady=(16, 16))
        project_heading = ttk.Frame(sidebar, style="Side.TFrame")
        project_heading.grid(row=4, column=0, sticky="ew", pady=(0, 12))
        project_heading.columnconfigure(1, weight=1)
        ttk.Label(project_heading, text="项目列表", style="Side.TLabel", font=self.section_font).grid(
            row=0, column=0, sticky="w",
        )
        count_badge = RoundedPanel(project_heading, background=SIDEBAR, fill="#dfd9f2", border="#dfd9f2",
                                   padding=3, radius=9)
        count_badge.grid(row=0, column=1, sticky="w", padx=(8, 0))
        tk.Label(count_badge.content, textvariable=self.project_count, background="#dfd9f2",
                 foreground=ACCENT, font=self.small_font).pack(padx=4)
        # 按实际文字宽度布局，避免 Windows 中文和全角加号超出固定的英文字符宽度。
        self.add_button = ttk.Button(
            project_heading, text="＋", width=0, style="Add.TButton", command=self.add_project,
        )
        self.add_button.grid(row=0, column=2, sticky="e")
        search = ttk.Frame(sidebar, style="Side.TFrame")
        search.grid(row=5, column=0, sticky="ew", pady=(0, 13))
        search.columnconfigure(0, weight=1)
        self.search_entry = ttk.Entry(search, textvariable=self.project_query, width=1, style="Search.TEntry")
        self.search_entry.grid(row=0, column=0, sticky="ew")
        self.search_entry.bind("<Escape>", lambda event: self.project_query.set(""))
        vector_icon(self.search_entry, 15, background=PANEL, kind="search", color=SIDEBAR_ICON).place(
            x=10, rely=0.5, anchor="w",
        )
        # 占位提示只覆盖显示，不写入搜索变量，避免把提示词当成筛选条件。
        self.search_hint = tk.Label(self.search_entry, text="搜索项目", background=PANEL,
                                    foreground=SEARCH_HINT, font=self.body_font)
        self.search_hint.place(x=31, rely=0.5, anchor="w")
        self.search_hint.bind("<Button-1>", lambda event: self.search_entry.focus_set())
        self.search_entry.bind("<FocusIn>", lambda event: self.update_search_hint())
        self.search_entry.bind("<FocusOut>", lambda event: self.update_search_hint())
        project_panel = ttk.Frame(sidebar, style="Side.TFrame")
        project_panel.grid(row=6, column=0, sticky="nsew")
        project_panel.columnconfigure(0, weight=1)
        project_panel.rowconfigure(0, weight=1)
        self.project_list = ProjectList(
            project_panel, background=SIDEBAR, color=SIDEBAR_ICON, selected_color=ACCENT,
            typeface=self.body_font, on_select=self.select_project,
            selected_fill=PANEL, hover_fill=SIDEBAR_HOVER, selected_hover_fill="#fbfaff",
        )
        self.project_list.grid(row=0, column=0, sticky="nsew")
        self.list_empty = ttk.Label(project_panel, style="SideCaption.TLabel", wraplength=235)
        tk.Frame(sidebar, background=SIDEBAR_LINE, height=1).grid(row=7, column=0, sticky="ew", pady=(14, 10))
        footer = ttk.Frame(sidebar, style="Side.TFrame")
        footer.grid(row=8, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.default_button = ttk.Button(
            footer, text="默认 ZFile 设置", style="Side.TButton", command=self.show_settings,
        )
        self.default_button.grid(row=0, column=0, sticky="ew")
        ButtonIcon(
            self.default_button, "sliders", size=18, color=SIDEBAR_ICON, font=self.body_font,
            bg=SIDEBAR, hover_bg=SIDEBAR_HOVER, padx=10, anchor="w",
        )
        ttk.Label(footer, text="›", style="SideCaption.TLabel", font=self.section_font).grid(row=0, column=1, padx=(4, 6))

    def update_search_hint(self):
        if self.project_query.get() or self.root.focus_get() is self.search_entry:
            self.search_hint.place_forget()
        else:
            self.search_hint.place(x=30, rely=0.5, anchor="w")

    def focus_project(self):
        self.project_list.focus_set()

    def build_project_panel(self):
        layout = ttk.Frame(self.root, padding=(30, 18))
        layout.grid(row=0, column=2, sticky="nsew")
        layout.columnconfigure(0, weight=1)
        layout.rowconfigure(7, weight=1)

        toolbar = ttk.Frame(layout)
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.columnconfigure(0, weight=1)
        self.breadcrumb_label = ttk.Label(toolbar, textvariable=self.breadcrumb, foreground=MUTED)
        self.breadcrumb_label.grid(row=0, column=0, sticky="w")
        self.refresh_button = ttk.Button(toolbar, text="↻  刷新仓库", style="Ghost.TButton", command=self.refresh_project)
        self.refresh_button.grid(row=0, column=1, sticky="e", padx=(12, 8))
        self.project_button = ttk.Button(
            toolbar, text="项目设置", style="Ghost.TButton",
            command=lambda: self.show_settings(self.active_project()),
        )
        self.project_button.grid(row=0, column=2, sticky="e")
        ButtonIcon(
            self.project_button, "sliders", size=16, color="#4b4560", font=self.body_font,
            bg=BACKGROUND, hover_bg="#edebf7", padx=11, gap=6,
        )
        toolbar.bind("<Configure>", self.resize_heading)
        tk.Frame(layout, background="#e9e6f2", height=1).grid(row=1, column=0, sticky="ew", pady=(10, 14))

        self.heading = heading = ttk.Frame(layout)
        heading.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        heading.columnconfigure(0, weight=1)
        self.title_label = ttk.Label(heading, textvariable=self.display_title, style="PageTitle.TLabel",
                                     width=1, anchor="w")
        self.title_label.grid(row=0, column=0, sticky="ew")
        self.status_block = ttk.Frame(heading)
        self.status_block.grid(row=0, column=1, sticky="ne", padx=(16, 0))
        self.stop_button = ttk.Button(self.status_block, text="■  停止", style="Stop.TButton", command=self.stop)
        self.stop_button.grid(row=0, column=0, sticky="e", padx=(0, 10))
        self.stop_button.grid_remove()
        self.status_pill = RoundedPanel(
            self.status_block, background=BACKGROUND, fill=TINT, border=TINT_BORDER, padding=7, radius=16,
        )
        self.status_pill.grid(row=0, column=1, sticky="e")
        self.status_label = tk.Label(self.status_pill.content, textvariable=self.status, background=TINT,
                                     foreground=ACCENT, font=self.section_font, anchor="e")
        self.status_label.pack(padx=6)
        self.last_sync_label = ttk.Label(self.status_block, textvariable=self.last_sync_text,
                                         foreground=MUTED, font=self.small_font)
        self.last_sync_label.grid(row=1, column=1, sticky="e", pady=(6, 0))
        self.last_sync_label.grid_remove()
        heading.bind("<Configure>", self.resize_heading)

        self.branch_chip = RoundedPanel(layout, background=BACKGROUND, fill=PANEL, border=BORDER,
                                        padding=6, radius=10)
        self.branch_chip.grid(row=3, column=0, sticky="w", pady=(0, 12))
        chip_row = tk.Frame(self.branch_chip.content, background=PANEL)
        chip_row.pack(padx=6)
        vector_icon(chip_row, 16, background=PANEL, kind="branch", color=SIDEBAR_ICON).pack(
            side="left", padx=(0, 8),
        )
        branch_label = tk.Label(chip_row, textvariable=self.branch_display, background=PANEL, foreground=INK,
                                font=self.body_font)
        branch_label.pack(side="left")
        attach_tooltip(branch_label, lambda: self.branch_text.get(), typeface=self.body_font)

        self.detail = RoundedPanel(layout, background=BACKGROUND, fill=PANEL, border=BORDER, padding=16, radius=14)
        self.detail.grid(row=4, column=0, sticky="ew")
        detail = self.detail.content
        detail.columnconfigure((0, 2), weight=1, uniform="ends")
        local = tk.Frame(detail, background=PANEL)
        local.grid(row=0, column=0, sticky="nsew")
        local.columnconfigure(1, weight=1)
        local_tile = RoundedPanel(local, background=PANEL, fill=TILE_FILL, border=TILE_FILL, padding=10, radius=12)
        local_tile.grid(row=0, column=0, rowspan=2, sticky="n", padx=(0, 14))
        vector_icon(local_tile.content, 26, background=TILE_FILL, kind="folder",
                    color="#7a6cf6", edge=ACCENT_ACTIVE).pack()
        ttk.Label(local, text="本地仓库", style="Section.TLabel").grid(row=0, column=1, sticky="w")
        self.repo_label = ttk.Label(local, textvariable=self.repo_display, style="Caption.TLabel",
                                    font=self.small_font, justify="left", anchor="w")
        self.repo_label.grid(row=1, column=1, sticky="ew", pady=(4, 0))
        attach_tooltip(self.repo_label, lambda: self.repo_path.get(), typeface=self.body_font)
        arrow = tk.Canvas(detail, width=44, height=44, background=PANEL, highlightthickness=0, takefocus=False)
        arrow.grid(row=0, column=1, padx=20, sticky="n", pady=(4, 0))
        arrow.create_oval(1, 1, 43, 43, fill=ACCENT, outline="")
        # 双向箭头与上传／拉取方向一致：上方向左、下方向右。
        arrow.create_line(31, 17.5, 10, 17.5, fill="#ffffff", width=2.6, capstyle="round", joinstyle="round")
        arrow.create_line(15.2, 12.2, 10, 17.5, 15.2, 22.8, fill="#ffffff", width=2.6,
                          capstyle="round", joinstyle="round")
        arrow.create_line(13, 26.5, 34, 26.5, fill="#ffffff", width=2.6, capstyle="round", joinstyle="round")
        arrow.create_line(28.8, 21.2, 34, 26.5, 28.8, 31.8, fill="#ffffff", width=2.6,
                          capstyle="round", joinstyle="round")
        remote = tk.Frame(detail, background=PANEL)
        remote.grid(row=0, column=2, sticky="nsew")
        remote.columnconfigure(1, weight=1)
        remote_tile = RoundedPanel(remote, background=PANEL, fill=TILE_FILL, border=TILE_FILL, padding=10, radius=12)
        remote_tile.grid(row=0, column=0, rowspan=2, sticky="n", padx=(0, 14))
        vector_icon(remote_tile.content, 26, background=TILE_FILL, kind="cloud", color=ACCENT).pack()
        remote_head = tk.Frame(remote, background=PANEL)
        remote_head.grid(row=0, column=1, sticky="w")
        ttk.Label(remote_head, text="ZFile 目录", style="Section.TLabel").pack(side="left")
        self.site_link = ttk.Button(remote_head, text=" ", width=0, style="Link.TButton", command=self.open_site)
        self.site_link.pack(side="left", padx=(6, 0))
        ButtonIcon(
            self.site_link, "external", size=15, color=ACCENT, font=self.body_font,
            bg=PANEL, hover_bg=TINT, gap=0, padx=4,
        )
        self.target_label = ttk.Label(remote, textvariable=self.target_display, style="Caption.TLabel",
                                      font=self.small_font, justify="left", anchor="w")
        self.target_label.grid(row=1, column=1, sticky="ew", pady=(4, 0))
        attach_tooltip(self.target_label, lambda: self.target_path.get(), typeface=self.body_font)
        tk.Frame(detail, background="#ece9f4", height=1).grid(row=1, column=0, columnspan=3,
                                                              sticky="ew", pady=(10, 9))
        name_row = tk.Frame(detail, background=PANEL)
        name_row.grid(row=2, column=0, columnspan=3, sticky="ew")
        name_row.columnconfigure(1, weight=1)
        ttk.Label(name_row, text="同步名称", style="CardCaption.TLabel",
                  font=self.small_font).grid(row=0, column=0, sticky="w", padx=(0, 24))
        self.sync_name_label = ttk.Label(name_row, textvariable=self.sync_display, style="Panel.TLabel",
                                         anchor="w", justify="left")
        self.sync_name_label.grid(row=0, column=1, sticky="ew")
        attach_tooltip(self.sync_name_label, lambda: self.sync_name.get(), typeface=self.body_font)
        self.edit_name_button = ttk.Button(
            name_row, text=" ", width=0, style="Link.TButton",
            command=lambda: self.show_settings(self.active_project()),
        )
        self.edit_name_button.grid(row=0, column=2, sticky="e", padx=(12, 0))
        ButtonIcon(
            self.edit_name_button, "pencil", size=15, color=ACCENT, font=self.body_font,
            bg=PANEL, hover_bg=TINT, gap=0, padx=4,
        )
        tk.Frame(detail, background="#ece9f4", height=1).grid(row=3, column=0, columnspan=3,
                                                              sticky="ew", pady=(9, 8))
        source_row = tk.Frame(detail, background=PANEL)
        source_row.grid(row=4, column=0, columnspan=3, sticky="ew")
        ttk.Label(source_row, textvariable=self.target_summary, style="CardCaption.TLabel",
                  font=self.small_font).pack(side="left")
        self.source_link = ttk.Button(source_row, text="去设置", width=0, style="Link.TButton",
                                      command=self.open_connection_settings)
        self.source_link.pack(side="left", padx=(14, 0))
        detail.bind("<Configure>", self.resize_detail)

        self.actions = ttk.Frame(layout)
        self.actions.grid(row=5, column=0, sticky="ew", pady=(14, 8))
        self.actions.columnconfigure((0, 1), weight=1, uniform="actions")
        self.upload_button = ttk.Button(
            self.actions, text="上传本地提交", style="Primary.TButton", command=lambda: self.start("upload"),
        )
        self.upload_button.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.pull_button = ttk.Button(
            self.actions, text="拉取远端提交", style="Pull.TButton", command=lambda: self.start("pull"),
        )
        self.pull_button.grid(row=0, column=1, sticky="ew", padx=(10, 0))
        # 按钮图标用矢量叠加，避免位图在 Retina 下被平滑放大而发糊。
        self.upload_icon = ButtonIcon(
            self.upload_button, "cloud", size=22, color="#ffffff", font=self.section_font,
            bg=ACCENT, hover_bg=ACCENT_ACTIVE, direction="up",
        )
        self.pull_icon = ButtonIcon(
            self.pull_button, "cloud", size=22, color=INK, font=self.section_font,
            bg=PANEL, hover_bg="#f5f4fc", direction="down",
        )

        self.hint_row = tk.Frame(layout, background=BACKGROUND)
        self.hint_row.grid(row=6, column=0, sticky="ew", pady=(0, 12))
        vector_icon(self.hint_row, 15, background=BACKGROUND, kind="info", color="#8a85a0").pack(side="left")
        tk.Label(self.hint_row, text="仅上传已提交到 Git 的代码", background=BACKGROUND,
                 foreground=MUTED, font=self.small_font).pack(side="left", padx=(7, 0))

        log_card = RoundedPanel(layout, background=BACKGROUND, fill=PANEL, border=BORDER, padding=16, radius=14)
        log_card.grid(row=7, column=0, sticky="nsew")
        log_panel = log_card.content
        log_panel.columnconfigure(1, weight=1)
        log_panel.rowconfigure(1, weight=1)
        log_head = tk.Frame(log_panel, background=PANEL)
        log_head.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        vector_icon(log_head, 18, background=PANEL, kind="terminal", color=INK).pack(side="left", padx=(0, 8))
        ttk.Label(log_head, text="同步日志", style="Section.TLabel").pack(side="left")
        self.clear_log_button = ttk.Button(log_panel, text="清空日志", style="Quiet.TButton", command=self.clear_log)
        self.clear_log_button.grid(row=0, column=2, sticky="e", pady=(0, 10))
        self.log = tk.Text(
            log_panel, state="disabled", wrap="char", width=1, height=3, padx=2, pady=3,
            borderwidth=0, highlightthickness=1, highlightbackground=PANEL, highlightcolor=ACCENT,
            font=self.body_font, background=PANEL, foreground=INK, takefocus=True, spacing1=5, spacing3=7,
        )
        self.log.grid(row=1, column=0, sticky="nsew", columnspan=3)
        self.log.tag_configure("time", foreground=MUTED, font=self.mono_font)
        self.log.tag_configure("ok", foreground=SUCCESS)
        self.log.tag_configure("error", foreground=ERROR)
        self.log.tag_configure("hint", foreground=MUTED)
        self.log.tag_configure("chip", background=TINT, foreground=ACCENT)
        scroll = AutoScrollbar(log_panel, orient="vertical", style="Log.Vertical.TScrollbar", command=self.log.yview)
        scroll.grid(row=1, column=3, sticky="ns", padx=(6, 0))
        self.log.configure(yscrollcommand=scroll.set)
        self.write_log(reset=True)

    def resize_heading(self, event=None):
        # 长项目名只在展示时省略，避免窄窗口的标题挤占状态胶囊和日志区域。
        width = self.heading.winfo_width()
        available = max(100, width - self.status_block.winfo_reqwidth() - 24)
        self.display_title.set(ellipsize(self.title.get(), self.title_font, available))
        toolbar_width = self.breadcrumb_label.master.winfo_width()
        breadcrumb_width = max(100, toolbar_width - self.refresh_button.winfo_reqwidth()
                               - self.project_button.winfo_reqwidth() - 40)
        crumb = f"项目管理  ›  {self.title.get()}" if self.active_project() else "项目管理"
        self.breadcrumb.set(ellipsize(crumb, self.body_font, breadcrumb_width))
        self.branch_display.set(ellipsize(self.branch, self.body_font, max(120, width - 40)))

    def resize_detail(self, event=None):
        width = self.detail.content.winfo_width()
        if width <= 1:
            return
        wrap = max(150, width // 2 - 130)
        self.repo_display.set(wrap_two_lines(self.repo_path.get(), self.small_font, wrap))
        self.target_display.set(wrap_two_lines(self.target_path.get(), self.small_font, wrap))
        self.sync_display.set(ellipsize(self.sync_name.get(), self.body_font, max(200, width - 160)))

    def open_site(self):
        project = self.active_project()
        if project is None:
            return
        connection = project.connection or self.settings.default
        if connection.site:
            webbrowser.open(connection.site)

    def open_connection_settings(self):
        project = self.active_project()
        self.show_settings(project if project and project.connection else None)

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
        self.project_list.set_rows(rows, self.settings.selected, statuses=self.sync_ok)
        if rows:
            self.list_empty.place_forget()
        else:
            self.list_empty.configure(text="没有匹配的项目。" if self.settings.projects else "点击「添加」选择本地 Git 文件夹。")
            self.list_empty.place(x=10, y=12)

    def refresh_project(self, *, update_status=True):
        project = self.active_project()
        self.branch = ""
        self.title.set((Path(project.path).name or project.name) if project else "选择项目")
        self.resize_heading()
        self.repo_path.set(project.path if project else "")
        self.branch_text.set("")
        self.sync_name.set(project.name if project else "")
        self.target_path.set("")
        self.target_summary.set("")
        self.resize_detail()
        # 上次同步时间只展示本次打开期间真实成功过的记录，不虚构历史。
        if project and project.path in self.last_sync:
            self.last_sync_text.set(f"上次同步 {self.last_sync[project.path]}")
            self.last_sync_label.grid()
        else:
            self.last_sync_label.grid_remove()
        # 未取得分支时直接隐藏标签，避免用占位符冒充仓库信息。
        self.branch_chip.grid_remove()
        self.set_busy(self.busy)
        if project is None:
            self.detail.grid_remove()
            self.actions.grid_remove()
            self.hint_row.grid_remove()
            if update_status:
                self.set_status("添加本地文件夹后即可同步。")
            return
        self.detail.grid()
        self.actions.grid()
        self.hint_row.grid()

        connection = project.connection or self.settings.default
        source = "项目自定义设置" if project.connection else "默认 ZFile 设置"
        account = f"账号 {connection.username}" if connection.username else "账号未设置"
        self.target_path.set(f"{connection.site.rstrip('/')}/{connection.storage}/{connection.folder.lstrip('/')}")
        self.target_summary.set(f"{source}  ·  {account}")
        self.resize_detail()
        try:
            repo, branch = inspect_repository(project.path)
            if repo != Path(project.path):
                raise SyncError("原 Git 仓库已不存在。请核对项目目录，再添加正确的仓库。")
        except (SyncError, OSError, ValueError) as error:
            if update_status:
                self.set_status("当前仓库不可同步", failed=True)
                self.write_log(str(error))
            return
        self.branch = branch
        self.branch_text.set(branch)
        self.branch_chip.grid()
        self.resize_heading()
        self.resize_detail()
        if update_status:
            self.set_status("仓库已就绪")
        self.set_busy(self.busy)

    def set_busy(self, busy):
        self.busy = busy
        if busy:
            self.stop_button.grid()
            self.stop_button.state(("disabled",) if self.stopping else ("!disabled",))
        else:
            self.stop_button.grid_remove()
        can_edit = self.ready and not busy
        for widget in (self.add_button, self.default_button, self.nav_settings, self.project_list, self.search_entry):
            widget.state(("!disabled",) if can_edit else ("disabled",))
        self.project_button.state(("!disabled",) if can_edit and self.active_project() else ("disabled",))
        self.refresh_button.state(("!disabled",) if can_edit and self.active_project() else ("disabled",))
        for widget in (self.edit_name_button, self.source_link):
            widget.state(("!disabled",) if can_edit and self.active_project() else ("disabled",))
        self.site_link.state(("!disabled",) if self.ready and self.active_project() else ("disabled",))
        self.clear_log_button.state(("!disabled",) if not busy else ("disabled",))
        for button in (self.upload_button, self.pull_button):
            button.state(("!disabled",) if can_edit and self.branch else ("disabled",))
        # 禁用时按钮背景变浅灰，图标底色与文字颜色一起切换，避免残留彩色方块。
        if can_edit and self.branch:
            self.upload_icon.set_background(ACCENT, ACCENT_ACTIVE)
            self.pull_icon.set_background(PANEL, "#f5f4fc")
        else:
            self.upload_icon.set_background("#dcd9ea")
            self.pull_icon.set_background("#dcd9ea")
        self.upload_icon.set_color("#ffffff" if can_edit and self.branch else "#9a95ab")
        self.pull_icon.set_color(INK if can_edit and self.branch else "#9a95ab")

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
        if not entries:
            self.log.insert("end", "同步操作开始后，进度会显示在这里。", "hint")
        for timestamp, message, is_error, branch in entries:
            self.log.insert("end", f"{timestamp}   ", "time")
            self.log.insert("end", "✕  " if is_error else "✓  ", "error" if is_error else "ok")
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
        """胶囊只展示短状态，完整进度和错误详情保留在同步日志中。"""
        icon = "✕" if failed else "✓" if completed else "•"
        self.status.set(f"{icon}  {ellipsize(text, self.section_font, 250)}")
        if failed:
            fill, edge, foreground = "#fdecec", "#f3c9c9", ERROR
        elif completed:
            fill, edge, foreground = SUCCESS_FILL, SUCCESS_BORDER, SUCCESS
        else:
            fill, edge, foreground = TINT, TINT, ACCENT
        self.status_pill.set_colors(fill, edge)
        self.status_label.configure(background=fill, foreground=foreground)

    def show_success_notice(self, label, project, branch, elapsed):
        """成功提醒停留三秒，不创建模态窗口、不抢焦点，后续操作可立即继续。"""
        self.dismiss_success_notice()
        notice = RoundedPanel(
            self.root, background=BACKGROUND, fill="#e9f7ef", border="#bce2cd", padding=14,
        )
        tk.Label(
            notice.content, text=f"✓  {label}成功", background="#e9f7ef",
            foreground="#20683f", font=self.section_font, anchor="w",
        ).pack(anchor="w")
        # 浮层只省略展示文本，完整项目和分支继续保留在同步日志中。
        details = [ellipsize(f"项目：{project}", self.body_font, 360),
                   ellipsize(f"分支：{branch}", self.body_font, 360)]
        if elapsed is not None:
            details.append(f"用时：{elapsed:.1f} 秒")
        tk.Label(
            notice.content, text="\n".join(details), background="#e9f7ef",
            foreground="#20683f", font=self.body_font, justify="left", anchor="w",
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
        selected = filedialog.askdirectory(
            parent=self.root, title="添加本地 Git 仓库", initialdir=str(Path.home()), mustexist=True,
        )
        if not selected:
            return
        try:
            repo = find_repository(selected)
        except (SyncError, OSError, ValueError) as error:
            self.set_status("添加项目失败", failed=True)
            self.write_log(str(error))
            return

        projects = self.settings.projects
        stored = next((project for project in projects if Path(project.path) == repo), None)
        if stored is None:
            # 同名目录仍可添加，并用独立同步名称区分它们上传的 bundle。
            base_name = default_project_name(repo)
            names = {project.name.casefold() for project in projects}
            name = base_name
            index = 2
            while name.casefold() in names:
                suffix = f"-{index}"
                name = base_name[:64 - len(suffix)] + suffix
                index += 1
            stored = Project(path=str(repo), name=name)
            projects = [*projects, stored]
        if self.save_project_choice(replace(self.settings, projects=projects, selected=stored.path)):
            self.project_list.focus_set()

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
        panel = ttk.Frame(dialog, padding=(22, 18, 22, 16))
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

    def start(self, action):
        project = self.active_project()
        if self.busy or not self.ready or not project or not self.branch:
            return
        self.dismiss_success_notice()
        connection = project.connection or self.settings.default

        label = "上传" if action == "upload" else "拉取"
        self.stopping = False
        self.closing = False
        self.events = Queue()
        self.operation_started = perf_counter()
        self.set_busy(True)
        self.upload_button.configure(text="正在上传…" if action == "upload" else "上传本地提交")
        self.pull_button.configure(text="正在拉取…" if action == "pull" else "拉取远端提交")
        self.upload_icon.layout()
        self.pull_icon.layout()
        self.set_status(f"正在{label}…")
        self.write_log(f"开始{label}  {project.name} · {self.branch}")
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
                if event == "done":
                    self.last_sync[self.settings.selected] = datetime.now().astimezone().strftime("%H:%M:%S")
                    self.sync_ok[self.settings.selected] = True
                elif event == "error":
                    self.sync_ok[self.settings.selected] = False
                self.refresh_project(update_status=False)
                elapsed = perf_counter() - self.operation_started if self.operation_started is not None else None
                if event == "stopped":
                    result = f"{label}已停止"
                else:
                    result = f"{label}失败" if event == "error" else f"{label}成功"
                if elapsed is not None:
                    result += f" · 用时 {elapsed:.1f} 秒"
                self.write_log(result, failed=event == "error")
                self.set_status(result, failed=event == "error", completed=event == "done")
                if self.worker is not None:
                    self.worker.cleanup()
                    self.worker = None
                self.set_busy(False)
                self.render_project_list()
                self.upload_button.configure(text="↻  重试上传" if event == "error" and label == "上传" else "上传本地提交")
                self.pull_button.configure(text="↻  重试拉取" if event == "error" and label == "拉取" else "拉取远端提交")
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
