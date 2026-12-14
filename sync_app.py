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

from bundle_git import SyncError
from desktop_settings import AppSettings, Connection, CredentialStore, Project, SettingsStore
from desktop_sync import default_project_name, find_repository, inspect_repository
from desktop_worker import SyncWorker
from desktop_widgets import (
    AutoScrollbar, PasswordEntry, ProjectList, RoundedPanel,
    button_style, ellipsize, entry_style, folder_image,
)


BACKGROUND = "#f5f7fc"
PANEL = "#ffffff"
INK = "#182944"
MUTED = "#53647e"
SIDEBAR = "#e9f0fb"
BORDER = "#d7deeb"
ACCENT = "#2165e9"
ACCENT_ACTIVE = "#1954cc"
ERROR = "#a22d3c"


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
        self.operation_started = None
        self.success_notice = None
        self.success_notice_after = None
        self.title = tk.StringVar(root, "选择项目")
        self.display_title = tk.StringVar(root, "选择项目")
        self.breadcrumb = tk.StringVar(root, "项目管理")
        self.project_count = tk.StringVar(root, "项目列表")
        self.project_query = tk.StringVar(root)
        self.repo_path = tk.StringVar(root)
        self.branch_text = tk.StringVar(root)
        self.sync_name = tk.StringVar(root)
        self.target_path = tk.StringVar(root)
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
        self.project_query.trace_add("write", lambda *args: self.render_project_list())
        self.set_busy(False)
        root.after_idle(self.restore_settings)

    def configure_styles(self):
        """所有桌面控件共用浅蓝配色；按钮仍使用可键盘操作的 ttk.Button。"""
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
        self.title_font.configure(size=24, weight="bold")
        self.section_font = self.body_font.copy()
        self.section_font.configure(size=13, weight="bold")
        self.small_font = self.body_font.copy()
        self.small_font.configure(size=10)
        self.brand_font = self.body_font.copy()
        self.brand_font.configure(size=15, weight="bold")

        style.configure(".", font=self.body_font)
        style.configure("TFrame", background=BACKGROUND)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("Side.TFrame", background=SIDEBAR)
        style.configure("TLabel", background=BACKGROUND, foreground=INK)
        style.configure("Title.TLabel", font=self.title_font)
        style.configure("Side.TLabel", background=SIDEBAR, foreground=INK)
        style.configure("SideCaption.TLabel", background=SIDEBAR, foreground=MUTED, font=self.small_font)
        style.configure("Panel.TLabel", background=PANEL)
        style.configure("Caption.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Section.TLabel", background=PANEL, font=self.section_font)
        style.configure("Failure.TLabel", foreground=ERROR)
        style.configure("TCheckbutton", background=BACKGROUND, foreground=INK)
        style.configure("TEntry", foreground=INK, fieldbackground=PANEL, bordercolor=BORDER, padding=(9, 5))
        style.map("TEntry", bordercolor=[("focus", ACCENT)], fieldbackground=[("readonly", "#fafbfe")])
        style.layout("Slim.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
            "sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})],
        })])
        style.configure("Slim.Vertical.TScrollbar", background="#b9c8df", troughcolor=SIDEBAR,
                        bordercolor=SIDEBAR, lightcolor="#b9c8df", darkcolor="#b9c8df",
                        borderwidth=0, arrowsize=8, width=8)
        style.map("Slim.Vertical.TScrollbar", background=[("active", "#7e97bd")])
        self.button_images = []
        for name, fill, edge, text_color, hover, backdrop, typeface in (
            ("TButton", PANEL, BORDER, INK, "#edf3ff", BACKGROUND, self.body_font),
            ("Primary.TButton", ACCENT, ACCENT, "#ffffff", ACCENT_ACTIVE, BACKGROUND, self.section_font),
            ("Pull.TButton", PANEL, "#a6bce4", "#1c50a2", "#edf3ff", BACKGROUND, self.section_font),
            ("Side.TButton", "#f7faff", "#c9d7ed", INK, "#dde9fc", SIDEBAR, self.body_font),
            ("Nav.TButton", ACCENT, ACCENT, "#ffffff", ACCENT_ACTIVE, SIDEBAR, self.section_font),
            ("Add.TButton", ACCENT, ACCENT, "#ffffff", ACCENT_ACTIVE, SIDEBAR, self.body_font),
            ("Project.TButton", SIDEBAR, SIDEBAR, INK, "#dce7f8", SIDEBAR, self.body_font),
            ("SelectedProject.TButton", PANEL, "#d2ddef", "#174fbd", "#f5f8ff", SIDEBAR, self.body_font),
            ("Quiet.TButton", PANEL, BORDER, MUTED, "#edf3ff", PANEL, self.small_font),
            ("Stop.TButton", "#fceef0", "#e1aeb7", ERROR, "#f8dde2", "#eaf1ff", self.body_font),
        ):
            self.button_images.extend(button_style(
                style, self.root, name, fill=fill, border=edge, foreground=text_color,
                hover=hover, canvas_background=backdrop, font=typeface,
            ))
        style.configure("Primary.TButton", padding=(14, 6))
        style.configure("Pull.TButton", padding=(14, 6))
        style.configure("Quiet.TButton", padding=(8, 0))
        style.configure("Add.TButton", padding=(3, 0))
        for name in ("Project.TButton", "SelectedProject.TButton"):
            style.configure(name, anchor="w", padding=(4, 5))
        for name, backdrop, fill in (("TEntry", BACKGROUND, PANEL),
                                      ("Field.TEntry", PANEL, "#fafbfe"), ("Search.TEntry", SIDEBAR, PANEL)):
            self.button_images.extend(entry_style(
                style, self.root, name, background=backdrop, fill=fill, border=BORDER, foreground=INK,
            ))
        self.folder_icon = folder_image(self.root, 21)
        self.hero_icon = folder_image(self.root, 48, color="#f4ce76", edge="#d4aa4e")

    def build(self):
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)
        self.build_sidebar()
        self.build_project_panel()

    def build_sidebar(self):
        sidebar = ttk.Frame(self.root, style="Side.TFrame", padding=(18, 24), width=254)
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.grid_propagate(False)
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(5, weight=1)
        brand = ttk.Frame(sidebar, style="Side.TFrame")
        brand.grid(row=0, column=0, sticky="ew", pady=(0, 26))
        badge = RoundedPanel(brand, background=SIDEBAR, fill=ACCENT, border=ACCENT, padding=7, radius=10)
        badge.grid(row=0, column=0, rowspan=2, padx=(0, 10))
        tk.Label(badge.content, text="</>", font=("Avenir Next", 18, "bold"), foreground=PANEL,
                 background=ACCENT).pack()
        ttk.Label(brand, text="ZFile 代码同步", font=self.brand_font, style="Side.TLabel").grid(
            row=0, column=1, sticky="w",
        )
        ttk.Label(brand, text="多项目 · 双向同步", style="SideCaption.TLabel").grid(row=1, column=1, sticky="w")
        ttk.Button(sidebar, text="⌂  项目管理", style="Nav.TButton", command=self.focus_project).grid(
            row=1, column=0, sticky="ew", pady=(0, 8),
        )
        ttk.Separator(sidebar).grid(row=2, column=0, sticky="ew", pady=(15, 19))
        project_heading = ttk.Frame(sidebar, style="Side.TFrame")
        project_heading.grid(row=3, column=0, sticky="ew", pady=(0, 12))
        project_heading.columnconfigure(0, weight=1)
        ttk.Label(project_heading, textvariable=self.project_count, style="Side.TLabel", font=self.section_font).grid(
            row=0, column=0, sticky="w",
        )
        # 按实际文字宽度布局，避免 Windows 中文和全角加号超出固定的英文字符宽度。
        self.add_button = ttk.Button(
            project_heading, text="＋ 添加", width=0, style="Add.TButton", command=self.add_project,
        )
        self.add_button.grid(row=0, column=1, sticky="e")
        search = ttk.Frame(sidebar, style="Side.TFrame")
        search.grid(row=4, column=0, sticky="ew", pady=(0, 13))
        search.columnconfigure(0, weight=1)
        ttk.Label(search, text="搜索项目", style="SideCaption.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.search_entry = ttk.Entry(search, textvariable=self.project_query, width=1, style="Search.TEntry")
        self.search_entry.grid(row=1, column=0, sticky="ew")
        self.search_entry.bind("<Escape>", lambda event: self.project_query.set(""))
        project_panel = ttk.Frame(sidebar, style="Side.TFrame")
        project_panel.grid(row=5, column=0, sticky="nsew")
        project_panel.columnconfigure(0, weight=1)
        project_panel.rowconfigure(0, weight=1)
        self.project_list = ProjectList(
            project_panel, background=SIDEBAR, icon=self.folder_icon,
            typeface=self.body_font, on_select=self.select_project,
        )
        self.project_list.grid(row=0, column=0, sticky="nsew")
        self.list_empty = ttk.Label(project_panel, style="SideCaption.TLabel", wraplength=185)
        self.default_button = ttk.Button(
            sidebar, text="⚙  默认 ZFile 设置…", style="Side.TButton", command=self.show_settings,
        )
        self.default_button.grid(row=6, column=0, sticky="ew", pady=(18, 0))
        ttk.Label(sidebar, text="全局连接 · 所有项目", style="SideCaption.TLabel").grid(
            row=7, column=0, sticky="w", padx=12, pady=(7, 0),
        )

    def focus_project(self):
        self.project_list.focus_set()

    def build_project_panel(self):
        layout = ttk.Frame(self.root, padding=(26, 20))
        layout.grid(row=0, column=1, sticky="nsew")
        layout.columnconfigure(0, weight=1)
        layout.rowconfigure(5, weight=1)

        toolbar = ttk.Frame(layout)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        toolbar.columnconfigure(0, weight=1)
        self.breadcrumb_label = ttk.Label(toolbar, textvariable=self.breadcrumb, foreground=MUTED)
        self.breadcrumb_label.grid(row=0, column=0, sticky="w")
        self.refresh_button = ttk.Button(toolbar, text="↻  刷新仓库", command=self.refresh_project)
        self.refresh_button.grid(row=0, column=1, sticky="e", padx=(12, 0))

        self.heading = heading = ttk.Frame(layout)
        heading.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        heading.columnconfigure(1, weight=1)
        folder = RoundedPanel(heading, background=BACKGROUND, fill=PANEL, border=BORDER, padding=8, radius=12)
        folder.grid(row=0, column=0, rowspan=2, sticky="n", padx=(0, 16))
        tk.Label(folder.content, image=self.hero_icon, background=PANEL).pack()
        self.title_label = ttk.Label(heading, textvariable=self.display_title, style="Title.TLabel", width=1, anchor="w")
        self.title_label.grid(row=0, column=1, sticky="ew")
        self.project_caption = ttk.Label(heading, text="本地 Git 仓库 · ZFile 同步", foreground=MUTED)
        self.project_caption.grid(
            row=1, column=1, sticky="w", pady=(5, 0),
        )
        self.project_button = ttk.Button(
            heading, text="⚙  项目设置…", command=lambda: self.show_settings(self.active_project()),
        )
        self.project_button.grid(row=0, column=2, rowspan=2, sticky="ne", padx=(12, 0))
        heading.bind("<Configure>", self.resize_heading)

        self.detail = RoundedPanel(layout, background=BACKGROUND, fill=PANEL, border=BORDER, padding=16)
        self.detail.grid(row=2, column=0, sticky="ew")
        detail = self.detail.content
        detail.columnconfigure((0, 1), weight=1, uniform="details")
        ttk.Label(detail, text="▤  项目配置", style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10),
        )
        rows = (
            ("仓库目录", self.repo_path),
            ("当前分支", self.branch_text),
            ("同步名称", self.sync_name),
            ("ZFile 目录", self.target_path),
        )
        self.detail_fields = []
        for index, (label, variable) in enumerate(rows):
            row, column = divmod(index, 2)
            cell = tk.Frame(detail, background=PANEL)
            cell.grid(row=row + 1, column=column, sticky="ew", padx=(0, 10) if column == 0 else (10, 0), pady=(0, 10))
            cell.columnconfigure(0, weight=1)
            ttk.Label(cell, text=label, style="Caption.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 4))
            ttk.Entry(cell, textvariable=variable, state="readonly", width=1, style="Field.TEntry").grid(
                row=1, column=0, sticky="ew",
            )
            self.detail_fields.append(cell)
        self.target_label = ttk.Label(detail, textvariable=self.target_summary, style="Caption.TLabel", font=self.small_font)
        self.target_label.grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(0, 1),
        )
        detail.bind("<Configure>", lambda event: self.target_label.configure(wraplength=max(200, event.width - 15)))

        self.actions = ttk.Frame(layout)
        self.actions.grid(row=3, column=0, sticky="ew", pady=(16, 13))
        self.actions.columnconfigure((0, 1), weight=1, uniform="actions")
        self.upload_button = ttk.Button(
            self.actions, text="↑  上传本地提交", style="Primary.TButton", command=lambda: self.start("upload"),
        )
        self.upload_button.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.pull_button = ttk.Button(
            self.actions, text="↓  拉取对端提交", style="Pull.TButton", command=lambda: self.start("pull"),
        )
        self.pull_button.grid(row=0, column=1, sticky="ew", padx=(8, 0))

        self.banner = RoundedPanel(layout, background=BACKGROUND, fill="#eaf1ff", border="#d6e4fc", padding=12)
        self.banner.grid(row=4, column=0, sticky="ew", pady=(0, 14))
        self.banner.content.columnconfigure(1, weight=1)
        self.status_icon = tk.Label(self.banner.content, text="•", font=self.section_font,
                                    foreground=ACCENT, background="#eaf1ff", width=2)
        self.status_icon.grid(row=0, column=0, rowspan=2, sticky="n", padx=(0, 6))
        self.status_label = tk.Label(self.banner.content, textvariable=self.status, anchor="w",
                                     foreground="#244f98", background="#eaf1ff", font=self.body_font, justify="left")
        self.status_label.grid(row=0, column=1, sticky="ew")
        self.banner_hint = tk.Label(self.banner.content, text="上传仅包含已提交代码；两端使用相同的同步名称和分支。",
                                    foreground=MUTED, background="#eaf1ff", font=self.small_font, anchor="w", justify="left")
        self.banner_hint.grid(row=1, column=1, sticky="ew", pady=(3, 0))
        self.stop_button = ttk.Button(
            self.banner.content, text="■  停止", style="Stop.TButton", command=self.stop,
        )
        self.stop_button.grid(row=0, column=2, rowspan=2, sticky="e", padx=(12, 0))
        self.stop_button.grid_remove()
        self.banner.content.bind("<Configure>", self.resize_banner)

        log_card = RoundedPanel(layout, background=BACKGROUND, fill=PANEL, border=BORDER, padding=15)
        log_card.grid(row=5, column=0, sticky="nsew")
        log_panel = log_card.content
        log_panel.columnconfigure(0, weight=1)
        log_panel.rowconfigure(1, weight=1)
        ttk.Label(log_panel, text="▧  同步日志", style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 10))
        self.clear_log_button = ttk.Button(log_panel, text="清空日志", style="Quiet.TButton", command=self.clear_log)
        self.clear_log_button.grid(row=0, column=1, sticky="e", pady=(0, 10))
        self.log = tk.Text(
            log_panel, state="disabled", wrap="char", width=1, height=3, padx=2, pady=3,
            borderwidth=0, highlightthickness=1, highlightbackground=PANEL, highlightcolor=ACCENT,
            font=self.body_font, background=PANEL, foreground=INK, takefocus=True, spacing1=5, spacing3=7,
        )
        self.log.grid(row=1, column=0, sticky="nsew", columnspan=2)
        self.log.tag_configure("time", foreground=MUTED, font=self.small_font)
        self.log.tag_configure("error", foreground=ERROR)
        self.log.tag_configure("hint", foreground=MUTED)
        scroll = AutoScrollbar(log_panel, orient="vertical", style="Slim.Vertical.TScrollbar", command=self.log.yview)
        scroll.grid(row=1, column=2, sticky="ns", padx=(6, 0))
        self.log.configure(yscrollcommand=scroll.set)
        self.write_log(reset=True)

    def resize_heading(self, event=None):
        # 长项目名只在展示时省略，避免窄窗口的标题挤占配置和日志区域。
        width = self.heading.winfo_width()
        available = max(100, width - 85 - self.project_button.winfo_reqwidth() - 16)
        self.display_title.set(ellipsize(self.title.get(), self.title_font, available))
        breadcrumb_width = max(100, width - self.refresh_button.winfo_reqwidth() - 18)
        self.breadcrumb.set(ellipsize(f"项目管理  ›  {self.title.get()}", self.body_font, breadcrumb_width))

    def resize_banner(self, event):
        stop_width = self.stop_button.winfo_reqwidth() + 12 if self.busy else 0
        for label in (self.status_label, self.banner_hint):
            label.configure(wraplength=max(180, event.width - 42 - stop_width))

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
        self.project_count.set(f"项目列表  ({len(self.settings.projects)})")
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
            self.list_empty.configure(text="没有匹配的项目。" if self.settings.projects else "点击「添加」选择本地 Git 文件夹。")
            self.list_empty.place(x=10, y=12)

    def refresh_project(self, *, update_status=True):
        project = self.active_project()
        self.branch = ""
        self.title.set((Path(project.path).name or project.name) if project else "选择项目")
        self.breadcrumb.set(f"项目管理  ›  {self.title.get()}" if project else "项目管理")
        self.resize_heading()
        self.repo_path.set(project.path if project else "")
        self.branch_text.set("")
        self.sync_name.set(project.name if project else "")
        self.target_path.set("")
        self.target_summary.set("")
        # 未取得分支时直接隐藏字段，避免用占位符冒充仓库信息。
        self.detail_fields[1].grid_remove()
        self.project_caption.grid_remove()
        self.set_busy(self.busy)
        if project is None:
            self.detail.grid_remove()
            self.actions.grid_remove()
            if update_status:
                self.set_status("添加本地文件夹后即可同步。")
            return
        self.detail.grid()
        self.actions.grid()

        connection = project.connection or self.settings.default
        source = "项目自定义设置" if project.connection else "默认 ZFile 设置"
        self.target_path.set(f"/{connection.storage}/{connection.folder.lstrip('/')}")
        self.target_summary.set(f"{source}  ·  {connection.site.rstrip('/')}")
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
        self.detail_fields[1].grid()
        self.project_caption.grid()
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
        for widget in (self.add_button, self.default_button, self.project_list, self.search_entry):
            widget.state(("!disabled",) if can_edit else ("disabled",))
        self.project_button.state(("!disabled",) if can_edit and self.active_project() else ("disabled",))
        self.refresh_button.state(("!disabled",) if can_edit and self.active_project() else ("disabled",))
        self.clear_log_button.state(("!disabled",) if not busy else ("disabled",))
        for button in (self.upload_button, self.pull_button):
            button.state(("!disabled",) if can_edit and self.branch else ("disabled",))

    def write_log(self, text="", *, reset=False, failed=False):
        """按所选项目保存本次打开期间的真实日志，切换项目时不混入别的仓库。"""
        key = self.settings.selected
        if reset:
            self.project_logs[key] = []
        entries = self.project_logs.setdefault(key, [])
        if text:
            entries.append((datetime.now().astimezone().strftime("%H:%M:%S"), text, failed))
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        if not entries:
            self.log.insert("end", "同步操作开始后，进度会显示在这里。", "hint")
        for timestamp, message, is_error in entries:
            self.log.insert("end", f"{timestamp}   ", "time")
            self.log.insert("end", message + "\n", "error" if is_error else ())
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self):
        if not self.busy:
            self.write_log(reset=True)

    def set_status(self, text, failed=False, completed=False):
        self.status.set(text)
        if failed:
            fill, edge, foreground = "#fceef0", "#f1d7dd", ERROR
        elif completed:
            fill, edge, foreground = "#e9f7ef", "#bce2cd", "#20683f"
        else:
            fill, edge, foreground = "#eaf1ff", "#d6e4fc", "#244f98"
        self.banner.set_colors(fill, edge)
        self.status_label.configure(background=fill, foreground=foreground)
        self.status_icon.configure(background=fill, foreground=foreground,
                                   text="!" if failed else "✓" if completed else "•")
        self.banner_hint.configure(background=fill)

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
        panel = ttk.Frame(dialog, padding=18)
        panel.grid(row=0, column=0, sticky="ew")
        panel.columnconfigure(0, weight=1)
        project_name = tk.StringVar(dialog, project.name if project else "")
        inherited = tk.BooleanVar(dialog, bool(project and project.connection is None))
        account_required = tk.BooleanVar(dialog, bool(connection.username))
        clear_folder_password = tk.BooleanVar(dialog)
        entries = []
        variables = []
        row = 0

        if project:
            ttk.Label(panel, text="项目名称（两端保持一致）").grid(row=row, column=0, sticky="w")
            project_entry = ttk.Entry(panel, textvariable=project_name)
            project_entry.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(3, 8))
            ttk.Checkbutton(panel, text="使用默认 ZFile 设置", variable=inherited).grid(
                row=row + 2, column=0, columnspan=2, sticky="w", pady=(0, 9),
            )
            row += 3

        fields = (
            ("站点地址", connection.site, ""),
            ("存储源", connection.storage, ""),
            ("共享目录", connection.folder, ""),
            ("共享目录密码（网页的文件夹访问密码，留空保留）", saved_folder, "•"),
        )
        for label, value, mask in fields:
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w")
            variable = tk.StringVar(dialog, value)
            entry = PasswordEntry(panel, textvariable=variable) if mask else ttk.Entry(panel, textvariable=variable, width=46)
            entry.grid(row=row + 1, column=0, columnspan=2, sticky="ew", pady=(3, 7))
            variables.append(variable)
            entries.append(entry)
            row += 2

        clear_button = ttk.Checkbutton(panel, text="清除已保存的共享目录密码", variable=clear_folder_password)
        clear_button.grid(row=row, column=0, columnspan=2, sticky="w")
        account_button = ttk.Checkbutton(panel, text="站点需要账号验证", variable=account_required)
        account_button.grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        account_panel = ttk.Frame(panel)
        account_panel.grid(row=row + 2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        account_panel.columnconfigure(0, weight=1)
        account_variables = []
        account_entries = []
        for index, (label, value, mask) in enumerate((
            ("ZFile 账号", connection.username, ""), ("登录密码（留空保留）", saved_login, "•"),
        )):
            ttk.Label(account_panel, text=label).grid(row=index * 2, column=0, sticky="w")
            variable = tk.StringVar(dialog, value)
            entry = PasswordEntry(account_panel, textvariable=variable) if mask else ttk.Entry(account_panel, textvariable=variable, width=46)
            entry.grid(row=index * 2 + 1, column=0, sticky="ew", pady=(3, 7))
            account_variables.append(variable)
            account_entries.append(entry)
        error_text = tk.StringVar(dialog, credential_error)
        ttk.Label(panel, textvariable=error_text, style="Failure.TLabel", wraplength=360).grid(
            row=row + 3, column=0, columnspan=2, sticky="w", pady=(6, 6),
        )

        def update_connection_fields(*args):
            use_default = inherited.get()
            state = ("disabled",) if use_default else ("!disabled",)
            for entry in entries:
                entry.state(state)
            clear_button.state(state)
            account_button.state(state)
            if account_required.get():
                account_panel.grid()
            else:
                account_panel.grid_remove()
            for entry in account_entries:
                entry.state(state)
            if not use_default and clear_folder_password.get():
                entries[-1].state(("disabled",))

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
                        return
            dialog.destroy()

        ttk.Button(panel, text="取消", command=dialog.destroy).grid(row=row + 4, column=0, sticky="e", padx=(0, 7))
        ttk.Button(panel, text="保存设置", command=accept).grid(row=row + 4, column=1, sticky="e")
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.grab_set()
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
        self.upload_button.configure(text="正在上传…" if action == "upload" else "↑  上传本地提交")
        self.pull_button.configure(text="正在拉取…" if action == "pull" else "↓  拉取对端提交")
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
                self.upload_button.configure(text="↻  重试上传" if event == "error" and label == "上传" else "↑  上传本地提交")
                self.pull_button.configure(text="↻  重试拉取" if event == "error" and label == "拉取" else "↓  拉取对端提交")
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
