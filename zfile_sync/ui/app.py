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

from zfile_sync.core.constants import KIND_FOLDER, KIND_GIT
from zfile_sync.core.errors import SyncError
from zfile_sync.core.models import AppSettings, Project
from zfile_sync.core.paths import ASSETS_DIR
from zfile_sync.core.projects import default_project_name
from zfile_sync.infra.credentials import CredentialStore
from zfile_sync.services.protocol import (
    EVENT_DONE, EVENT_ERROR, EVENT_PROGRESS, EVENT_STOPPED, EVENT_STOP_ERROR,
)
from zfile_sync.services.repository import find_repository, inspect_folder, inspect_repository
from zfile_sync.services.settings_store import SettingsStore
from zfile_sync.services.worker_process import SyncWorker
from zfile_sync.ui.branch_menu import BranchMenu
from zfile_sync.ui.canvas import IconCanvas
from zfile_sync.ui.icons import ButtonIcon, brand_logo, vector_icon
from zfile_sync.ui.native import adopt_macos_window_chrome
from zfile_sync.ui.settings_dialog import show_settings
from zfile_sync.ui.theme import (
    ACCENT, ACCENT_ACTIVE, BACKGROUND, BORDER, BUSY_BORDER, BUSY_FILL, BUTTON_BORDER, DIALOG_BG, DIVIDER,
    ERROR, ERROR_BORDER, ERROR_FILL, FIELD_FILL, FOOTER_BG, GRADIENT, GRADIENT_HOVER, ICON_TILE, INK,
    INPUT_BORDER, MENU_FIELD, MUTED, NAV_ACTIVE, PANEL, PANEL_FOOTER, PATH_BORDER, PATH_FILL, PILL_BORDER,
    PILL_FILL, READY_BORDER, READY_DOT, READY_FILL, READY_TEXT, SEARCH_HINT, SIDEBAR, SIDEBAR_DIVIDER,
    SIDEBAR_HOVER, SIDEBAR_LINE, SIDEBAR_MUTED, SUCCESS, SUCCESS_BORDER, SUCCESS_FILL, TEXT, TINT,
)
from zfile_sync.ui.widgets import (
    ProjectList, RoundedPanel, ScrollThumb, attach_tooltip, button_style, ellipsize, empty_state_icon,
    entry_style,
)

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
        # 项目切换时挂起 Configure 重排，并在最后统一收敛布局，避免逐帧抖动。
        self._layout_suspended = False
        # 记录上次渲染的状态胶囊与焦点指示，未变化时跳过重绘。
        self._status_view = None
        self._status_dot_color = None
        self._name_focusable = None
        # 首次真实布局后记录的固定宽度与字体度量偏移，用于切换前预测控件宽度。
        self._metrics = {}
        self.branch_menu = BranchMenu(self)

        root.title("ZFile 代码同步")
        root.geometry("1180x760")
        root.minsize(960, 700)
        root.configure(background=BACKGROUND)
        self.app_icon = tk.PhotoImage(file=str(ASSETS_DIR / "app-icon.png"))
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
        self._bind_fit(toolbar, self.resize_heading)

        # 标题行整合分支胶囊与状态胶囊，消除孤立的分支行，保持视觉紧凑。
        self.heading = heading = tk.Frame(layout, background=BACKGROUND)
        heading.grid(row=1, column=0, sticky="ew", pady=(21, 0))
        heading.columnconfigure(0, weight=1)
        self.title_label = ttk.Label(heading, textvariable=self.display_title, style="PageTitle.TLabel",
                                     anchor="w")
        self.title_label.grid(row=0, column=0, sticky="w")
        self.heading_tools = tk.Frame(heading, background=BACKGROUND)
        self._bind_fit(self.heading_tools, self.resize_heading)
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
        self._bind_fit(heading, self.resize_heading)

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
        self._bind_fit(self.target_box, self.fit_target)
        self._bind_fit(self.repo_box, self.fit_repo)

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
        self._bind_fit(self.name_area, self.fit_sync_name)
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
        from zfile_sync.ui.icons import _paint_icon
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


    def edit_sync_name(self, event=None):
        """在原位置编辑，不读取凭据，也不打开项目设置。"""
        if self.busy or not self.ready or not self.active_project():
            return
        if not self.editing_name:
            self.branch_menu.close()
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
        if color == self._status_dot_color:
            return
        self._status_dot_color = color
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

    def _bind_fit(self, widget, callback):
        """窗口尺寸变化时重排文本；项目切换批量更新期间挂起，避免逐帧跳动。"""
        widget.bind(
            "<Configure>",
            lambda event: self._on_configure_fit(callback, event),
            add="+",
        )

    def _on_configure_fit(self, callback, event):
        if self._layout_suspended:
            return None
        try:
            if not self.root.winfo_exists():
                return None
            self._calibrate_metrics()
        except tk.TclError:
            # 窗口销毁期间仍可能收到已排队的 Configure 事件。
            return None
        return callback(event)

    def _calibrate_metrics(self):
        """首次真实布局后记录各控件的固定宽度与字体度量偏移，之后可直接预测最终宽度。"""
        if self.heading.winfo_width() <= 1:
            return
        metrics = self._metrics
        if "status_offset" not in metrics and self.status_pill.winfo_manager():
            metrics["status_offset"] = (
                self.status_pill.winfo_reqwidth() - self.status_font.measure(self.heading_status_text.get())
            )
        if "stop_width" not in metrics and self.stop_button.winfo_reqwidth() > 1:
            metrics["stop_width"] = self.stop_button.winfo_reqwidth()
        if "branch_offset" not in metrics and self.branch_button.winfo_manager():
            metrics["branch_offset"] = (
                self.branch_button.winfo_reqwidth() - self.nav_font.measure(self.branch_display.get())
            )
        footer = self.connection_info.master
        if "footer_extra" not in metrics and footer.winfo_width() > 1:
            metrics["footer_extra"] = (
                footer.winfo_width() - self.name_area.winfo_width()
                - self.label_font.measure(self.connection_summary.get())
            )

    def _predicted_tools_width(self):
        """预测标题右侧工具区宽度，避免依赖尚未刷新的 winfo_reqwidth。"""
        metrics = self._metrics
        if not metrics or "status_offset" not in metrics:
            return self.heading_tools.winfo_reqwidth()
        width = metrics["status_offset"] + self.status_font.measure(self.heading_status_text.get())
        if self.branch_button.winfo_manager() and "branch_offset" in metrics:
            width += metrics["branch_offset"] + self.nav_font.measure(self.branch_display.get()) + 10
        elif self.branch_button.winfo_manager():
            return self.heading_tools.winfo_reqwidth()
        if self.stop_button.winfo_manager() and "stop_width" in metrics:
            width += metrics["stop_width"] + 8
        return width

    def _predicted_name_area_width(self):
        """预测同步名称可用宽度，避免右侧连接说明变化后按旧宽度截断。"""
        metrics = self._metrics
        if "footer_extra" not in metrics:
            return self.name_area.winfo_width()
        footer = self.connection_info.master
        available = footer.winfo_width() - metrics["footer_extra"] - self.label_font.measure(self.connection_summary.get())
        return max(1, available)

    def _set_text(self, variable, value):
        """只在显示值变化时写入文本变量，避免触发无意义的重新布局。"""
        if variable.get() == value:
            return False
        variable.set(value)
        return True

    def fit_target(self, event=None):
        width = max(80, self.target_box.winfo_width() - 28)
        prefix, leaf = self._split_target_url(self.target_path.get())
        changed = self._set_text(self.target_prefix, ellipsize(prefix, self.url_font, width))
        changed |= self._set_text(self.target_leaf, ellipsize(leaf, self.url_leaf_font, width))
        return changed

    def fit_repo(self, event=None):
        """路径在目录分隔符处拆成两行，避免把仓库名从单词中间折断。"""
        changed = False
        if event is not None and self.link_canvas.winfo_height() != event.height:
            self.link_canvas.configure(height=event.height)
            changed = True
        width = max(80, self.repo_box.winfo_width() - 28)
        prefix, leaf = self._split_local_path(self.repo_path.get())
        changed |= self._set_text(self.repo_prefix, ellipsize(prefix, self.url_font, width))
        changed |= self._set_text(self.repo_leaf, ellipsize(leaf, self.url_leaf_font, width))
        return changed

    def resize_heading(self, event=None):
        # 忙碌时还要容纳停止按钮，优先缩短分支和进度，保留可辨认的项目标题。
        width = self.heading.winfo_width()
        branch_limit = min(200, max(92, width - 510)) if self.busy else 200
        changed = self._set_text(self.branch_display, ellipsize(self.branch, self.nav_font, branch_limit))
        changed |= self._set_text(
            self.heading_status_text,
            ellipsize(self.status_message, self.status_font, min(240, max(138, width - 480))),
        )
        tools_width = self._predicted_tools_width()
        available = max(60, width - tools_width - 20)
        changed |= self._set_text(self.display_title, ellipsize(self.title.get(), self.title_font, available))
        meta = ellipsize(self.meta_summary.get(), self.small_font, max(60, width - 6))
        if self.meta_label.cget("text") != meta:
            self.meta_label.configure(text=meta)
            changed = True
        if self.banner_message:
            caption = ellipsize(self.banner_message, self.small_font, max(60, width - 36))
            if self.banner_caption.cget("text") != caption:
                self.banner_caption.configure(text=caption)
                changed = True
        toolbar_width = self.breadcrumb_label.master.winfo_width()
        breadcrumb_width = max(100, toolbar_width - self.refresh_button.winfo_reqwidth()
                               - self.project_button.winfo_reqwidth() - 40)
        crumb = f"项目管理  /  {self.title.get()}" if self.active_project() else "项目管理"
        changed |= self._set_text(self.breadcrumb, ellipsize(crumb, self.crumb_font, breadcrumb_width))
        return changed

    def fit_sync_name(self, event=None):
        """只截短静态标签，给铅笔或确认按钮留出位置，编辑框始终持有完整值。"""
        available = self._predicted_name_area_width()
        if self.editing_name:
            width = available - self.name_actions.winfo_reqwidth() - 4
            changed = False
        else:
            width = min(available - 30, self.pill_font.measure(self.sync_name.get()) + 24)
            changed = self._set_text(
                self.sync_display, ellipsize(self.sync_name.get(), self.pill_font, max(1, width - 24)),
            )
        width = max(44, width)
        if int(float(self.name_pill.cget("width"))) != width:
            self.name_pill.configure(width=width)
            changed = True
        return changed

    def _finish_project_layout(self):
        """按预测宽度写入最终文本后同步布局一次，让切换只占一帧；未校准时用真实宽度再校准。"""
        self.relayout_panels()
        self.root.update_idletasks()
        self._calibrate_metrics()
        if self.relayout_panels():
            self.root.update_idletasks()

    def relayout_panels(self):
        """统一重排标题区、路径与同步名称；返回是否仍有改动需要再次校准。"""
        changed = self.resize_heading()
        changed |= self.fit_repo()
        changed |= self.fit_target()
        changed |= self.fit_sync_name()
        # 中间连接示意的高度跟随本地路径框，避免只依赖 Configure 回调同步。
        if self.link_canvas.winfo_height() != self.repo_box.winfo_height():
            self.link_canvas.configure(height=self.repo_box.winfo_height())
            changed = True
        return changed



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
        self.branch_menu.close()

        # 先完成需要读取目录和 Git 状态的判断，再一次性写入界面。
        kind = project.kind if project else KIND_GIT
        connection = (project.connection or self.settings.default) if project else None
        branch, ready, failure = "", False, ""
        if project is not None:
            if kind == KIND_FOLDER:
                try:
                    inspect_folder(project.path)
                    ready = True
                except (SyncError, OSError, ValueError) as error:
                    failure = str(error)
            else:
                try:
                    repo, branch = inspect_repository(project.path)
                    if repo != Path(project.path):
                        raise SyncError("原 Git 仓库已不存在。请核对项目目录，再添加正确的仓库。")
                    ready = True
                except (SyncError, OSError, ValueError) as error:
                    failure = str(error)

        # 批量写入期间挂起 Configure 重排，结束后同步校准到固定点，避免逐帧跳动。
        self._layout_suspended = True
        try:
            self.branch = branch
            self.kind = kind
            self.target_ready = ready
            self._set_text(self.title, (Path(project.path).name or project.name) if project else "选择项目")
            self._set_text(self.repo_path, project.path if project else "")
            self._set_text(self.repo_title, "本地仓库")
            self._set_text(self.repo_subtitle, "Git 工作目录")
            self._set_text(self.meta_summary, "")
            self._set_text(self.branch_text, branch)
            self._set_text(self.sync_name, project.name if project else "")
            self._set_text(self.target_path, "")
            self._set_text(self.connection_summary, "")
            self._set_text(self.hint_text, "仅上传当前分支已提交到 Git 的历史；拉取校验摘要后仅允许快进更新")
            self.hide_banner()
            if project is None:
                for widget in (self.detail, self.actions, self.hint_row):
                    if widget.winfo_manager():
                        widget.grid_remove()
                if self.branch_button.winfo_manager():
                    self.branch_button.pack_forget()
                empty_hint = "点击侧栏的「＋」添加 Git 仓库或普通文件夹"
                if self.log_empty_sub.cget("text") != empty_hint:
                    self.log_empty_sub.configure(text=empty_hint)
                self.set_busy(self.busy)
                if update_status:
                    self.set_status("添加本地文件夹后即可同步。")
                # 没有项目时不显示状态胶囊。
                self.status_pill.pack_forget()
                self._finish_project_layout()
                return
            for widget in (self.detail, self.actions, self.hint_row):
                if not widget.winfo_manager():
                    widget.grid()
            source = "项目自定义设置" if project.connection else "使用默认 ZFile 设置"
            storage = connection.storage.strip("/")
            folder = connection.folder if connection.folder.startswith("/") else "/" + connection.folder
            self._set_text(self.target_path, f"{connection.site.strip().rstrip('/')}/{storage}{folder}")
            self._set_text(self.connection_summary, source)
            # 元信息只展示真实配置：公共目录没有账号时不补任何内容。
            meta_parts = ["Git 仓库", "单分支 bundle 同步"] if kind == KIND_GIT else ["普通文件夹", "zip 打包同步"]
            if connection.username:
                meta_parts.append(f"账号 {connection.username}")
            self._set_text(self.meta_summary, "  ·  ".join(meta_parts))
            empty_hint = f"点击「{self.upload_label()}」或「{self.pull_label()}」后，进度与结果将显示在这里"
            if self.log_empty_sub.cget("text") != empty_hint:
                self.log_empty_sub.configure(text=empty_hint)
            refresh_text = "刷新仓库" if kind == KIND_GIT else "刷新文件夹"
            if self.refresh_button.cget("text") != refresh_text:
                self.refresh_button.configure(text=refresh_text)
            if not self.busy:
                if self.upload_button.cget("text") != self.upload_label():
                    self.upload_button.configure(text=self.upload_label())
                    self.upload_icon.layout()
                if self.pull_button.cget("text") != self.pull_label():
                    self.pull_button.configure(text=self.pull_label())
                    self.pull_icon.layout()
            if kind == KIND_FOLDER:
                # 文件夹项目没有分支，配置卡改为显示文件夹标题和就绪标记。
                self._set_text(self.repo_title, "本地文件夹")
                self._set_text(self.repo_subtitle, "普通文件目录")
                self._set_text(self.hint_text, "直接打包文件夹中的现有文件；拉取时覆盖同名文件并保留其他文件")
            if failure:
                status = "当前文件夹不可同步" if kind == KIND_FOLDER else "当前仓库不可同步"
                if update_status:
                    self.set_status(status, failed=True)
                    self.write_log(failure)
            elif kind == KIND_FOLDER:
                if update_status:
                    self.set_status("文件夹已就绪", completed=True)
            elif update_status:
                self.set_status("仓库已就绪", completed=True)
            # 状态胶囊先就位后再插入分支按钮，空配置首次添加项目时次序也正确。
            show_branch = kind == KIND_GIT and ready
            if show_branch:
                if not self.branch_button.winfo_manager():
                    if self.status_pill.winfo_manager():
                        self.branch_button.pack(side="left", before=self.status_pill, padx=(0, 10))
                    else:
                        self.branch_button.pack(side="left", padx=(0, 10))
            elif self.branch_button.winfo_manager():
                self.branch_button.pack_forget()
            self.set_busy(self.busy)
            self._finish_project_layout()
        finally:
            self._layout_suspended = False

    def _set_enabled(self, widget, enabled):
        """只在禁用状态确实变化时切换，避免重复刷新触发整块重绘。"""
        if widget.instate(["disabled"]) != (not enabled):
            widget.state(("!disabled",) if enabled else ("disabled",))

    def _update_clear_log_state(self):
        has_logs = bool(self.project_logs.get(self.settings.selected))
        enabled = has_logs and not self.busy
        self._set_enabled(self.clear_log_button, enabled)
        if hasattr(self, "clear_log_icon"):
            self.clear_log_icon.set_color("#6b6e7f" if enabled else "#a4a7b5")

    def set_busy(self, busy):
        self.busy = busy
        if busy:
            self.branch_menu.close()
            anchor = self.branch_button if self.branch_button.winfo_manager() else self.status_pill
            if not self.stop_button.winfo_manager():
                if anchor.winfo_manager():
                    self.stop_button.pack(side="left", before=anchor, padx=(0, 8))
                else:
                    self.stop_button.pack(side="left", padx=(0, 8))
            self._set_enabled(self.stop_button, not self.stopping)
        elif self.stop_button.winfo_manager():
            self.stop_button.pack_forget()
        can_edit = self.ready and not busy
        self._set_enabled(self.nav_projects, can_edit)
        self._set_enabled(self.add_button, can_edit)
        self._set_enabled(self.default_button, can_edit)
        self._set_enabled(self.search_entry, can_edit)
        self.project_list.state(("!disabled",) if can_edit else ("disabled",))
        has_project = self.active_project() is not None
        self._set_enabled(self.project_button, can_edit and has_project)
        self._set_enabled(self.refresh_button, can_edit and has_project)
        self._set_enabled(self.branch_button, can_edit and bool(self.branch))
        self._set_enabled(self.settings_link, can_edit)
        cursor = "hand2" if can_edit and has_project else "arrow"
        for widget in self.name_triggers:
            if widget.cget("cursor") != cursor:
                widget.configure(cursor=cursor)
        focusable = can_edit and has_project
        if self._name_focusable != focusable:
            self._name_focusable = focusable
            self.name_label.configure(takefocus=focusable)
        self.resize_heading()
        icon_cursor = "hand2" if has_project else "arrow"
        if self.repo_copy_btn.cget("cursor") != icon_cursor:
            self.repo_copy_btn.configure(cursor=icon_cursor)
            self.url_open_btn.configure(cursor=icon_cursor)
        self._update_clear_log_state()
        target_ready = can_edit and self.target_ready
        self._set_enabled(self.upload_button, target_ready)
        self._set_enabled(self.pull_button, target_ready)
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
        render = (key, tuple(entries))
        if not reset and render == getattr(self, "_log_render", None):
            return
        self._log_render = render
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
        view = (text, failed, completed)
        # 同步完成后刷新同一状态时跳过重绘，避免切换后再次触发局部重排。
        if view == self._status_view and self.status_pill.winfo_manager():
            return
        self._status_view = view
        self.resize_heading()
        self.status_pill.set_colors(fill, border)
        self.pill_row.configure(background=fill)
        self.status_label.configure(background=fill, foreground=foreground)
        self.status_dot.configure(background=fill)
        self.draw_status_dot(dot)
        if not self.status_pill.winfo_manager():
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
        if hasattr(self, "banner") and self.banner.winfo_manager():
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
        self.branch_menu.choose(anchor)

    def focus_branch_trigger(self):
        if self.branch_button.winfo_exists() and not self.busy:
            self.branch_button.focus_force()

    def on_root_click(self, event):
        self.branch_menu.on_root_click(event)

    def on_root_configure(self, event):
        self.branch_menu.on_root_configure(event)

    def on_root_escape(self, event):
        if self.branch_menu.is_open:
            self.branch_menu.dismiss()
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
        show_settings(self, project, focus_field=focus_field)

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
            self.events.put((EVENT_ERROR, "无法启动同步进程，请点击重试。"))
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
            self.events.put((EVENT_ERROR, "无法启动同步进程，请点击重试。"))
        self.root.after(100, self.poll_results, label)

    def stop(self):
        """点击后立即终止同步，并忽略取消期间到达的旧进度和完成事件。"""
        if not self.busy or self.stopping:
            return
        self.stopping = True
        self._set_enabled(self.stop_button, False)
        self.set_status("正在停止…")
        if self.worker is not None:
            self.worker.stop()
        else:
            self.events.put((EVENT_STOPPED, ""))

    def poll_results(self, label):
        try:
            while True:
                event, message = self.events.get_nowait()
                if event == EVENT_STOP_ERROR:
                    self.stopping = False
                    self.closing = False
                    self.stop_button.state(("!disabled",))
                    self.write_log(message, failed=True)
                    self.set_status(message, failed=True)
                    continue
                if self.stopping and event != EVENT_STOPPED:
                    continue
                if event == EVENT_PROGRESS:
                    self.write_log(message)
                    self.set_status(message)
                    continue
                if event == EVENT_ERROR:
                    self.write_log(message, failed=True)
                # 刷新会重新读取外部 Git 状态，成功提醒保留本次任务实际操作的项目与分支。
                project = self.active_project()
                completed_project = project.name if project else "当前项目"
                completed_branch = self.branch
                completed_kind = self.kind
                self.refresh_project()
                if label == "切换分支" and event == EVENT_DONE:
                    # 切换成功后刷新得到的是新分支，提醒与横幅按新分支展示。
                    completed_branch = self.branch
                elapsed = perf_counter() - self.operation_started if self.operation_started is not None else None
                if event == EVENT_STOPPED:
                    result = f"{label}已停止"
                else:
                    result = f"{label}失败" if event == EVENT_ERROR else f"{label}成功"
                if elapsed is not None:
                    result += f" · 用时 {elapsed:.1f} 秒"
                self.write_log(result, failed=event == EVENT_ERROR)
                if event == EVENT_DONE:
                    if label == "切换分支":
                        caption = f"已执行 git checkout {completed_branch}；上传和拉取使用这个分支。"
                    elif completed_kind == KIND_FOLDER:
                        caption = "已按远端覆盖同名文件；本地其他文件保留。"
                    else:
                        caption = "上传仅包含已提交代码；两端使用相同的同步名称和分支。"
                    self.show_result_banner("success", result, caption)
                elif event == EVENT_ERROR:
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
                    text="重试上传" if event == EVENT_ERROR and label == "上传" else self.upload_label(),
                )
                self.pull_button.configure(
                    text="重试拉取" if event == EVENT_ERROR and label == "拉取" else self.pull_label(),
                )
                self.upload_icon.layout()
                self.pull_icon.layout()
                if self.closing:
                    self.root.destroy()
                elif event == EVENT_DONE:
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
