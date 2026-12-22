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
from urllib.parse import quote, urlsplit

sys.dont_write_bytecode = True

from bundle_git import SyncError, list_local_branches
from desktop_settings import AppSettings, Connection, CredentialStore, Project, SettingsStore
from desktop_sync import default_project_name, find_repository, inspect_folder, inspect_repository
from desktop_worker import SyncWorker
from sync_bundle import KIND_FOLDER, KIND_GIT
from desktop_widgets import (
    ButtonIcon, CheckItem, IconCanvas, PasswordEntry, PopupPanel, ProjectList, RoundedPanel, ScrollThumb,
    ToggleSwitch, adopt_macos_window_chrome, attach_tooltip, brand_logo, button_style,
    ellipsize, empty_state_icon, entry_style, vector_icon,
)


BACKGROUND = "#f7f8fb"
DIALOG_BG = "#f6f7fa"
FOOTER_BG = "#f3f4f8"
PANEL = "#ffffff"
PANEL_FOOTER = "#faf9fd"
PATH_FILL = "#f8f8fb"
PATH_BORDER = "#eeeef4"
INK = "#1d1b29"
TEXT = "#3a3d4c"
MUTED = "#6f7384"
FAINT = "#989cab"
SIDEBAR = "#f4f1fb"
SIDEBAR_HOVER = "#eae5f6"
SIDEBAR_LINE = "#e5e1ee"
SIDEBAR_DIVIDER = "#e5e1ee"
SIDEBAR_MUTED = "#706b82"
SIDEBAR_ICON = "#8f8aa2"
SEARCH_HINT = "#77718a"
BORDER = "#e6e7ee"
BUTTON_BORDER = "#d9dae3"
INPUT_BORDER = "#d9dae3"
DIVIDER = "#efeff4"
FIELD_FILL = "#fbfafe"
MENU_FIELD = "#ffffff"
MENU_BORDER = "#e4ddf2"
ACCENT = "#6556ee"
ACCENT_ACTIVE = "#5949e5"
TINT = "#eae5f9"
NAV_ACTIVE = "#e7e1f7"
ICON_TILE = "#f0ecfc"
PILL_FILL = "#ffffff"
PILL_BORDER = "#e1dfeb"
GRADIENT = ("#7061f4", "#5949e5")
GRADIENT_HOVER = ("#6152ea", "#4d3ddb")
ERROR = "#c0392f"
ERROR_FILL = "#fdf0ef"
ERROR_BORDER = "#f0cbc7"
SUCCESS = "#12a150"
SUCCESS_FILL = "#f0faf3"
SUCCESS_BORDER = "#d9f0e1"
READY_FILL = "#eaf7f0"
READY_BORDER = "#c9e8d7"
READY_TEXT = "#1f7a4b"
READY_DOT = "#28b471"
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
        self.status_message = ""
        self.banner_message = ""
        self.project_query = tk.StringVar(root)
        self.repo_path = tk.StringVar(root)
        self.repo_prefix = tk.StringVar(root)
        self.repo_leaf = tk.StringVar(root)
        self.repo_title = tk.StringVar(root, "本地仓库")
        self.repo_subtitle = tk.StringVar(root, "Git 工作目录")
        self.meta_summary = tk.StringVar(root)
        self.branch_text = tk.StringVar(root)
        self.branch_display = tk.StringVar(root)
        # 编辑草稿与项目设置分离，只有明确确认后才改变后续使用的同步包名。
        self.editing_name = False
        self.sync_name = tk.StringVar(root)
        self.sync_display = tk.StringVar(root)
        self.target_path = tk.StringVar(root)
        self.target_prefix = tk.StringVar(root)
        self.target_leaf = tk.StringVar(root)
        self.connection_summary = tk.StringVar(root)
        self.hint_text = tk.StringVar(root)
        self.copy_feedback_after = None
        self.branch_menu = None
        self.branch_menu_anchor = None
        self.branch_menu_buttons = []
        self.branch_menu_branches = []
        self.branch_menu_canvas = None
        self.branch_menu_inner = None
        self.branch_menu_search = None
        self.branch_menu_active = 0
        self.branch_menu_root_bounds = None
        self.branch_menu_focus_after = None

        root.title("ZFile 代码同步")
        root.geometry("1180x760")
        root.minsize(960, 700)
        root.configure(background=BACKGROUND)
        self.app_icon = tk.PhotoImage(file=str(Path(__file__).resolve().parent / "assets" / "app-icon.png"))
        # 同时设置运行中的 Dock／任务栏图标，避免 Python 的默认空白图标。
        root.iconphoto(True, self.app_icon)
        # 交通灯只占用侧栏顶部，主区域工具栏与标题栏共享空间。
        self.titlebar_offset = adopt_macos_window_chrome(root, hide_title=True)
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
        root.bind("<Unmap>", self.on_root_configure, add="+")
        root.bind("<Escape>", self.on_root_escape, add="+")
        self.project_query.trace_add("write", lambda *args: (self.render_project_list(), self.update_search_hint()))
        self.set_busy(False)
        root.after_idle(self.restore_settings)

    def configure_styles(self):
        """浅薰衣草侧栏配浅灰内容区与白色卡片，按钮继续使用可键盘操作的 ttk.Button。"""
        style = ttk.Style(self.root)
        style.theme_use("clam")
        self.body_font = font.nametofont("TkDefaultFont")
        self.body_font.configure(size=-13)

        def sized(size, weight="normal"):
            # 字号用像素（负值）：Tk 在 Mac 与 Windows 都以 96 dpi 为基准，确保两端比例一致。
            typeface = self.body_font.copy()
            typeface.configure(size=-size, weight=weight)
            return typeface

        self.title_font = sized(23, "bold")
        self.brand_font = sized(15, "bold")
        self.brand_sub_font = sized(11)
        self.section_font = sized(14, "bold")
        self.dialog_title_font = sized(15, "bold")
        self.log_font = sized(14, "bold")
        self.action_font = sized(14, "bold")
        self.status_font = sized(12, "bold")
        self.tool_font = sized(12, "bold")
        self.pill_font = font.nametofont("TkFixedFont").copy()
        self.pill_font.configure(size=-12, weight="bold")
        self.badge_font = sized(11, "bold")
        self.list_font = sized(12, "bold")
        self.list_item_font = sized(14)
        self.list_active_font = sized(14, "bold")
        self.crumb_font = sized(13)
        self.small_font = sized(12)
        self.fine_font = sized(12)
        self.label_font = sized(12)
        self.field_label_font = sized(13, "bold")
        self.url_font = self.pill_font.copy()
        self.url_font.configure(weight="normal")
        self.url_leaf_font = self.pill_font
        self.footer_font = sized(13, "bold")
        self.menu_caption_font = sized(12, "bold")
        self.nav_font = sized(13, "bold")
        self.nav_active_font = sized(14, "bold")
        self.mono_font = sized(11)

        style.configure(".", font=self.body_font)
        style.configure("TFrame", background=BACKGROUND)
        style.configure("Dialog.TFrame", background=DIALOG_BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("Side.TFrame", background=SIDEBAR)
        style.configure("TLabel", background=BACKGROUND, foreground=INK)
        style.configure("PageTitle.TLabel", background=BACKGROUND, font=self.title_font, foreground=INK)
        style.configure("Side.TLabel", background=SIDEBAR, foreground=INK)
        style.configure("SideCaption.TLabel", background=SIDEBAR, foreground=SIDEBAR_MUTED)
        style.configure("Panel.TLabel", background=PANEL, foreground=INK)
        style.configure("Card.TLabel", background=PANEL, foreground=TEXT, font=self.field_label_font)
        style.configure("Field.TLabel", background=FIELD_FILL, foreground=INK)
        style.configure("CardCaption.TLabel", background=PANEL, foreground=MUTED, font=self.small_font)
        style.configure("Caption.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Section.TLabel", background=PANEL, font=self.section_font, foreground=INK)
        style.configure("Failure.TLabel", foreground=ERROR)
        self.button_images = []
        # 紧凑控件用更矮的圆角底图，最小高度才不会撑大小按钮。
        compact = {"TButton", "Save.TButton", "Ghost.TButton", "Tool.TButton", "Quiet.TButton",
                   "Side.TButton", "Nav.TButton", "Add.TButton", "Branch.TButton",
                   "Field.TButton", "FieldLink.TButton", "Stop.TButton", "BranchRow.TButton",
                   "Link.TButton", "Project.TButton", "SelectedProject.TButton"}
        for name, fill, edge, text_color, hover, backdrop, typeface, disabled, disabled_fg, focus in (
            ("TButton", PANEL, BUTTON_BORDER, TEXT, "#f5f6f9", DIALOG_BG, self.tool_font,
             ("#eeecf5", "#e9e5f0"), "#a6a1b4", ACCENT),
            ("Save.TButton", GRADIENT[0], "#5747de", "#ffffff", GRADIENT_HOVER[0], FOOTER_BG, self.tool_font,
             ("#dcd9ea", "#dcd9ea"), "#9a95ab", ACCENT),
            ("Ghost.TButton", PANEL, BUTTON_BORDER, TEXT, "#f5f6f9", BACKGROUND, self.tool_font,
             ("#f1f2f6", "#e4e5ec"), "#a6a1b4", ACCENT),
            ("Tool.TButton", PANEL, BUTTON_BORDER, TEXT, "#f5f6f9", BACKGROUND, self.tool_font,
             ("#f1f2f6", "#e4e5ec"), "#a6a1b4", ACCENT),
            ("Primary.TButton", GRADIENT[0], "#5747de", "#ffffff", GRADIENT_HOVER[0], BACKGROUND, self.action_font,
             ("#dcd9ea", "#dcd9ea"), "#9a95ab", ACCENT),
            ("Pull.TButton", PANEL, BUTTON_BORDER, INK, "#f5f6f9", BACKGROUND, self.action_font,
             ("#f1f2f6", "#e4e5ec"), "#9a95ab", ACCENT),
            ("Quiet.TButton", "#fafafc", "#ececf2", MUTED, "#f2f2f7", PANEL, self.fine_font,
             ("#fafafc", "#ececf2"), "#a4a7b5", ACCENT),
            ("Link.TButton", PANEL_FOOTER, PANEL_FOOTER, ACCENT_ACTIVE, TINT, PANEL_FOOTER, self.tool_font,
             (PANEL_FOOTER, PANEL_FOOTER), "#b3aec2", ACCENT),
            ("Side.TButton", SIDEBAR, SIDEBAR, TEXT, SIDEBAR_HOVER, SIDEBAR, self.footer_font,
             (SIDEBAR, SIDEBAR), SIDEBAR_MUTED, ACCENT),
            ("Nav.TButton", NAV_ACTIVE, "#dad2f4", "#5646db", "#dfd7f5", SIDEBAR, self.nav_active_font,
             (NAV_ACTIVE, NAV_ACTIVE), SIDEBAR_MUTED, ACCENT),
            ("Add.TButton", PANEL, "#ddd9ea", "#4f4a62", "#f6f5fa", SIDEBAR, self.body_font,
             (PANEL, "#ddd9ea"), SIDEBAR_MUTED, ACCENT),
            ("Project.TButton", SIDEBAR, SIDEBAR, "#4a485a", SIDEBAR_HOVER, SIDEBAR, self.list_item_font,
             (SIDEBAR, SIDEBAR), SIDEBAR_MUTED, ACCENT),
            ("SelectedProject.TButton", PANEL, "#e1dcf0", INK, PANEL, SIDEBAR, self.list_active_font,
             (PANEL, "#e1dcf0"), SIDEBAR_MUTED, "#d4cde8"),
            ("Branch.TButton", PANEL, BUTTON_BORDER, "#2b2938", "#f5f6f9", BACKGROUND, self.nav_font,
             ("#f1f2f6", "#e4e5ec"), "#a6a1b4", ACCENT),
            ("Field.TButton", "#f4f2fa", "#eae6f4", "#5a517e", "#ebe7f6", PANEL, self.label_font,
             ("#f4f2fa", "#eae6f4"), "#b3aec2", ACCENT),
            ("FieldLink.TButton", FIELD_FILL, FIELD_FILL, MUTED, TINT, FIELD_FILL, self.body_font,
             (FIELD_FILL, FIELD_FILL), "#c4bfd0", ACCENT),
            ("Stop.TButton", "#fdecec", "#f0c6c6", ERROR, "#f9dcdc", BACKGROUND, self.tool_font,
             None, "#c9a2a2", "#e08e8e"),
            ("BranchRow.TButton", PANEL, PANEL, INK, TINT, PANEL, self.body_font,
             (PANEL, PANEL), "#b3aec2", ACCENT),
        ):
            is_gradient = name in ("Primary.TButton", "Save.TButton")
            radius_map = {"Add.TButton": 7, "Quiet.TButton": 7, "Ghost.TButton": 8, "Tool.TButton": 8,
                          "Branch.TButton": 8, "TButton": 9, "Save.TButton": 9, "Nav.TButton": 9,
                          "Project.TButton": 10, "SelectedProject.TButton": 10}
            self.button_images.extend(button_style(
                style, self.root, name, fill=fill, border=edge, foreground=text_color,
                hover=hover, canvas_background=backdrop, font=typeface,
                disabled=disabled, disabled_foreground=disabled_fg, focus_border="#302581" if is_gradient else focus,
                gradient=GRADIENT if is_gradient else None,
                hover_gradient=GRADIENT_HOVER if is_gradient else None,
                image_height={"Primary.TButton": 46, "Pull.TButton": 46, "Save.TButton": 36}.get(
                    name, 18 if name in compact else 26),
                radius=radius_map.get(name, 10),
            ))
        # 圆角底图自带 8 像素边框：按钮高度 = 行高 + 16 + 上下内边距。
        frame = 16
        line = self.body_font.metrics("linespace")
        tool_line = self.tool_font.metrics("linespace")
        action_line = self.action_font.metrics("linespace")
        nav_line = self.nav_active_font.metrics("linespace")
        list_line = self.list_item_font.metrics("linespace")
        fine_line = self.fine_font.metrics("linespace")
        style.configure("TButton", padding=(20, max(0, (36 - frame - tool_line) // 2)))
        style.configure("Save.TButton", padding=(22, max(0, (36 - frame - tool_line) // 2)))
        style.configure("Primary.TButton", padding=(14, max(0, (46 - frame - action_line) // 2)))
        style.configure("Pull.TButton", padding=(14, max(0, (46 - frame - action_line) // 2)))
        style.configure("Ghost.TButton", padding=(5, max(0, (32 - frame - tool_line) // 2)))
        style.configure("Tool.TButton", padding=(5, max(0, (32 - frame - tool_line) // 2)))
        style.configure("Stop.TButton", padding=(10, max(0, (32 - frame - tool_line) // 2)))
        style.configure("Quiet.TButton", padding=(3, max(0, (28 - frame - fine_line) // 2)))
        style.configure("Link.TButton", anchor="w", padding=(0, 0))
        style.configure("Nav.TButton", anchor="w", padding=(4, max(0, (38 - frame - nav_line) // 2)))
        style.configure("Side.TButton", anchor="w", padding=(1, 0))
        style.configure("Add.TButton", padding=(0, max(0, (26 - frame - line) // 2)))
        # 分支选择器右侧留出下拉箭头的位置。
        style.configure("Branch.TButton", anchor="w",
                        padding=(4, max(0, (32 - frame - line) // 2), 24, max(0, (32 - frame - line) // 2)))
        style.configure("BranchRow.TButton", anchor="w", padding=(10, 0))
        for name in ("Project.TButton", "SelectedProject.TButton"):
            style.configure(name, anchor="w", padding=(2, max(0, (40 - frame - list_line) // 2)))
        for name, backdrop, fill, edge, text_color, focus, pad, height in (
            ("Search.TEntry", SIDEBAR, PANEL, "#e0dceb", INK, ACCENT, (26, max(0, (34 - line - 14) // 2)), 18),
            ("Field.TEntry", PANEL, PANEL, INPUT_BORDER, INK, ACCENT, (5, 3), 22),
            # 下拉浮层的搜索框自带放大镜，横向留出图标位；聚焦只加深一圈浅紫描边。
            ("Dropdown.TEntry", PANEL, MENU_FIELD, BORDER, INK, ACCENT, (28, 0), 24),
        ):
            self.button_images.extend(entry_style(
                style, self.root, name, background=backdrop, fill=fill, border=edge,
                foreground=text_color, focus_border=focus, image_height=height,
                radius=9 if name != "Dropdown.TEntry" else 10,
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
        sidebar = tk.Frame(self.root, background=SIDEBAR, width=274)
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.grid_propagate(False)
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(3, weight=1)

        top = ttk.Frame(sidebar, style="Side.TFrame", padding=(14, 12 + self.titlebar_offset, 14, 16))
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        brand = tk.Frame(top, background=SIDEBAR)
        brand.grid(row=0, column=0, sticky="ew", padx=5, pady=(0, 14))
        brand_logo(brand, 29, background=SIDEBAR).pack(side="left", padx=(2, 4))
        brand_text = tk.Frame(brand, background=SIDEBAR)
        brand_text.pack(side="left", padx=(10, 0))
        ttk.Label(brand_text, text="ZFile 代码同步", font=self.brand_font, style="Side.TLabel").pack(anchor="w")
        ttk.Label(brand_text, text="多项目 · 双向同步", font=self.brand_sub_font,
                  style="SideCaption.TLabel").pack(anchor="w", pady=(1, 0))
        # 侧栏顶部只保留「项目管理」导航，全局连接设置统一收口到底部入口。
        self.nav_projects = ttk.Button(
            top, text="项目管理", style="Nav.TButton", command=self.focus_project,
        )
        self.nav_projects.grid(row=1, column=0, sticky="ew")
        ButtonIcon(
            self.nav_projects, "folder", size=16, color="#5646db", font=self.nav_active_font,
            bg=NAV_ACTIVE, hover_bg="#dfd7f5", gap=8, padx=12, anchor="w",
        )

        tk.Frame(sidebar, background=SIDEBAR_LINE, height=1).grid(row=1, column=0, sticky="ew", padx=16)
        middle = ttk.Frame(sidebar, style="Side.TFrame", padding=(16, 16, 16, 0))
        middle.grid(row=2, column=0, sticky="ew")
        middle.columnconfigure(0, weight=1)
        project_heading = tk.Frame(middle, background=SIDEBAR)
        project_heading.grid(row=0, column=0, sticky="ew")
        ttk.Label(project_heading, text="项目列表", style="SideCaption.TLabel",
                  font=self.list_font).pack(side="left")
        count = RoundedPanel(project_heading, background=SIDEBAR, fill=NAV_ACTIVE, border=NAV_ACTIVE,
                             padding=(7, 1), radius=9)
        count.pack(side="left", padx=(7, 0))
        tk.Label(count.content, textvariable=self.project_count, background=NAV_ACTIVE, foreground="#5b4db8",
                 font=self.badge_font).pack()
        self.add_button = ttk.Button(
            project_heading, text="", width=0, style="Add.TButton", command=self.add_project,
        )
        self.add_button.place(relx=1, rely=0.5, anchor="e", width=26, height=26)
        project_heading.configure(height=26)
        project_heading.pack_propagate(False)
        ButtonIcon(
            self.add_button, "plus", size=14, color="#4f4a62", font=self.body_font,
            bg=PANEL, hover_bg="#f6f5fa", gap=0, padx=6,
        )
        attach_tooltip(self.add_button, lambda: "添加项目（Git 仓库或普通文件夹）", typeface=self.label_font)

        self.search_entry = ttk.Entry(middle, textvariable=self.project_query, width=1, style="Search.TEntry")
        self.search_entry.grid(row=1, column=0, sticky="ew", pady=(11, 0))
        self.search_entry.bind("<Escape>", lambda event: self.project_query.set(""))
        search_icon = vector_icon(self.search_entry, 14, background=PANEL, kind="search", color=SEARCH_HINT)
        search_icon.place(x=11, rely=0.5, anchor="w")
        search_icon.bind("<Button-1>", lambda event: self.search_entry.focus_set())
        # 占位提示只覆盖显示，不写入搜索变量，避免把提示词当成筛选条件。
        self.search_hint = tk.Label(self.search_entry, text="搜索项目…", background=PANEL,
                                    foreground=SEARCH_HINT, font=self.label_font)
        self.search_hint.place(x=31, rely=0.5, anchor="w")
        self.search_hint.bind("<Button-1>", lambda event: self.search_entry.focus_set())
        self.search_entry.bind("<FocusIn>", lambda event: self.update_search_hint())
        self.search_entry.bind("<FocusOut>", lambda event: self.update_search_hint())

        project_panel = ttk.Frame(sidebar, style="Side.TFrame", padding=(14, 12, 1, 8))
        project_panel.grid(row=3, column=0, sticky="nsew")
        project_panel.columnconfigure(0, weight=1)
        project_panel.rowconfigure(0, weight=1)
        self.project_list = ProjectList(
            project_panel, background=SIDEBAR, color="#8f8aa2", selected_color=ACCENT,
            typeface=self.list_item_font, selected_typeface=self.list_active_font,
            on_select=self.select_project, on_remove=self.remove_project,
            icon_kind="folder", selected_icon_kind=None, selected_fill=PANEL, hover_fill=SIDEBAR_HOVER,
            selected_hover_fill=PANEL, icon_size=15, icon_padx=11, selected_icon_padx=11,
            icon_gap=7, text_reserve=48, row_pady=4,
        )
        self.project_list.grid(row=0, column=0, sticky="nsew")
        self.list_empty = ttk.Label(project_panel, style="SideCaption.TLabel", wraplength=210,
                                    font=self.small_font)

        tk.Frame(sidebar, background=SIDEBAR_LINE, height=1).grid(row=4, column=0, sticky="ew")
        footer = ttk.Frame(sidebar, style="Side.TFrame", padding=(24, 17, 20, 17))
        footer.grid(row=5, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.default_row = tk.Frame(footer, background=SIDEBAR, cursor="hand2")
        self.default_row.grid(row=0, column=0, sticky="ew")
        self.default_tile = RoundedPanel(
            self.default_row, background=SIDEBAR, fill="#ebe5f7", border="#ebe5f7", padding=7, radius=8,
        )
        self.default_tile.pack(side="left")
        gear = vector_icon(self.default_tile.content, 16, background="#ebe5f7", kind="gear", color="#5b4db8")
        gear.pack()
        default_text = tk.Frame(self.default_row, background=SIDEBAR, cursor="hand2")
        default_text.pack(side="left", padx=(6, 0), fill="x", expand=True)
        self.default_button = ttk.Button(
            default_text, text="默认 ZFile 设置", style="Side.TButton",
            command=lambda: self.show_settings(focus_field="connection"),
        )
        self.default_button.pack(anchor="w", fill="x")
        self.default_sub = tk.Label(default_text, text="全局连接 · 所有项目", background=SIDEBAR,
                                    foreground=SIDEBAR_MUTED, font=self.brand_sub_font, anchor="w", cursor="hand2")
        self.default_sub.pack(anchor="w", padx=(7, 0))
        self.footer_chevron = vector_icon(self.default_row, 14, background=SIDEBAR,
                                          kind="chevron-right", color="#9e98b3")
        self.footer_chevron.pack(side="right", padx=(4, 4))
        for widget in (self.default_row, self.default_tile.surface, self.default_tile.content, gear,
                       default_text, self.default_sub, self.footer_chevron):
            widget.bind("<Button-1>", lambda event: self.default_button.invoke())

    def update_search_hint(self):
        if self.project_query.get() or self.root.focus_get() is self.search_entry:
            self.search_hint.place_forget()
        else:
            self.search_hint.place(x=31, rely=0.5, anchor="w")

    def focus_project(self):
        self.project_list.focus_set()

    def build_project_panel(self):
        layout = ttk.Frame(self.root, padding=(32, 12, 32, 26))
        layout.grid(row=0, column=2, sticky="nsew")
        layout.columnconfigure(0, weight=1)
        layout.rowconfigure(7, weight=1)

        toolbar = ttk.Frame(layout)
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.columnconfigure(0, weight=1)
        self.breadcrumb_label = ttk.Label(toolbar, textvariable=self.breadcrumb, foreground=MUTED,
                                          font=self.crumb_font)
        self.breadcrumb_label.grid(row=0, column=0, sticky="w", pady=(2, 0))
        self.refresh_button = ttk.Button(toolbar, text="刷新仓库", style="Ghost.TButton",
                                         command=self.refresh_project)
        self.refresh_button.grid(row=0, column=1, sticky="e", padx=(0, 8))
        ButtonIcon(
            self.refresh_button, "refresh", size=14, color="#5a5d6e", font=self.tool_font,
            bg=PANEL, hover_bg="#f5f6f9", gap=6, padx=10,
        )
        self.project_button = ttk.Button(
            toolbar, text="项目设置", style="Tool.TButton",
            command=lambda: self.show_settings(self.active_project(), focus_field="name"),
        )
        self.project_button.grid(row=0, column=2, sticky="e")
        ButtonIcon(
            self.project_button, "sliders", size=14, color="#5a5d6e", font=self.tool_font,
            bg=PANEL, hover_bg="#f5f6f9", gap=6, padx=10,
        )
        toolbar.bind("<Configure>", self.resize_heading)

        # 标题行整合分支胶囊与状态胶囊，消除孤立的分支行，保持视觉紧凑。
        self.heading = heading = tk.Frame(layout, background=BACKGROUND)
        heading.grid(row=1, column=0, sticky="ew", pady=(21, 0))
        heading.columnconfigure(0, weight=1)
        self.title_label = ttk.Label(heading, textvariable=self.display_title, style="PageTitle.TLabel",
                                     anchor="w")
        self.title_label.grid(row=0, column=0, sticky="w")
        self.heading_tools = tk.Frame(heading, background=BACKGROUND)
        self.heading_tools.bind("<Configure>", self.resize_heading)
        self.heading_tools.grid(row=0, column=1, sticky="e", padx=(14, 0))
        self.stop_button = ttk.Button(self.heading_tools, text="■  停止", style="Stop.TButton",
                                      command=self.stop)
        self.stop_button.pack(side="left", padx=(0, 8))
        self.stop_button.pack_forget()
        self.branch_button = ttk.Button(
            self.heading_tools, textvariable=self.branch_display, width=0,
            style="Branch.TButton", command=self.choose_branch,
        )
        self.branch_button.pack(side="left", padx=(0, 10))
        ButtonIcon(
            self.branch_button, "branch", size=14, color="#6f6690", font=self.nav_font,
            bg=PANEL, hover_bg="#f5f6f9", gap=7, padx=10, anchor="w",
        )
        self.branch_chevron = vector_icon(self.branch_button, 13, background=PANEL,
                                          kind="chevron-down", color="#9699a8")
        self.branch_chevron.place(relx=1, x=-10, rely=0.5, anchor="e")
        self.branch_chevron.bind("<Button-1>", lambda event: self.branch_button.invoke())
        self.branch_button.bind(
            "<Enter>", lambda event: self.branch_chevron.configure(background="#f5f6f9"), add="+",
        )
        self.branch_button.bind(
            "<Leave>", lambda event: self.branch_chevron.configure(background=PANEL), add="+",
        )
        attach_tooltip(self.branch_button, lambda: f"{self.branch_text.get()}\n点击切换本地分支",
                       typeface=self.label_font)
        # 状态胶囊只放短状态，颜色区分就绪、进行中和失败；完整进度保留在同步日志中。
        self.status_pill = RoundedPanel(self.heading_tools, background=BACKGROUND, fill=READY_FILL,
                                        border=READY_BORDER, padding=(11, 5), radius=15)
        self.status_pill.pack(side="left")
        self.pill_row = tk.Frame(self.status_pill.content, background=READY_FILL)
        self.pill_row.pack()
        self.status_dot = IconCanvas(self.pill_row, width=8, height=8, background=READY_FILL,
                                    highlightthickness=0, takefocus=False)
        self.status_dot.pack(side="left", padx=(0, 6))
        self.status_label = tk.Label(self.pill_row, textvariable=self.heading_status_text, background=READY_FILL,
                                     foreground=READY_TEXT, font=self.status_font)
        self.status_label.pack(side="left")
        attach_tooltip(self.status_label, lambda: self.status_message, typeface=self.label_font)
        self.draw_status_dot(READY_DOT)
        self.meta_label = tk.Label(heading, background=BACKGROUND, foreground=MUTED, font=self.small_font,
                                   anchor="w", width=1)
        attach_tooltip(self.meta_label, self.meta_summary.get, typeface=self.label_font)
        self.meta_label.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        heading.bind("<Configure>", self.resize_heading)

        # 双列对称「项目配置」卡：顶部路径对照 + 底部单行同步名称与连接入口。
        self.detail = RoundedPanel(layout, background=BACKGROUND, fill=PANEL, border=BORDER,
                                   padding=(2, 12), radius=14, footer_fill=PANEL_FOOTER)
        self.detail.grid(row=2, column=0, sticky="ew", pady=(19, 0))
        detail = self.detail.content
        detail.columnconfigure(0, weight=1)

        top = tk.Frame(detail, background=PANEL)
        top.grid(row=0, column=0, sticky="ew", padx=22, pady=(7, 18))
        top.columnconfigure(0, weight=1, uniform="endpoints")
        top.columnconfigure(1, minsize=76)
        top.columnconfigure(2, weight=1, uniform="endpoints")

        repo = tk.Frame(top, background=PANEL)
        repo.grid(row=0, column=0, sticky="nsew")
        repo.columnconfigure(0, weight=1)
        repo_head = tk.Frame(repo, background=PANEL)
        repo_head.grid(row=0, column=0, sticky="ew")
        repo_tile = RoundedPanel(repo_head, background=PANEL, fill=ICON_TILE, border=ICON_TILE, padding=8, radius=9)
        repo_tile.pack(side="left")
        vector_icon(repo_tile.content, 17, background=ICON_TILE, kind="folder", color=ACCENT).pack()
        repo_text = tk.Frame(repo_head, background=PANEL)
        repo_text.pack(side="left", padx=(10, 0))
        ttk.Label(repo_text, textvariable=self.repo_title, style="Section.TLabel").pack(anchor="w")
        tk.Label(repo_text, textvariable=self.repo_subtitle, background=PANEL, foreground="#8c90a0",
                 font=self.brand_sub_font).pack(anchor="w", pady=(1, 0))
        self.repo_copy_btn = vector_icon(repo_head, 15, background=PANEL, kind="copy", color="#9396a6")
        self.repo_copy_btn.configure(cursor="hand2")
        self.repo_copy_btn.pack(side="right", padx=(6, 2))
        self.repo_copy_btn.bind("<Button-1>", self.copy_repo_path)
        self.repo_copy_btn.bind("<Enter>", lambda event: self._tint_icon(self.repo_copy_btn, "copy", ACCENT))
        self.repo_copy_btn.bind("<Leave>", lambda event: self._reset_copy_icon())
        attach_tooltip(self.repo_copy_btn, lambda: "复制完整本地路径", typeface=self.label_font)

        self.repo_box = RoundedPanel(repo, background=PANEL, fill=PATH_FILL, border=PATH_BORDER,
                                     padding=(12, 9), radius=9)
        self.repo_box.grid(row=1, column=0, sticky="ew", pady=(9, 0))
        self.repo_prefix_label = tk.Label(self.repo_box.content, textvariable=self.repo_prefix,
                                          background=PATH_FILL, foreground="#797d8e", font=self.url_font, anchor="w")
        self.repo_prefix_label.pack(fill="x")
        self.repo_leaf_label = tk.Label(self.repo_box.content, textvariable=self.repo_leaf,
                                        background=PATH_FILL, foreground="#262436", font=self.url_leaf_font, anchor="w")
        self.repo_leaf_label.pack(fill="x", pady=(2, 0))
        for widget in (self.repo_box, self.repo_box.content, self.repo_prefix_label, self.repo_leaf_label):
            attach_tooltip(widget, self.repo_path.get, typeface=self.label_font)

        link = IconCanvas(top, width=72, height=58, background=PANEL, highlightthickness=0, takefocus=False)
        link.grid(row=0, column=1, sticky="sew")
        self.link_canvas = link
        link.bind("<Configure>", lambda event: self.draw_link(link))

        target = tk.Frame(top, background=PANEL)
        target.grid(row=0, column=2, sticky="nsew")
        target.columnconfigure(0, weight=1)
        target_head = tk.Frame(target, background=PANEL)
        target_head.grid(row=0, column=0, sticky="ew")
        target_tile = RoundedPanel(target_head, background=PANEL, fill=ICON_TILE, border=ICON_TILE, padding=8, radius=9)
        target_tile.pack(side="left")
        vector_icon(target_tile.content, 17, background=ICON_TILE, kind="cloud-outline", color=ACCENT).pack()
        target_text = tk.Frame(target_head, background=PANEL)
        target_text.pack(side="left", padx=(10, 0))
        ttk.Label(target_text, text="ZFile 目录", style="Section.TLabel").pack(anchor="w")
        tk.Label(target_text, text="远端共享存储", background=PANEL, foreground="#8c90a0",
                 font=self.brand_sub_font).pack(anchor="w", pady=(1, 0))
        self.url_open_btn = vector_icon(target_head, 15, background=PANEL, kind="external", color="#9396a6")
        self.url_open_btn.configure(cursor="hand2")
        self.url_open_btn.pack(side="right", padx=(6, 2))
        self.url_open_btn.bind("<Button-1>", self.open_target_url)
        self.url_open_btn.bind("<Enter>", lambda event: self._tint_icon(self.url_open_btn, "external", ACCENT))
        self.url_open_btn.bind("<Leave>", lambda event: self._tint_icon(self.url_open_btn, "external", "#9396a6"))
        attach_tooltip(self.url_open_btn, lambda: "在浏览器中打开 ZFile 目录", typeface=self.label_font)
        for icon, action in ((self.repo_copy_btn, self.copy_repo_path), (self.url_open_btn, self.open_target_url)):
            icon.configure(takefocus=True, highlightthickness=1, highlightbackground=PANEL, highlightcolor=ACCENT)
            icon.bind("<Return>", action)
            icon.bind("<space>", action)

        self.target_box = RoundedPanel(target, background=PANEL, fill=PATH_FILL, border=PATH_BORDER,
                                       padding=(12, 9), radius=9)
        self.target_box.grid(row=1, column=0, sticky="ew", pady=(9, 0))
        self.target_prefix_label = tk.Label(self.target_box.content, textvariable=self.target_prefix,
                                            background=PATH_FILL, foreground="#797d8e", font=self.url_font, anchor="w")
        self.target_prefix_label.pack(fill="x")
        self.target_leaf_label = tk.Label(self.target_box.content, textvariable=self.target_leaf,
                                          background=PATH_FILL, foreground="#262436", font=self.url_leaf_font, anchor="w")
        self.target_leaf_label.pack(fill="x", pady=(2, 0))
        for widget in (self.target_box, self.target_box.content, self.target_prefix_label, self.target_leaf_label):
            attach_tooltip(widget, self.target_path.get, typeface=self.label_font)
        self.target_box.bind("<Configure>", self.fit_target, add="+")
        self.repo_box.bind("<Configure>", self.fit_repo, add="+")

        # 单行浅薰衣草底条：左侧同步名称与编辑入口，右侧连接来源与跳转链接。
        tk.Frame(detail, background=DIVIDER, height=1).grid(row=1, column=0, sticky="ew")
        footer_bar = tk.Frame(detail, background=PANEL_FOOTER)
        footer_bar.grid(row=2, column=0, sticky="ew")
        footer_inner = tk.Frame(footer_bar, background=PANEL_FOOTER)
        footer_inner.pack(fill="x", padx=22, pady=(9, 0))
        footer_inner.columnconfigure(1, weight=1)
        name_caption = tk.Label(footer_inner, text="同步名称", background=PANEL_FOOTER, foreground=MUTED,
                                font=self.label_font)
        name_caption.grid(row=0, column=0, padx=(0, 8))
        # 名称、编辑操作和「去设置」使用同一行高，切换时下方按钮不会上下移动。
        self.name_area = tk.Frame(footer_inner, background=PANEL_FOOTER,
                                  height=max(30, 16 + self.tool_font.metrics("linespace")))
        self.name_area.grid(row=0, column=1, sticky="ew", padx=(0, 10))
        self.name_area.pack_propagate(False)
        self.name_area.bind("<Configure>", self.fit_sync_name)
        self.name_pill = RoundedPanel(self.name_area, background=PANEL_FOOTER, fill=PILL_FILL,
                                      border=PILL_BORDER, padding=(10, 3), radius=6)
        self.name_pill.configure(height=27)
        self.name_pill.pack_propagate(False)
        self.name_pill.pack(side="left")
        self.name_label = tk.Label(self.name_pill.content, textvariable=self.sync_display, background=PILL_FILL,
                                   foreground="#292739", font=self.pill_font, anchor="w", takefocus=True)
        self.name_label.pack(fill="both", expand=True)
        self.name_entry = tk.Entry(self.name_pill.content, textvariable=self.sync_name, font=self.pill_font,
                                   relief="flat", bd=0, highlightthickness=0, background=PILL_FILL,
                                   foreground=INK, insertbackground=ACCENT, width=1)
        self.name_edit = vector_icon(self.name_area, 17, background=PANEL_FOOTER, kind="pencil", color="#8f8aa2")
        self.name_edit.pack(side="left", padx=(10, 0))
        self.name_triggers = (name_caption, self.name_pill.surface, self.name_pill.content, self.name_label,
                              self.name_edit)
        for widget in self.name_triggers:
            widget.bind("<Button-1>", self.edit_sync_name)
        for key in ("<Return>", "<space>", "<F2>"):
            self.name_label.bind(key, self.edit_sync_name)
        self.name_label.bind("<FocusIn>", lambda event: self.name_pill.set_colors(PILL_FILL, ACCENT))
        self.name_label.bind("<FocusOut>", lambda event: self.name_pill.set_colors(
            PILL_FILL, ACCENT if self.editing_name else PILL_BORDER))
        self.name_entry.bind("<Return>", self.save_sync_name)
        self.name_entry.bind("<KP_Enter>", self.save_sync_name)
        attach_tooltip(self.name_label, lambda: self.sync_name.get() + "\n点击编辑同步名称", typeface=self.label_font)
        self.name_edit.bind("<Enter>", lambda event: self._tint_icon(self.name_edit, "pencil", ACCENT))
        self.name_edit.bind("<Leave>", lambda event: self._tint_icon(self.name_edit, "pencil", "#8f8aa2"))
        attach_tooltip(self.name_edit, lambda: "修改同步名称", typeface=self.label_font)
        self.name_actions = tk.Frame(self.name_area, background=PANEL_FOOTER)
        self.name_save = ttk.Button(self.name_actions, text="✓", style="Link.TButton", command=self.save_sync_name)
        self.name_save.pack(side="left")
        self.name_cancel = ttk.Button(self.name_actions, text="×", style="Link.TButton", command=self.finish_name_edit)
        self.name_cancel.pack(side="left")
        attach_tooltip(self.name_save, lambda: "保存同步名称（回车）", typeface=self.label_font)
        attach_tooltip(self.name_cancel, lambda: "取消修改（Esc）", typeface=self.label_font)
        self.name_feedback = tk.Label(footer_inner, background=PANEL_FOOTER, foreground=MUTED, anchor="w",
                                      font=self.small_font, justify="left", wraplength=510)

        self.connection_info = right_meta = tk.Frame(footer_inner, background=PANEL_FOOTER)
        right_meta.grid(row=0, column=2, sticky="e")
        self.connection_label = tk.Label(right_meta, textvariable=self.connection_summary,
                                         background=PANEL_FOOTER, foreground="#727688", font=self.small_font)
        self.connection_label.pack(side="left")
        tk.Frame(right_meta, background="#dedee7", width=1, height=12).pack(side="left", padx=(10, 10))
        link_group = tk.Frame(right_meta, background=PANEL_FOOTER, cursor="hand2")
        link_group.pack(side="left")
        self.settings_link = ttk.Button(link_group, text="去设置", style="Link.TButton",
                                        command=self.open_connection_settings)
        self.settings_link.pack(side="left")
        self.settings_arrow = vector_icon(link_group, 13, background=PANEL_FOOTER, kind="arrow-right", color=ACCENT)
        self.settings_arrow.pack(side="left")
        for widget in (link_group, self.settings_arrow):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda event: self.settings_link.invoke())

        self.actions = ttk.Frame(layout)
        self.actions.grid(row=3, column=0, sticky="ew", pady=(18, 0))
        self.actions.columnconfigure((0, 1), weight=1, uniform="actions")
        self.upload_button = ttk.Button(
            self.actions, text="上传本地提交", style="Primary.TButton", command=lambda: self.start("upload"),
        )
        self.upload_button.grid(row=0, column=0, sticky="ew", padx=(0, 7))
        self.pull_button = ttk.Button(
            self.actions, text="拉取远端提交", style="Pull.TButton", command=lambda: self.start("pull"),
        )
        self.pull_button.grid(row=0, column=1, sticky="ew", padx=(7, 0))
        # 按钮图标用矢量叠加，避免位图在 Retina 下被平滑放大而发糊。
        self.upload_icon = ButtonIcon(
            self.upload_button, "cloud-up", size=18, color="#ffffff", font=self.action_font,
            bg=GRADIENT[0], hover_bg=GRADIENT_HOVER[0], gap=7, offset_y=0,
        )
        self.pull_icon = ButtonIcon(
            self.pull_button, "cloud-down", size=18, color="#4b4860", font=self.action_font,
            bg=PANEL, hover_bg="#f5f6f9", gap=7, offset_y=0,
        )

        self.hint_row = ttk.Frame(layout)
        self.hint_row.grid(row=4, column=0, sticky="ew", pady=(9, 0))
        vector_icon(self.hint_row, 13, background=BACKGROUND, kind="info", color="#8c90a0").pack(side="left")
        ttk.Label(self.hint_row, textvariable=self.hint_text, foreground=MUTED,
                  font=self.label_font).pack(side="left", padx=(6, 0))

        self.banner = RoundedPanel(layout, background=BACKGROUND, fill=SUCCESS_FILL,
                                   border=SUCCESS_BORDER, padding=(14, 10), radius=12)
        self.banner.grid(row=5, column=0, sticky="ew", pady=(12, 0))
        self.banner.grid_remove()
        banner_body = self.banner.content
        banner_body.columnconfigure(0, weight=1)
        self.banner_title = tk.Label(banner_body, anchor="w", font=self.log_font,
                                     background=SUCCESS_FILL, foreground="#137a3d")
        self.banner_title.grid(row=0, column=0, sticky="ew")
        self.banner_caption = tk.Label(banner_body, anchor="w", font=self.small_font, width=1,
                                       background=SUCCESS_FILL, foreground="#4f7f62")
        self.banner_caption.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        attach_tooltip(self.banner_caption, lambda: self.banner_message, typeface=self.label_font)

        log_card = RoundedPanel(layout, background=BACKGROUND, fill=PANEL, border=BORDER, padding=(2, 12), radius=14)
        log_card.grid(row=7, column=0, sticky="nsew", pady=(18, 0))
        log_panel = log_card.content
        log_panel.columnconfigure(0, weight=1)
        log_panel.rowconfigure(2, weight=1)
        log_head = tk.Frame(log_panel, background=PANEL, height=32)
        log_head.grid(row=0, column=0, sticky="ew", padx=20, pady=(0, 11))
        log_head.grid_propagate(False)
        log_head.rowconfigure(0, weight=1)
        log_head.columnconfigure(1, weight=1)
        vector_icon(log_head, 15, background=PANEL, kind="terminal", color="#6b6e7f").grid(row=0, column=0, sticky="w")
        ttk.Label(log_head, text="同步日志", style="Section.TLabel", font=self.log_font).grid(
            row=0, column=1, sticky="w", padx=(8, 0),
        )
        self.clear_log_button = ttk.Button(log_head, text="清空日志", style="Quiet.TButton",
                                           command=self.clear_log)
        self.clear_log_button.grid(row=0, column=2, sticky="e")
        self.clear_log_icon = ButtonIcon(
            self.clear_log_button, "trash", size=13, color="#a4a7b5", font=self.fine_font,
            bg="#fafafc", hover_bg="#f2f2f7", gap=5, padx=8,
        )
        tk.Frame(log_panel, background="#f0f0f5", height=1).grid(row=1, column=0, sticky="ew")

        log_body = tk.Frame(log_panel, background=PANEL)
        log_body.grid(row=2, column=0, sticky="nsew", padx=18, pady=(12, 2))
        log_body.columnconfigure(0, weight=1)
        log_body.rowconfigure(0, weight=1)
        self.log = tk.Text(
            log_body, state="disabled", wrap="char", width=1, height=3, padx=2, pady=3,
            borderwidth=0, highlightthickness=1, highlightbackground=PANEL, highlightcolor=ACCENT,
            font=self.body_font, background=PANEL, foreground=INK, takefocus=True, spacing1=4, spacing3=6,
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
        # 空日志时显示居中的柔和徽章与说明，写入第一条记录后自动收起。
        self.log_empty = tk.Frame(log_body, background=PANEL)
        empty_icon = empty_state_icon(self.log_empty, 44, 44, background=PANEL)
        empty_icon.grid(row=0, column=0, pady=(0, 12))
        tk.Label(self.log_empty, text="暂无同步记录", background=PANEL,
                 foreground="#4f5263", font=self.tool_font).grid(row=1, column=0)
        self.log_empty_sub = tk.Label(
            self.log_empty, text="点击「上传本地提交」或「拉取远端提交」后，进度与结果将显示在这里",
            background=PANEL, foreground=MUTED, font=self.small_font,
        )
        self.log_empty_sub.grid(row=2, column=0, pady=(4, 0))

        def fit_empty_log(event):
            # 小窗口中结果横幅和编辑提示同时出现时，先收起插画和辅助说明。
            if event.height >= 104:
                empty_icon.grid()
            else:
                empty_icon.grid_remove()
            if event.height >= 48:
                self.log_empty_sub.grid()
            else:
                self.log_empty_sub.grid_remove()

        log_body.bind("<Configure>", fit_empty_log)
        self.write_log(reset=True)

    def _tint_icon(self, canvas, kind, color):
        from desktop_widgets import _paint_icon
        if canvas.winfo_exists():
            _paint_icon(canvas, int(canvas.cget("width")), kind, color)

    def _reset_copy_icon(self):
        if self.copy_feedback_after is None:
            self._tint_icon(self.repo_copy_btn, "copy", "#9396a6")

    def copy_repo_path(self, event=None):
        """一键复制完整本地路径到剪贴板，并在图标上短暂打勾提示。"""
        path = self.repo_path.get()
        if not path:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(path)
        self.root.update_idletasks()
        if self.copy_feedback_after is not None:
            self.root.after_cancel(self.copy_feedback_after)
        self._tint_icon(self.repo_copy_btn, "check", SUCCESS)
        self.copy_feedback_after = self.root.after(1500, self._finish_copy_feedback)

    def _finish_copy_feedback(self):
        self.copy_feedback_after = None
        if hasattr(self, "repo_copy_btn") and self.repo_copy_btn.winfo_exists():
            self._tint_icon(self.repo_copy_btn, "copy", "#9396a6")

    def open_target_url(self, event=None):
        """仅在协议为 http/https 时用系统默认浏览器打开远端 ZFile 目录。"""
        project = self.active_project()
        if not self.ready or project is None:
            return
        connection = project.connection or self.settings.default
        site = connection.site.strip().rstrip("/")
        # 共享目录中的空格、# 和 ? 都是文件名内容，不能让浏览器将其解释为锚点或查询。
        path = self.target_path.get().removeprefix(site)
        try:
            parsed = urlsplit(site)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
                raise ValueError
            if not webbrowser.open(site + quote(path)):
                raise webbrowser.Error
        except (ValueError, OSError, webbrowser.Error):
            self.write_log("无法打开 ZFile 目录，请检查站点地址和系统默认浏览器。", failed=True)

    def fit_sync_name(self, event=None):
        """只截短静态标签，给铅笔或确认按钮留出位置，编辑框始终持有完整值。"""
        available = self.name_area.winfo_width()
        if self.editing_name:
            width = available - self.name_actions.winfo_reqwidth() - 4
        else:
            width = min(available - 30, self.pill_font.measure(self.sync_name.get()) + 24)
            self.sync_display.set(ellipsize(self.sync_name.get(), self.pill_font, max(1, width - 24)))
        self.name_pill.configure(width=max(44, width))

    def edit_sync_name(self, event=None):
        """在原位置编辑，不读取凭据，也不打开项目设置。"""
        if self.busy or not self.ready or not self.active_project():
            return
        if not self.editing_name:
            self.close_branch_menu()
            self.editing_name = True
            self.name_label.pack_forget()
            self.name_edit.pack_forget()
            self.name_entry.pack(fill="both", expand=True)
            self.name_actions.pack(side="left", padx=(4, 0))
            self.connection_info.grid_remove()
            self.name_feedback.configure(text="回车保存 · Esc 取消", foreground=MUTED)
            self.name_feedback.grid(row=0, column=2, columnspan=1, sticky="e", pady=0)
            self.fit_sync_name()
            self.name_entry.selection_range(0, "end")
            self.name_entry.icursor("end")
        self.name_entry.focus_set()
        self.name_pill.set_colors(PILL_FILL, ACCENT)
        return "break"

    def show_name_error(self, message):
        """仅在出现错误时扩展底栏，正常编辑期间保持上传和拉取按钮的位置。"""
        self.name_feedback.configure(text=message, foreground=ERROR)
        self.name_feedback.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        self.name_pill.set_colors(PILL_FILL, ERROR)
        self.name_entry.focus_set()

    def save_sync_name(self, event=None):
        """只替换当前项目名称，沿用设置存储的格式、重名和并发写入校验。"""
        project = self.active_project()
        if not self.editing_name or self.busy or project is None:
            return "break"
        name = self.sync_name.get().strip()
        if project.name != name:
            projects = [replace(item, name=name) if item.path == project.path else item
                        for item in self.settings.projects]
            candidate = replace(self.settings, projects=projects)
            try:
                self.settings_store.save(candidate)
            except (SyncError, OSError, ValueError) as error:
                self.show_name_error(str(error))
                return "break"
            self.settings = candidate
            self.render_project_list()
        self.finish_name_edit()
        return "break"

    def finish_name_edit(self, event=None):
        """退出编辑时从已保存的项目恢复显示，失败的草稿不会进入同步任务。"""
        self.editing_name = False
        self.sync_name.set(self.active_project().name)
        self.name_entry.pack_forget()
        self.name_actions.pack_forget()
        self.name_feedback.grid_remove()
        self.connection_info.grid()
        self.name_label.pack(fill="both", expand=True)
        self.name_edit.pack(side="left", padx=(10, 0))
        self.fit_sync_name()
        self.name_label.focus_set()
        self.name_pill.set_colors(PILL_FILL, ACCENT)
        return "break"

    def leave_name_editor(self):
        """切换项目或启动任务前，既不能误用旧包名，也不能因失焦自动保存草稿。"""
        if not self.editing_name:
            return True
        if self.sync_name.get() == self.active_project().name:
            self.finish_name_edit()
            return True
        self.show_name_error("同步名称还未保存。请按回车或点 ✓ 保存，按 Esc 取消。")
        return False

    def draw_status_dot(self, color):
        self.status_dot.delete("all")
        self.status_dot.create_oval(1, 1, 7, 7, fill=color, outline="")

    def draw_link(self, canvas):
        """配置卡中间的连接示意：虚线严格居中对齐两侧路径框中线。"""
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width <= 1 or height <= 1:
            canvas.after_idle(lambda: self.draw_link(canvas))
            return
        center_x, center_y, radius = width / 2, height / 2, 16
        canvas.create_line(0, center_y, width, center_y, fill="#d7d1eb", width=1.4, dash=(3, 4))
        for step, color in enumerate(("#f5f3fc", "#eeebf9")):
            grow = 2 - step
            canvas.create_oval(center_x - radius - grow, center_y - radius - grow + 1,
                               center_x + radius + grow, center_y + radius + grow + 1,
                               fill=color, outline=color)
        canvas.create_oval(center_x - radius, center_y - radius, center_x + radius, center_y + radius,
                           fill=PANEL, outline="#ded8f2", width=1.2)
        if not hasattr(self, "link_swap_icon") or not self.link_swap_icon.winfo_exists():
            self.link_swap_icon = vector_icon(canvas, 14, background=PANEL, kind="swap", color=ACCENT)
        self.link_swap_icon.place(x=center_x - 7, y=center_y - 7)

    def open_connection_settings(self):
        """打开当前生效的连接设置（项目自定义或默认全局），并直接聚焦站点地址。"""
        project = self.active_project()
        if project is not None and project.connection is not None:
            self.show_settings(project, focus_field="connection")
        else:
            self.show_settings(focus_field="connection")

    def _split_local_path(self, path):
        if not path:
            return "", ""
        sep = "\\" if "\\" in path and "/" not in path else "/"
        stripped = path.rstrip("/\\")
        if sep in stripped:
            head, _, tail = stripped.rpartition(sep)
            return f"{head}{sep}", tail
        return "", stripped

    def _split_target_url(self, url):
        if not url:
            return "", ""
        parsed = urlsplit(url)
        if parsed.scheme and parsed.netloc:
            origin = f"{parsed.scheme}://{parsed.netloc}"
            rest = url[len(origin):] or "/"
            return origin, rest
        return self._split_local_path(url)

    def fit_target(self, event=None):
        width = max(80, self.target_box.winfo_width() - 28)
        prefix, leaf = self._split_target_url(self.target_path.get())
        self.target_prefix.set(ellipsize(prefix, self.url_font, width))
        self.target_leaf.set(ellipsize(leaf, self.url_leaf_font, width))

    def fit_repo(self, event=None):
        """路径在目录分隔符处拆成两行，避免把仓库名从单词中间折断。"""
        if event is not None:
            self.link_canvas.configure(height=event.height)
        width = max(80, self.repo_box.winfo_width() - 28)
        prefix, leaf = self._split_local_path(self.repo_path.get())
        self.repo_prefix.set(ellipsize(prefix, self.url_font, width))
        self.repo_leaf.set(ellipsize(leaf, self.url_leaf_font, width))

    def resize_heading(self, event=None):
        # 忙碌时还要容纳停止按钮，优先缩短分支和进度，保留可辨认的项目标题。
        width = self.heading.winfo_width()
        branch_limit = min(200, max(92, width - 510)) if self.busy else 200
        self.branch_display.set(ellipsize(self.branch, self.nav_font, branch_limit))
        self.heading_status_text.set(ellipsize(self.status_message, self.status_font, min(240, max(138, width - 480))))
        tools_width = self.heading_tools.winfo_reqwidth()
        available = max(60, width - tools_width - 20)
        self.display_title.set(ellipsize(self.title.get(), self.title_font, available))
        self.meta_label.configure(text=ellipsize(self.meta_summary.get(), self.small_font, max(60, width - 6)))
        if self.banner_message:
            self.banner_caption.configure(text=ellipsize(self.banner_message, self.small_font, max(60, width - 36)))
        toolbar_width = self.breadcrumb_label.master.winfo_width()
        breadcrumb_width = max(100, toolbar_width - self.refresh_button.winfo_reqwidth()
                               - self.project_button.winfo_reqwidth() - 40)
        crumb = f"项目管理  /  {self.title.get()}" if self.active_project() else "项目管理"
        self.breadcrumb.set(ellipsize(crumb, self.crumb_font, breadcrumb_width))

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
            row_icon = "branch" if project.kind == KIND_GIT else "folder"
            rows.append((name, project.path, row_icon))
        self.project_list.set_rows(rows, self.settings.selected)
        if rows:
            self.list_empty.place_forget()
        else:
            self.list_empty.configure(
                text="没有匹配的项目。" if self.settings.projects else "点击右上角「＋」选择 Git 仓库或普通文件夹。",
            )
            self.list_empty.place(x=8, y=10)

    def refresh_project(self, *, update_status=True):
        if not self.leave_name_editor():
            return
        project = self.active_project()
        self.close_branch_menu()
        self.branch = ""
        self.kind = KIND_GIT
        self.target_ready = False
        self.title.set((Path(project.path).name or project.name) if project else "选择项目")
        self.repo_path.set(project.path if project else "")
        self.repo_title.set("本地仓库")
        self.repo_subtitle.set("Git 工作目录")
        self.meta_summary.set("")
        self.branch_text.set("")
        self.sync_name.set(project.name if project else "")
        self.fit_sync_name()
        self.branch_button.pack_forget()
        self.target_path.set("")
        self.connection_summary.set("")
        self.hint_text.set("仅上传当前分支已提交到 Git 的历史；拉取校验摘要后仅允许快进更新")
        self.hide_banner()
        self.fit_repo()
        self.fit_target()
        self.resize_heading()
        self.set_busy(self.busy)
        if project is None:
            self.detail.grid_remove()
            self.actions.grid_remove()
            self.hint_row.grid_remove()
            self.log_empty_sub.configure(text="点击侧栏的「＋」添加 Git 仓库或普通文件夹")
            if update_status:
                self.set_status("添加本地文件夹后即可同步。")
            # 没有项目时不显示状态胶囊。
            self.status_pill.pack_forget()
            return
        self.detail.grid()
        self.actions.grid()
        self.hint_row.grid()

        connection = project.connection or self.settings.default
        source = "项目自定义设置" if project.connection else "使用默认 ZFile 设置"
        storage = connection.storage.strip("/")
        folder = connection.folder if connection.folder.startswith("/") else "/" + connection.folder
        self.target_path.set(f"{connection.site.strip().rstrip('/')}/{storage}{folder}")
        self.fit_target()
        self.connection_summary.set(source)
        # 元信息只展示真实配置：公共目录没有账号时不补任何内容。
        self.kind = project.kind
        meta_parts = ["Git 仓库", "单分支 bundle 同步"] if self.kind == KIND_GIT else ["普通文件夹", "zip 打包同步"]
        if connection.username:
            meta_parts.append(f"账号 {connection.username}")
        self.meta_summary.set("  ·  ".join(meta_parts))
        self.resize_heading()
        self.log_empty_sub.configure(
            text=f"点击「{self.upload_label()}」或「{self.pull_label()}」后，进度与结果将显示在这里",
        )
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
            self.repo_subtitle.set("普通文件目录")
            self.hint_text.set("直接打包文件夹中的现有文件；拉取时覆盖同名文件并保留其他文件")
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
        if update_status:
            self.set_status("仓库已就绪", completed=True)
        self.branch_button.pack(side="left", before=self.status_pill, padx=(0, 10))
        self.resize_heading()
        self.set_busy(self.busy)

    def _update_clear_log_state(self):
        has_logs = bool(self.project_logs.get(self.settings.selected))
        enabled = has_logs and not self.busy
        self.clear_log_button.state(("!disabled",) if enabled else ("disabled",))
        if hasattr(self, "clear_log_icon"):
            self.clear_log_icon.set_color("#6b6e7f" if enabled else "#a4a7b5")

    def set_busy(self, busy):
        self.busy = busy
        if busy:
            self.close_branch_menu()
            anchor = self.branch_button if self.branch_button.winfo_manager() else self.status_pill
            if anchor.winfo_manager():
                self.stop_button.pack(side="left", before=anchor, padx=(0, 8))
            else:
                self.stop_button.pack(side="left", padx=(0, 8))
            self.stop_button.state(("disabled",) if self.stopping else ("!disabled",))
        else:
            self.stop_button.pack_forget()
        can_edit = self.ready and not busy
        for widget in (self.nav_projects, self.add_button, self.default_button, self.project_list, self.search_entry):
            widget.state(("!disabled",) if can_edit else ("disabled",))
        has_project = self.active_project() is not None
        self.project_button.state(("!disabled",) if can_edit and has_project else ("disabled",))
        self.refresh_button.state(("!disabled",) if can_edit and has_project else ("disabled",))
        self.branch_button.state(("!disabled",) if can_edit and self.branch else ("disabled",))
        self.settings_link.state(("!disabled",) if can_edit else ("disabled",))
        for widget in self.name_triggers:
            widget.configure(cursor="hand2" if can_edit and has_project else "arrow")
        self.name_label.configure(takefocus=can_edit and has_project)
        self.resize_heading()
        self.repo_copy_btn.configure(cursor="hand2" if has_project else "arrow")
        self.url_open_btn.configure(cursor="hand2" if has_project else "arrow")
        self._update_clear_log_state()
        target_ready = can_edit and self.target_ready
        for button in (self.upload_button, self.pull_button):
            button.state(("!disabled",) if target_ready else ("disabled",))
        # 禁用时按钮背景变浅灰，图标底色与文字颜色一起切换，避免残留彩色方块。
        if target_ready:
            self.upload_icon.set_background(GRADIENT, GRADIENT_HOVER)
            self.pull_icon.set_background(PANEL, "#f5f6f9")
        else:
            self.upload_icon.set_background("#dcd9ea")
            self.pull_icon.set_background("#f1f2f6")
        self.upload_icon.set_color("#ffffff" if target_ready else "#9a95ab")
        self.pull_icon.set_color("#4b4860" if target_ready else "#9a95ab")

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
        self._update_clear_log_state()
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
        self.status_message = text
        self.resize_heading()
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
        self.banner_message = caption
        self.banner_caption.configure(background=fill, foreground=caption_color)
        self.resize_heading()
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
        if not self.ready or self.busy or not self.leave_name_editor():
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
        if self.save_project_choice(replace(self.settings, projects=projects, selected=stored.path), reveal=True):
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

    def remove_project(self, path=None, *, parent=None):
        """从项目列表移除项目：只清理本机记录，不删除本地文件夹、凭据或远端同步包。"""
        if not self.ready or self.busy or not self.leave_name_editor():
            return
        path = self.settings.selected if path is None else path
        project = next((item for item in self.settings.projects if item.path == path), None)
        if project is None:
            return
        folder = Path(project.path).name or project.name
        if not self.confirm_remove_project(project, folder, parent=parent):
            return
        remaining = [item for item in self.settings.projects if item.path != project.path]
        selected = self.settings.selected
        if selected == project.path:
            selected = remaining[0].path if remaining else ""
        if not self.save_project_choice(replace(self.settings, projects=remaining, selected=selected)):
            return
        if parent is not None:
            parent.destroy()
            self.root.focus_force()
        # 已移除项目的会话日志不再保留，避免残留在内存中。
        self.project_logs.pop(project.path, None)
        self.set_status(f"已从列表移除「{folder}」，本地文件夹未改动。", completed=True)
        if remaining:
            self.project_list.focus_set()
        else:
            self.add_button.focus_set()

    def confirm_remove_project(self, project, folder, *, parent=None):
        """移除确认框：明确只清列表，本地文件夹、共享目录和已上传的同步包都不受影响。"""
        owner = parent or self.root
        dialog = tk.Toplevel(owner, background=BACKGROUND)
        dialog.title("移除项目")
        dialog.transient(owner)
        dialog.resizable(False, False)
        offset = adopt_macos_window_chrome(dialog)
        panel = ttk.Frame(dialog, padding=(22, 18 + offset, 22, 16))
        panel.grid()
        panel.columnconfigure(0, weight=1)
        ttk.Label(panel, text=f"从项目列表移除「{folder}」？", font=self.section_font,
                  wraplength=460, justify="left").grid(sticky="w")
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
        # 取消或保存失败时仍留在项目设置，保留尚未提交的表单内容。
        if parent is not None and parent.winfo_exists():
            parent.grab_set()
            parent.focus_set()
        return bool(chosen and chosen[0])

    def choose_branch(self, anchor=None):
        """在分支选择器下方展开本地分支下拉列表，点选即由后台进程执行 git checkout。"""
        project = self.active_project()
        if not self.ready or self.busy or not project or not self.branch or not self.leave_name_editor():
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
        menu_padding, row_gap, max_visible = 12, 2, 8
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
        menu_width = inner_width
        text_width = inner_width - 2 * menu_padding - scroll_width - fixed_width

        panel = PopupPanel(self.root, fill=PANEL, border=MENU_BORDER, padding=menu_padding, radius=12)
        panel.bind("<FocusOut>", self.on_branch_focus_out, add="+")
        content = panel.content
        content.columnconfigure(0, weight=1)
        content.rowconfigure(2, weight=1)

        query = tk.StringVar(panel)
        search = ttk.Entry(content, textvariable=query, width=1, style="Dropdown.TEntry")
        search.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        search_icon = vector_icon(search, 15, background=MENU_FIELD, kind="search", color=SEARCH_HINT)
        search_icon.place(x=12, rely=0.5, anchor="w")
        search_icon.bind("<Button-1>", lambda event: search.focus_set())
        # 占位提示只覆盖显示，不写入搜索变量；有焦点也保留，避免展开瞬间是一个空框。
        hint = tk.Label(search, text="搜索分支", background=MENU_FIELD, foreground=SEARCH_HINT,
                        font=self.body_font)
        hint.bind("<Button-1>", lambda event: search.focus_set())

        def update_hint(*args):
            if query.get():
                hint.place_forget()
            else:
                hint.place(x=38, rely=0.5, anchor="w")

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
                    check.bind("<Button-1>", lambda event, row=button: row.invoke())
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
                panel.geometry(f'{menu_width}x{layout["height_for"](rows)}')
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
            return inner_height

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
        # 触发控件位于标题右侧时优先右对齐展开，避免紧贴窗口边缘。
        if ax + aw > root_width * 0.55:
            x = ax + aw - menu_width
        else:
            x = ax
        x = max(12, min(x, root_width - menu_width - 12))
        y = ay + ah + 8
        if y + menu_height > root_height - 12:
            above = ay - menu_height - 8
            y = above if above >= 12 else max(12, root_height - menu_height - 12)
        panel.show(self.root.winfo_rootx() + x, self.root.winfo_rooty() + y, menu_width, menu_height)
        # 无边框浮层使用屏幕坐标，主窗口移动或缩放时都应收起。
        self.branch_menu_root_bounds = (self.root.winfo_x(), self.root.winfo_y(),
                                       self.root.winfo_width(), self.root.winfo_height())
        query.trace_add("write", rebuild)
        update_hint()
        # 无边框窗口不会自动成为键盘目标，展开后明确把输入交给分支搜索。
        search.focus_force()
        self.reveal_branch_row(self.branch_menu_active)

    def close_branch_menu(self):
        """收起分支下拉列表并解除引用；调用方负责把焦点还给触发入口。"""
        if self.branch_menu_focus_after is not None:
            self.root.after_cancel(self.branch_menu_focus_after)
            self.branch_menu_focus_after = None
        menu, self.branch_menu = self.branch_menu, None
        self.branch_menu_anchor = None
        self.branch_menu_buttons = []
        self.branch_menu_branches = []
        self.branch_menu_canvas = None
        self.branch_menu_inner = None
        self.branch_menu_search = None
        self.branch_menu_root_bounds = None
        if menu is not None:
            menu.destroy()

    def on_branch_focus_out(self, event):
        """等内部焦点转移完成后再判断，切换应用或离开浮层时自动关闭。"""
        menu = self.branch_menu
        if menu is None or not self._descends_from(event.widget, menu):
            return
        if self.branch_menu_focus_after is not None:
            self.root.after_cancel(self.branch_menu_focus_after)

        def dismiss_if_outside():
            self.branch_menu_focus_after = None
            if self.branch_menu is menu and not self._descends_from(self.root.focus_get(), menu):
                self.close_branch_menu()

        self.branch_menu_focus_after = self.root.after_idle(dismiss_if_outside)

    def focus_branch_search(self):
        search = self.branch_menu_search
        if search is not None and search.winfo_exists():
            search.focus_set()
        return "break"

    def focus_branch_trigger(self):
        if self.branch_button.winfo_exists() and not self.busy:
            self.branch_button.focus_force()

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
        if event.type == tk.EventType.Unmap:
            self.close_branch_menu()
            return
        # macOS 在回调返回后才更新 winfo 坐标，当前移动位置以事件携带的值为准。
        bounds = (event.x, event.y, event.width, event.height)
        if bounds != self.branch_menu_root_bounds:
            self.close_branch_menu()

    def on_root_escape(self, event):
        if self.branch_menu is not None:
            self.close_branch_menu()
            self.focus_branch_trigger()
            return "break"
        if self.editing_name:
            return self.finish_name_edit()

    def select_project(self, path):
        if not self.ready or self.busy or not self.leave_name_editor():
            return
        if path != self.settings.selected and any(project.path == path for project in self.settings.projects):
            self.save_project_choice(replace(self.settings, selected=path))
            self.project_list.focus_set()

    def save_project_choice(self, candidate, *, reveal=False):
        try:
            self.settings_store.save(candidate)
        except (SyncError, OSError, ValueError) as error:
            self.render_project_list()
            self.set_status("保存项目列表失败", failed=True)
            self.write_log(str(error))
            return False
        self.settings = candidate
        # 仅添加项目时清掉旧筛选，连续切换搜索结果时保留列表位置。
        if self.project_query.get() and (reveal or not candidate.projects):
            self.project_query.set("")
        else:
            self.render_project_list()
        self.write_log()
        self.refresh_project()
        return True

    def show_settings(self, project=None, *, focus_field=None):
        if not self.ready or self.busy or not self.leave_name_editor():
            return
        self.close_branch_menu()
        previous_focus = self.root.focus_get()
        connection = (project.connection if project else None) or self.settings.default
        saved_login, saved_folder = "", ""
        credential_error = ""
        try:
            saved_login, saved_folder = self.credential_store.read(connection)
        except (SyncError, OSError, ValueError) as error:
            credential_error = f"无法读取已保存的密码，请检查系统凭据库或重新输入。{error}"
        dialog_width = 586
        dialog = tk.Toplevel(self.root, background=DIALOG_BG)

        def close_dialog():
            """取消、Esc 和保存后都把键盘交还主窗口，避免关闭弹窗后无焦点。"""
            dialog.destroy()
            self.root.focus_force()
            if previous_focus is not None and previous_focus.winfo_exists():
                previous_focus.focus_set()
            else:
                (self.project_button if project else self.default_button).focus_set()

        dialog.protocol("WM_DELETE_WINDOW", close_dialog)
        dialog.title("项目设置" if project else "默认 ZFile 设置")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.columnconfigure(0, weight=1)
        offset = adopt_macos_window_chrome(dialog, hide_title=True, hide_buttons=True)
        if offset:
            tk.Label(dialog, text=dialog.title(), background=DIALOG_BG, foreground=INK,
                     font=self.field_label_font).place(relx=0.5, y=offset // 2 + 5, anchor="center")
        panel = tk.Frame(dialog, background=DIALOG_BG)
        panel.grid(row=0, column=0, sticky="nsew", pady=(offset + 16, 0))
        panel.columnconfigure(0, weight=1)
        # 仅表单区域随屏幕高度滚动，保存、取消和移除入口始终在底部可见。
        viewport = tk.Canvas(panel, background=DIALOG_BG, highlightthickness=0, takefocus=False,
                             width=dialog_width, height=1, yscrollincrement=10)
        viewport.grid(row=0, column=0, sticky="ew")
        body = tk.Frame(viewport, background=DIALOG_BG)
        viewport.create_window(20, 0, anchor="nw", window=body, width=dialog_width - 40)
        body.columnconfigure(0, weight=1)
        scroll = ScrollThumb(panel, background=DIALOG_BG, thumb="#cbc7d4", active="#a9a4b6",
                             command=viewport.yview, width=7)
        scroll.place(in_=viewport, relx=1, x=-5, rely=0, relheight=1, anchor="ne")
        viewport.configure(yscrollcommand=scroll.set)
        project_name = tk.StringVar(dialog, project.name if project else "")
        inherited = tk.BooleanVar(dialog, bool(project and project.connection is None))
        account_required = tk.BooleanVar(dialog, bool(connection.username))
        clear_folder_password = tk.BooleanVar(dialog)
        account_state_text = tk.StringVar(dialog, "已启用" if account_required.get() else "未启用")
        entries = []
        variables = []
        account_variables = []
        account_entries = []
        cards = []

        def add_card(title, subtitle=""):
            wrapper = RoundedPanel(body, background=DIALOG_BG, fill=PANEL, border=BORDER,
                                   padding=(22, 18), radius=13)
            wrapper.grid(sticky="ew", pady=(0, 14))
            cards.append(wrapper)
            content = wrapper.content
            content.columnconfigure(0, weight=1, uniform="fields")
            content.columnconfigure(1, weight=1, uniform="fields")
            head = tk.Frame(content, background=PANEL)
            head.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
            title_box = tk.Frame(head, background=PANEL)
            title_box.pack(side="left", anchor="w")
            ttk.Label(title_box, text=title, style="Card.TLabel", font=self.dialog_title_font,
                      foreground=INK).pack(anchor="w")
            if subtitle:
                ttk.Label(title_box, text=subtitle, style="CardCaption.TLabel").pack(anchor="w", pady=(2, 0))
            return content, head

        def add_label_row(parent, text, hint="", row=0, column=0, columnspan=1, padx=(0, 0), pady=(0, 3)):
            line = tk.Frame(parent, background=PANEL)
            line.grid(row=row, column=column, columnspan=columnspan, sticky="ew", padx=padx, pady=pady)
            tk.Label(line, text=text, background=PANEL, foreground="#323443", padx=0,
                     font=self.field_label_font).pack(side="left")
            if hint:
                tk.Label(line, text=hint, background=PANEL, foreground=MUTED, padx=0,
                         font=self.brand_sub_font).pack(side="right")

        project_entry = None
        if project:
            content, _ = add_card("项目", "设置同步包名称与连接继承方式")
            add_label_row(content, "同步名称", "两端保持一致", row=1, column=0, columnspan=2)
            project_entry = ttk.Entry(content, textvariable=project_name, width=1, style="Field.TEntry")
            project_entry.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 12))
            inherit_row = tk.Frame(content, background=PANEL)
            inherit_row.grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 2))
            inherit_switch = ToggleSwitch(inherit_row, variable=inherited, background=PANEL,
                                          on_color=ACCENT, width=40, height=22)
            inherit_switch.pack(side="left")
            inherit_label = tk.Label(inherit_row, text="使用默认 ZFile 设置", background=PANEL, foreground=INK,
                                     font=self.body_font, cursor="hand2")
            inherit_label.pack(side="left", padx=(9, 0))
            inherit_label.bind("<Button-1>", lambda event: inherit_switch.invoke())

        content, _ = add_card("连接", "站点地址、存储源与共享目录")
        site_var = tk.StringVar(dialog, connection.site)
        storage_var = tk.StringVar(dialog, connection.storage)
        folder_var = tk.StringVar(dialog, connection.folder)
        folder_password_var = tk.StringVar(dialog, saved_folder)
        variables.extend((site_var, storage_var, folder_var, folder_password_var))
        add_label_row(content, "站点地址", row=1, column=0, columnspan=2)
        site_entry = ttk.Entry(content, textvariable=site_var, width=1, style="Field.TEntry")
        site_entry.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        add_label_row(content, "存储源", row=3, column=0, padx=(0, 6))
        add_label_row(content, "共享目录", row=3, column=1, padx=(6, 0))
        storage_entry = ttk.Entry(content, textvariable=storage_var, width=1, style="Field.TEntry")
        storage_entry.grid(row=4, column=0, sticky="ew", padx=(0, 6), pady=(0, 12))
        folder_entry = ttk.Entry(content, textvariable=folder_var, width=1, style="Field.TEntry")
        folder_entry.grid(row=4, column=1, sticky="ew", padx=(6, 0), pady=(0, 12))
        add_label_row(content, "共享目录密码", "网页文件夹访问密码，留空保留已存密码",
                      row=5, column=0, columnspan=2)
        folder_password_entry = PasswordEntry(
            content, textvariable=folder_password_var, background=PANEL, fill=PANEL,
            border=INPUT_BORDER, focus_border=ACCENT, foreground=INK, typeface=self.body_font,
        )
        folder_password_entry.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        clear_item = CheckItem(
            content, text="清除已保存的共享目录密码", variable=clear_folder_password,
            background=PANEL, typeface=self.label_font, accent=ACCENT, foreground="#505364",
        )
        clear_item.grid(row=7, column=0, columnspan=2, sticky="w")
        entries.extend((site_entry, storage_entry, folder_entry, folder_password_entry))

        content, head = add_card("账号验证", "公共目录可保持关闭；站点要求登录时开启")
        toggle_group = tk.Frame(head, background=PANEL)
        toggle_group.pack(side="right", anchor="center")
        account_hint = tk.Label(toggle_group, textvariable=account_state_text, background=PANEL,
                                foreground="#5a5d6e", font=self.label_font, cursor="hand2")
        account_hint.pack(side="left", padx=(0, 8))
        account_switch = ToggleSwitch(toggle_group, variable=account_required, background=PANEL,
                                      on_color=ACCENT, width=40, height=22)
        account_switch.pack(side="left")
        account_hint.bind("<Button-1>", lambda event: account_switch.invoke())
        account_divider = tk.Frame(content, background="#f0f0f5", height=1)
        account_divider.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        account_panel = tk.Frame(content, background=PANEL)
        account_panel.grid(row=2, column=0, columnspan=2, sticky="ew")
        account_panel.columnconfigure(0, weight=1, uniform="fields")
        account_panel.columnconfigure(1, weight=1, uniform="fields")
        add_label_row(account_panel, "ZFile 账号", row=0, column=0, padx=(0, 6))
        add_label_row(account_panel, "登录密码", "留空保留", row=0, column=1, padx=(6, 0))
        username_var = tk.StringVar(dialog, connection.username)
        password_var = tk.StringVar(dialog, saved_login)
        account_variables.extend((username_var, password_var))
        username_entry = ttk.Entry(account_panel, textvariable=username_var, width=1, style="Field.TEntry")
        username_entry.grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=(0, 2))
        login_entry = PasswordEntry(
            account_panel, textvariable=password_var, background=PANEL, fill=PANEL,
            border=INPUT_BORDER, focus_border=ACCENT, foreground=INK, typeface=self.body_font,
        )
        login_entry.grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=(0, 2))
        account_entries.extend((username_entry, login_entry))

        error_text = tk.StringVar(dialog, credential_error)
        error_panel = RoundedPanel(body, background=DIALOG_BG, fill=ERROR_FILL, border=ERROR_BORDER,
                                   padding=(14, 10), radius=12)
        error_label = tk.Label(error_panel.content, textvariable=error_text, background=ERROR_FILL,
                               foreground=ERROR, font=self.label_font, justify="left", anchor="w",
                               wraplength=516)
        error_label.pack(fill="x")
        error_panel.grid(sticky="ew")

        def sync_error_visibility(*args):
            if error_text.get():
                error_panel.grid()
            else:
                error_panel.grid_remove()

        error_text.trace_add("write", sync_error_visibility)
        sync_error_visibility()

        def resize_dialog():
            dialog.update_idletasks()
            total = body.winfo_reqheight() + 6
            fixed = offset + 16 + footer.winfo_reqheight() + 1
            height = min(total + fixed, dialog.winfo_screenheight() - 100)
            viewport.configure(height=height - fixed, scrollregion=(0, 0, dialog_width, total))
            # 首次居中，后续切换开关时固定左上角，只有超出屏幕才将窗口上移。
            if viewport.winfo_height() > 1:
                x, y = dialog.winfo_x(), dialog.winfo_y()
            else:
                x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog_width) // 2
                y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2
            x = max(0, min(x, dialog.winfo_screenwidth() - dialog_width))
            y = max(36, min(y, dialog.winfo_screenheight() - height - 60))
            dialog.geometry(f"{dialog_width}x{height}+{x}+{y}")
            if error_text.get():
                viewport.yview_moveto(1)

        def reveal_field(event):
            if not self._descends_from(event.widget, body):
                return
            top = event.widget.winfo_rooty() - body.winfo_rooty()
            bottom = top + event.widget.winfo_height()
            start = viewport.canvasy(0)
            if top < start:
                viewport.yview_moveto(max(0, top - 34) / body.winfo_reqheight())
            elif bottom > start + viewport.winfo_height():
                viewport.yview_moveto((bottom + 16 - viewport.winfo_height()) / body.winfo_reqheight())

        def update_connection_fields(*args):
            use_default = inherited.get()
            # 继承时只展示项目卡，避免把只读的默认凭据误认为当前项目可编辑的配置。
            for card in cards[-2:]:
                if use_default:
                    card.grid_remove()
                else:
                    card.grid()
            state = ("disabled",) if use_default else ("!disabled",)
            for entry in entries:
                entry.state(state)
            clear_item.state(state)
            account_switch.state(state)
            account_state_text.set("已启用" if account_required.get() else "未启用")
            if account_required.get():
                account_divider.grid()
                account_panel.grid()
            else:
                account_divider.grid_remove()
                account_panel.grid_remove()
            for entry in account_entries:
                entry.state(state)
            if not use_default and clear_folder_password.get():
                entries[-1].state(("disabled",))
            resize_dialog()

        inherited.trace_add("write", update_connection_fields)
        clear_folder_password.trace_add("write", update_connection_fields)
        account_required.trace_add("write", update_connection_fields)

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
            close_dialog()

        # 独立底栏：左侧为移除入口或钥匙串提示，右侧放比例协调的取消／保存按钮。
        tk.Frame(panel, background=BORDER, height=1).grid(row=1, column=0, sticky="ew")
        footer = tk.Frame(panel, background=FOOTER_BG)
        footer.grid(row=2, column=0, sticky="ew")
        footer_inner = tk.Frame(footer, background=FOOTER_BG)
        footer_inner.pack(fill="x", padx=22, pady=14)
        footer_inner.columnconfigure(0, weight=1)
        if project:
            ttk.Button(footer_inner, text="移除项目", style="Stop.TButton",
                       command=lambda: self.remove_project(project.path, parent=dialog)).grid(
                           row=0, column=0, sticky="w")
        else:
            store_tip = "密码仅保存在本机钥匙串" if sys.platform == "darwin" else "密码仅保存在系统凭据管理器"
            hint_box = tk.Frame(footer_inner, background=FOOTER_BG)
            hint_box.grid(row=0, column=0, sticky="w")
            vector_icon(hint_box, 13, background=FOOTER_BG, kind="lock", color="#858898").pack(side="left")
            tk.Label(hint_box, text=store_tip, background=FOOTER_BG, foreground="#858898",
                     font=self.brand_sub_font).pack(side="left", padx=(6, 0))
        actions = tk.Frame(footer_inner, background=FOOTER_BG)
        actions.grid(row=0, column=1, sticky="e")
        ttk.Button(actions, text="取消", style="TButton", command=close_dialog).pack(
            side="left", padx=(0, 8),
        )
        ttk.Button(actions, text="保存设置", style="Save.TButton", command=accept).pack(side="left")
        dialog.bind("<Escape>", lambda event: close_dialog())
        dialog.bind("<FocusIn>", reveal_field, add="+")
        dialog.bind("<MouseWheel>", lambda event: viewport.yview_scroll(-3 if event.delta > 0 else 3, "units"))
        update_connection_fields()
        dialog.grab_set()
        dialog.update_idletasks()
        if focus_field == "connection" and not inherited.get():
            site_entry.focus_set()
            site_entry.icursor("end")
        elif project_entry is not None:
            project_entry.focus_set()
            project_entry.selection_range(0, "end")
        else:
            site_entry.focus_set()
            site_entry.icursor("end")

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
        if self.busy or not self.ready or not project or not self.target_ready or not self.leave_name_editor():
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
