"""管理本地项目并运行 Git bundle 同步的桌面窗口（PySide6 实现）。"""

import sys
import webbrowser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from time import perf_counter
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
from zfile_sync.services.repository import detect_project, inspect_project, require_repository_root
from zfile_sync.services.settings_store import SettingsStore
from zfile_sync.services.worker_process import SyncWorker
from zfile_sync.ui.runtime import ensure_runtime, report_startup_error

ensure_runtime()

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetricsF, QGuiApplication, QIcon, QPainter
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from zfile_sync.ui.branch_menu import BranchMenu
from zfile_sync.ui.icons import BrandLogo, IconWidget
from zfile_sync.ui.native import adopt_fullsize_window
from zfile_sync.ui.settings_dialog import show_settings
from zfile_sync.ui.theme import (
    ACCENT, ACCENT_ACTIVE, BACKGROUND, BORDER, BUSY_BORDER, BUSY_FILL, BUTTON_BORDER, DIALOG_BG, DIVIDER,
    ERROR, ERROR_BORDER, ERROR_FILL, FIELD_FILL, FOOTER_BG, GRADIENT, GRADIENT_HOVER, ICON_TILE, INK,
    INPUT_BORDER, MENU_FIELD, MUTED, NAV_ACTIVE, PANEL, PANEL_FOOTER, PATH_BORDER, PATH_FILL, PILL_BORDER,
    PILL_FILL, READY_BORDER, READY_DOT, READY_FILL, READY_TEXT, SEARCH_HINT, SIDEBAR, SIDEBAR_DIVIDER,
    SIDEBAR_HOVER, SIDEBAR_LINE, SIDEBAR_MUTED, SUCCESS, SUCCESS_BORDER, SUCCESS_FILL, TEXT, TINT,
)
from zfile_sync.ui.widgets import (
    AppButton, BrandTile, ElidedLabel, EmptyState, Fonts, HLine, LinkBadge, ProjectList,
    RichLogView, RoundedPanel, ScrollArea, SearchEdit, VLine, bind_tooltip, button_styles,
    configure_edit, ellipsize, make_style, plain_label, style_with,
)


class SyncApplication(QApplication):
    """拦截退出事件，先停止同步并写入待保存的选择，再真正退出。"""

    def __init__(self, argv):
        super().__init__(argv)
        self.sync_app = None

    def event(self, event):
        if event.type() == QEvent.Type.Quit and self.sync_app is not None:
            if not self.sync_app._shutting_down:
                self.sync_app.begin_quit()
                return True
        return super().event(event)


class SyncApp(QWidget):
    def __init__(self, settings_store=None, credential_store=None):
        super().__init__()
        # 设置弹窗与分支浮层通过 app.root 访问主窗口；Qt 版主窗口即 SyncApp 自身。
        self.root = self
        self.settings_store = settings_store if settings_store is not None else SettingsStore()
        self.credential_store = credential_store if credential_store is not None else CredentialStore()
        self.settings = AppSettings()
        self.ready = False
        self.busy = False
        self.branch = ""
        self.branch_text = ""
        self.kind = KIND_GIT
        # 项目可用（仓库或文件夹有效）时才允许上传／拉取。
        self.target_ready = False
        # 只跟踪最新一次检查，旧任务即使晚返回也不能改写当前项目。
        self._probes = ThreadPoolExecutor(max_workers=2, thread_name_prefix="project-check")
        self._probe = None
        self._branch_cache = {}
        self.events = Queue()
        self.worker = None
        self.stopping = False
        self.closing = False
        self._shutting_down = False
        self._exiting_done = False
        self._closed = False
        self.project_logs = {}
        self.operation_started = None
        self.success_notice = None
        self._log_render = None
        self._poll_label = ""
        # 文本状态统一保存为字符串，窗口只负责显示与按需截短。
        self.title = "选择项目"
        self.breadcrumb = "项目管理"
        self.project_count_text = "0"
        self.status_message = ""
        self.banner_message = ""
        self.project_query = ""
        self.repo_path = ""
        self.repo_title = "本地仓库"
        self.repo_subtitle = "Git 工作目录"
        self.meta_summary = ""
        self.sync_name = ""
        self.target_path = ""
        self.connection_summary = ""
        self.hint_text = ""
        # 编辑草稿与项目设置分离，只有明确确认后才改变后续使用的同步包名。
        self.editing_name = False
        # 记录上次渲染的状态胶囊，未变化时跳过重绘。
        self._status_view = None
        self._name_focusable = None
        self._default_click_widgets = set()
        self.titlebar_offset = 0
        self._drag_offset = None

        self.fonts = Fonts()
        for name in (
            "body_font", "title_font", "brand_font", "brand_sub_font", "section_font",
            "dialog_title_font", "log_font", "action_font", "status_font", "tool_font",
            "pill_font", "badge_font", "list_font", "list_item_font", "list_active_font",
            "crumb_font", "small_font", "fine_font", "label_font", "field_label_font",
            "url_font", "url_leaf_font", "footer_font", "menu_caption_font", "nav_font",
            "nav_active_font", "mono_font",
        ):
            setattr(self, name, getattr(self.fonts, name))
        self.styles = button_styles(self.fonts)
        self._result_timer = self._new_timer(self._poll_results_tick)
        self._probe_timer = self._new_timer(self._poll_probe)
        self._dim_timer = self._new_timer(self._dim_actions)
        self._save_timer = self._new_timer(lambda: self._flush_selection())
        self._copy_timer = self._new_timer(self._finish_copy_feedback)
        self._notice_timer = self._new_timer(self.dismiss_success_notice)

        self.setWindowTitle("ZFile 代码同步")
        self.resize(1180, 760)
        self.setMinimumSize(960, 700)
        self.setWindowIcon(QIcon(str(ASSETS_DIR / "app-icon.png")))
        self.setFont(self.body_font)
        self.branch_menu = BranchMenu(self)
        self.build()
        self.set_busy(False)
        QTimer.singleShot(0, self.restore_settings)

    # ------------------------------------------------------------------ 构建界面
    def _new_timer(self, callback):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(callback)
        return timer

    def _measure(self, text, font):
        return int(QFontMetricsF(font).horizontalAdvance(text)) + 1

    def _button_width(self, text, style):
        metrics = QFontMetricsF(style["font"])
        width = metrics.horizontalAdvance(text)
        icon_width = style["icon_size"] + style["icon_gap"] if style["icon"] else 0
        return int(width + icon_width + style["pad_left"] + style["pad_right"] + 6)

    def _margin_wrap(self, widget, top=0, bottom=0, left=0, right=0):
        wrapper = QWidget(self)
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(left, top, right, bottom)
        layout.setSpacing(0)
        layout.addWidget(widget)
        return wrapper

    def _line_wrap(self, color, height=1, side=0):
        wrapper = QWidget(self)
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(side, 0, side, 0)
        layout.setSpacing(0)
        layout.addWidget(HLine(color, wrapper, height))
        return wrapper

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(BACKGROUND))
        painter.end()

    def showEvent(self, event):
        super().showEvent(event)
        self._layout_body()
        if not getattr(self, "_chrome_applied", False):
            self._chrome_applied = True
            # 交通灯只占用侧栏顶部，主区域工具栏与标题栏共享空间。
            self.titlebar_offset = adopt_fullsize_window(self, hide_title=True)
            if self.titlebar_offset and hasattr(self, "_sidebar_top_layout"):
                self._sidebar_top_layout.setContentsMargins(14, 12 + self.titlebar_offset, 14, 16)
            self._layout_body()

    def build(self):
        # macOS 全尺寸窗口下 Qt 会给顶层窗口补标题栏安全边距；内容放在独立容器中铺满窗口，
        # 让浅薰衣草侧栏真正延伸到交通灯后方，不留下顶部空白条。
        self._body = QWidget(self)
        root_layout = QHBoxLayout(self._body)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.sidebar = QWidget(self._body)
        self.sidebar.setFixedWidth(274)
        self.sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.sidebar.setStyleSheet(f"background-color: {SIDEBAR};")
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)
        self.build_sidebar(self.sidebar, sidebar_layout)
        root_layout.addWidget(self.sidebar)

        divider = QWidget(self._body)
        divider.setFixedWidth(1)
        divider.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        divider.setStyleSheet(f"background-color: {SIDEBAR_DIVIDER};")
        root_layout.addWidget(divider)

        self.content = QWidget(self._body)
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(32, 12, 32, 26)
        content_layout.setSpacing(0)
        self.build_project_panel(self.content, content_layout)
        root_layout.addWidget(self.content, 1)
        self._layout_body()

    def _layout_body(self):
        """让内部容器始终铺满顶层窗口，不受系统标题栏安全边距影响。"""
        if hasattr(self, "_body"):
            self._body.setGeometry(0, 0, self.width(), self.height())

    def build_sidebar(self, sidebar, layout):
        top = QWidget(sidebar)
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(14, 12, 14, 16)
        top_layout.setSpacing(0)
        self._sidebar_top_layout = top_layout
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(0, 0, 0, 14)
        brand_row.setSpacing(0)
        brand_row.addSpacing(7)
        brand_row.addWidget(BrandLogo(29, background=SIDEBAR, parent=top), 0, Qt.AlignmentFlag.AlignVCenter)
        brand_row.addSpacing(10)
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        brand_text.addWidget(plain_label("ZFile 代码同步", self.fonts.brand_font, INK, top))
        brand_text.addWidget(plain_label("多项目 · 双向同步", self.fonts.brand_sub_font, SIDEBAR_MUTED, top))
        brand_row.addLayout(brand_text)
        brand_row.addStretch(1)
        top_layout.addLayout(brand_row)
        nav_style = style_with(
            self.styles["Nav"], icon="folder", icon_size=16, icon_color="#5646db",
            icon_hover_color="#5646db", icon_disabled_color="#5646db", icon_gap=8,
            pad_left=12, pad_right=8,
        )
        self.nav_button = AppButton("项目管理", nav_style, top)
        self.nav_button.clicked.connect(self.focus_project)
        top_layout.addWidget(self.nav_button)
        layout.addWidget(top)
        layout.addWidget(self._line_wrap(SIDEBAR_LINE, side=16))

        middle = QWidget(sidebar)
        middle_layout = QVBoxLayout(middle)
        middle_layout.setContentsMargins(16, 16, 16, 0)
        middle_layout.setSpacing(0)
        heading = QWidget(middle)
        heading.setFixedHeight(26)
        heading_layout = QHBoxLayout(heading)
        heading_layout.setContentsMargins(0, 0, 0, 0)
        heading_layout.setSpacing(0)
        heading_layout.addWidget(
            plain_label("项目列表", self.fonts.list_font, SIDEBAR_MUTED, heading),
            0, Qt.AlignmentFlag.AlignVCenter,
        )
        heading_layout.addSpacing(7)
        count_panel = RoundedPanel(heading, background=SIDEBAR, fill=NAV_ACTIVE, border=NAV_ACTIVE,
                                   padding=(7, 1), radius=9)
        count_layout = QVBoxLayout(count_panel)
        count_layout.setContentsMargins(7, 1, 7, 1)
        count_layout.setSpacing(0)
        self.count_label = plain_label("0", self.fonts.badge_font, "#5b4db8", count_panel)
        count_layout.addWidget(self.count_label)
        count_panel.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        heading_layout.addWidget(count_panel, 0, Qt.AlignmentFlag.AlignVCenter)
        heading_layout.addStretch(1)
        add_style = style_with(
            self.styles["Add"], icon="plus", icon_size=14, icon_color="#4f4a62",
            icon_hover_color="#4f4a62", icon_disabled_color=SIDEBAR_MUTED, icon_gap=0,
            pad_left=6, pad_right=6, height=26,
        )
        self.add_button = AppButton("", add_style, heading)
        self.add_button.setFixedSize(26, 26)
        self.add_button.clicked.connect(self.add_project)
        bind_tooltip(self.add_button, lambda: "添加项目，自动识别文件夹类型")
        heading_layout.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignVCenter)
        middle_layout.addWidget(heading)
        middle_layout.addSpacing(11)

        self.search = SearchEdit(
            middle, placeholder="搜索项目…", fill=PANEL, border="#e0dceb", radius=9,
            height=34, font=self.body_font, hint_color=SEARCH_HINT, pad_left=11,
        )
        self.search.edit.installEventFilter(self)
        self.search.edit.textChanged.connect(self._on_query_changed)
        self.search_row = self.search
        middle_layout.addWidget(self.search)
        layout.addWidget(middle)

        list_panel = QWidget(sidebar)
        list_layout = QVBoxLayout(list_panel)
        list_layout.setContentsMargins(16, 12, 16, 8)
        list_layout.setSpacing(0)
        self.project_list = ProjectList(
            list_panel, fonts=self.fonts, styles=self.styles,
            on_select=self.select_project, on_remove=self.remove_project,
        )
        list_layout.addWidget(self.project_list)
        layout.addWidget(list_panel, 1)

        layout.addWidget(HLine(SIDEBAR_LINE, sidebar))

        footer = QWidget(sidebar)
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(24, 17, 20, 17)
        footer_layout.setSpacing(0)
        self.default_row = QWidget(footer)
        self.default_row.setCursor(Qt.CursorShape.PointingHandCursor)
        self.default_row.installEventFilter(self)
        row_layout = QHBoxLayout(self.default_row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)
        tile = BrandTile(30, "gear", 16, fill="#ebe5f7", icon_color="#5b4db8", radius=8, parent=self.default_row)
        row_layout.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
        row_layout.addSpacing(6)
        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        self.default_button = AppButton("默认 ZFile 设置", self.styles["Side"], self.default_row)
        self.default_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.default_button.clicked.connect(lambda: self.show_settings(focus_field="connection"))
        text_col.addWidget(self.default_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.default_sub = plain_label("全局连接 · 所有项目", self.fonts.brand_sub_font, SIDEBAR_MUTED,
                                       self.default_row)
        self.default_sub.setContentsMargins(7, 0, 0, 0)
        text_col.addWidget(self.default_sub, 0, Qt.AlignmentFlag.AlignLeft)
        row_layout.addLayout(text_col, 1)
        self.footer_chevron = IconWidget(14, "chevron-right", "#9e98b3", parent=self.default_row)
        self.footer_chevron.clicked.connect(lambda: self.default_button.click())
        row_layout.addWidget(self.footer_chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        footer_layout.addWidget(self.default_row)
        layout.addWidget(footer)

    def build_project_panel(self, content, layout):
        toolbar = QWidget(content)
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(0)
        self.breadcrumb_label = ElidedLabel("项目管理", self.fonts.crumb_font, MUTED, toolbar)
        toolbar_layout.addWidget(self.breadcrumb_label, 1)
        refresh_style = style_with(
            self.styles["Ghost"], icon="refresh", icon_size=14, icon_color="#5a5d6e",
            icon_hover_color="#5a5d6e", icon_disabled_color="#a6a1b4", icon_gap=6,
            pad_left=10, pad_right=10,
        )
        self.refresh_button = AppButton("刷新仓库", refresh_style, toolbar)
        self.refresh_button.setMinimumWidth(self._button_width("刷新文件夹", refresh_style))
        self.refresh_button.clicked.connect(lambda: self.refresh_project(background=True))
        toolbar_layout.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignVCenter)
        toolbar_layout.addSpacing(8)
        project_style = style_with(
            self.styles["Tool"], icon="sliders", icon_size=14, icon_color="#5a5d6e",
            icon_hover_color="#5a5d6e", icon_disabled_color="#a6a1b4", icon_gap=6,
            pad_left=10, pad_right=10,
        )
        self.project_button = AppButton("项目设置", project_style, toolbar)
        self.project_button.clicked.connect(
            lambda: self.show_settings(self.active_project(), focus_field="name")
        )
        toolbar_layout.addWidget(self.project_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(toolbar)
        layout.addWidget(self._margin_wrap(self._build_heading(content), top=21, left=1))
        layout.setAlignment(self.breadcrumb_label, Qt.AlignmentFlag.AlignVCenter)

        self.detail = self._build_detail(content)
        self.detail_container = self._margin_wrap(self.detail, top=19)
        layout.addWidget(self.detail_container)

        self.actions = self._build_actions(content)
        self.actions_container = self._margin_wrap(self.actions, top=18)
        layout.addWidget(self.actions_container)

        self.hint_row = self._build_hint(content)
        self.hint_container = self._margin_wrap(self.hint_row, top=9)
        layout.addWidget(self.hint_container)

        self.banner = self._build_banner(content)
        self.banner_container = self._margin_wrap(self.banner, top=12)
        self.banner_container.setVisible(False)
        layout.addWidget(self.banner_container)

        self.log_card = self._build_log_card(content)
        log_container = self._margin_wrap(self.log_card, top=18)
        layout.addWidget(log_container, 1)

    def _build_heading(self, content):
        heading = QWidget(content)
        heading_layout = QVBoxLayout(heading)
        heading_layout.setContentsMargins(0, 0, 0, 0)
        heading_layout.setSpacing(5)
        title_row = QWidget(heading)
        title_row.setFixedHeight(34)
        title_layout = QHBoxLayout(title_row)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(8)
        self.title_label = ElidedLabel("选择项目", self.fonts.title_font, INK, title_row)
        title_layout.addWidget(self.title_label, 1)
        self.stop_button = AppButton("■  停止", self.styles["Stop"], title_row)
        self.stop_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.setVisible(False)
        title_layout.addWidget(self.stop_button, 0, Qt.AlignmentFlag.AlignVCenter)
        branch_style = style_with(
            self.styles["Branch"], icon="branch", icon_size=14, icon_color="#6f6690",
            icon_hover_color="#6f6690", icon_disabled_color="#a6a1b4", icon_gap=7,
            pad_left=10, pad_right=28, elide=True, max_text_width=200,
            trailing_icon=("chevron-down", 13, "#9699a8"),
        )
        self.branch_button = AppButton("", branch_style, title_row)
        self.branch_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.branch_button.clicked.connect(lambda: self.choose_branch())
        self.branch_button.setVisible(False)
        bind_tooltip(self.branch_button, self._branch_tooltip)
        title_layout.addWidget(self.branch_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_pill = RoundedPanel(
            title_row, background=BACKGROUND, fill=READY_FILL, border=READY_BORDER,
            padding=(11, 5), radius=15,
        )
        pill_layout = QHBoxLayout(self.status_pill)
        pill_layout.setContentsMargins(11, 5, 11, 5)
        pill_layout.setSpacing(6)
        self.status_dot = IconWidget(8, "circle", READY_DOT, parent=self.status_pill)
        pill_layout.addWidget(self.status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        status_min = self._measure("文件夹已就绪", self.fonts.status_font) + 2
        self.status_label = ElidedLabel("", self.fonts.status_font, READY_TEXT, self.status_pill,
                                        min_width=status_min, max_width=240)
        pill_layout.addWidget(self.status_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_pill.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        bind_tooltip(self.status_label, lambda: self.status_message)
        self.status_pill.setVisible(False)
        title_layout.addWidget(self.status_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        heading_layout.addWidget(title_row)
        self.meta_label = ElidedLabel("", self.fonts.small_font, MUTED, heading)
        bind_tooltip(self.meta_label, lambda: self.meta_summary)
        heading_layout.addWidget(self.meta_label)
        return heading

    def _build_path_box(self, parent, prefix_color, leaf_color):
        box = RoundedPanel(parent, background=PANEL, fill=PATH_FILL, border=PATH_BORDER,
                           padding=(12, 9), radius=9)
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(12, 9, 12, 9)
        box_layout.setSpacing(2)
        prefix = ElidedLabel("", self.fonts.url_font, prefix_color, box)
        leaf = ElidedLabel("", self.fonts.url_leaf_font, leaf_color, box)
        box_layout.addWidget(prefix)
        box_layout.addWidget(leaf)
        return box, prefix, leaf

    def _build_detail(self, content):
        detail = RoundedPanel(content, background=BACKGROUND, fill=PANEL, border=BORDER,
                              padding=0, radius=14, footer_fill=PANEL_FOOTER)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(0)
        top = QWidget(detail)
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(22, 7, 22, 18)
        top_layout.setSpacing(9)

        headers = QHBoxLayout()
        headers.setContentsMargins(0, 0, 0, 0)
        headers.setSpacing(0)
        repo_head = QWidget(top)
        repo_head_layout = QHBoxLayout(repo_head)
        repo_head_layout.setContentsMargins(0, 0, 0, 0)
        repo_head_layout.setSpacing(0)
        repo_tile = BrandTile(33, "folder", 17, fill=ICON_TILE, icon_color=ACCENT, radius=9, parent=repo_head)
        repo_head_layout.addWidget(repo_tile, 0, Qt.AlignmentFlag.AlignVCenter)
        repo_head_layout.addSpacing(10)
        repo_text = QVBoxLayout()
        repo_text.setContentsMargins(0, 0, 0, 0)
        repo_text.setSpacing(1)
        self.repo_title_label = plain_label("本地仓库", self.fonts.section_font, INK, repo_head)
        self.repo_subtitle_label = plain_label("Git 工作目录", self.fonts.brand_sub_font, "#8c90a0", repo_head)
        repo_text.addWidget(self.repo_title_label)
        repo_text.addWidget(self.repo_subtitle_label)
        repo_head_layout.addLayout(repo_text)
        repo_head_layout.addStretch(1)
        self.repo_copy_btn = IconWidget(
            15, "copy", "#9396a6", background=PANEL, hover_color=ACCENT, focusable=True,
            focus_color=ACCENT, cursor=Qt.CursorShape.PointingHandCursor, parent=repo_head,
        )
        self.repo_copy_btn.clicked.connect(self.copy_repo_path)
        bind_tooltip(self.repo_copy_btn, lambda: "复制完整本地路径")
        repo_head_layout.addWidget(self.repo_copy_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        headers.addWidget(repo_head, 1)
        headers.addSpacing(76)

        target_head = QWidget(top)
        target_head_layout = QHBoxLayout(target_head)
        target_head_layout.setContentsMargins(0, 0, 0, 0)
        target_head_layout.setSpacing(0)
        target_tile = BrandTile(33, "cloud-outline", 17, fill=ICON_TILE, icon_color=ACCENT,
                                radius=9, parent=target_head)
        target_head_layout.addWidget(target_tile, 0, Qt.AlignmentFlag.AlignVCenter)
        target_head_layout.addSpacing(10)
        target_text = QVBoxLayout()
        target_text.setContentsMargins(0, 0, 0, 0)
        target_text.setSpacing(1)
        target_text.addWidget(plain_label("ZFile 目录", self.fonts.section_font, INK, target_head))
        target_text.addWidget(plain_label("远端共享存储", self.fonts.brand_sub_font, "#8c90a0", target_head))
        target_head_layout.addLayout(target_text)
        target_head_layout.addStretch(1)
        self.url_open_btn = IconWidget(
            15, "external", "#9396a6", background=PANEL, hover_color=ACCENT, focusable=True,
            focus_color=ACCENT, cursor=Qt.CursorShape.PointingHandCursor, parent=target_head,
        )
        self.url_open_btn.clicked.connect(self.open_target_url)
        bind_tooltip(self.url_open_btn, lambda: "在浏览器中打开 ZFile 目录")
        target_head_layout.addWidget(self.url_open_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        headers.addWidget(target_head, 1)
        top_layout.addLayout(headers)

        boxes = QHBoxLayout()
        boxes.setContentsMargins(0, 0, 0, 0)
        boxes.setSpacing(0)
        self.repo_box, self.repo_prefix_label, self.repo_leaf_label = self._build_path_box(
            top, "#797d8e", "#262436",
        )
        for widget in (self.repo_box, self.repo_prefix_label, self.repo_leaf_label):
            bind_tooltip(widget, lambda: self.repo_path)
        boxes.addWidget(self.repo_box, 1)
        self.link_badge = LinkBadge(top, background=PANEL)
        self.link_badge.setFixedWidth(76)
        boxes.addWidget(self.link_badge)
        self.target_box, self.target_prefix_label, self.target_leaf_label = self._build_path_box(
            top, "#797d8e", "#262436",
        )
        for widget in (self.target_box, self.target_prefix_label, self.target_leaf_label):
            bind_tooltip(widget, lambda: self.target_path)
        boxes.addWidget(self.target_box, 1)
        top_layout.addLayout(boxes)
        detail_layout.addWidget(top)
        detail_layout.addWidget(HLine(DIVIDER, detail))

        footer_bar = QWidget(detail)
        footer_layout = QVBoxLayout(footer_bar)
        footer_layout.setContentsMargins(22, 9, 22, 10)
        footer_layout.setSpacing(4)
        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(0)
        name_caption = plain_label("同步名称", self.fonts.label_font, MUTED, footer_bar)
        footer_row.addWidget(name_caption, 0, Qt.AlignmentFlag.AlignVCenter)
        footer_row.addSpacing(8)
        self.name_area = QWidget(footer_bar)
        self.name_area.setFixedHeight(max(30, 16 + int(QFontMetricsF(self.fonts.tool_font).height())))
        self.name_area.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        name_layout = QHBoxLayout(self.name_area)
        name_layout.setContentsMargins(0, 0, 0, 0)
        name_layout.setSpacing(0)
        name_style = make_style(
            fill=PILL_FILL, border=PILL_BORDER, text="#292739", hover=PILL_FILL, pressed=PILL_FILL,
            hover_border=PILL_BORDER, font=self.fonts.pill_font, radius=6, height=27,
            padding=(10, 10), align="left", elide=True, focus_border=ACCENT,
            disabled_fill=PILL_FILL, disabled_border=PILL_BORDER, disabled_text="#292739",
        )
        self.name_button = AppButton("", name_style, self.name_area)
        self.name_button.clicked.connect(self.edit_sync_name)
        self.name_button.installEventFilter(self)
        bind_tooltip(self.name_button, lambda: self.sync_name + "\n点击编辑同步名称")
        name_layout.addWidget(self.name_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.name_edit = QLineEdit(self.name_area)
        configure_edit(
            self.name_edit, font=self.fonts.pill_font, height=27, fill=PILL_FILL,
            border=PILL_BORDER, radius=6, pad_left=10, pad_right=10, foreground=INK,
            focus_border=ACCENT,
        )
        self.name_edit.returnPressed.connect(self.save_sync_name)
        self.name_edit.textChanged.connect(self.clear_name_error)
        self.name_edit.setVisible(False)
        name_layout.addWidget(self.name_edit, 0, Qt.AlignmentFlag.AlignVCenter)

        self.name_actions = QWidget(self.name_area)
        actions_layout = QHBoxLayout(self.name_actions)
        actions_layout.setContentsMargins(4, 0, 0, 0)
        actions_layout.setSpacing(0)
        self.name_save = AppButton("保存", style_with(self.styles["NameAction"], height=26), self.name_actions)
        self.name_save.clicked.connect(self.save_sync_name)
        self.name_cancel = AppButton("取消", style_with(self.styles["NameAction"], height=26), self.name_actions)
        self.name_cancel.clicked.connect(self.finish_name_edit)
        actions_layout.addWidget(self.name_save)
        actions_layout.addWidget(self.name_cancel)
        self.name_actions.setVisible(False)
        bind_tooltip(self.name_save, lambda: "保存同步名称（回车）")
        bind_tooltip(self.name_cancel, lambda: "取消修改（Esc）")
        name_layout.addWidget(self.name_actions, 0, Qt.AlignmentFlag.AlignVCenter)

        pencil_wrap = QWidget(self.name_area)
        pencil_layout = QHBoxLayout(pencil_wrap)
        pencil_layout.setContentsMargins(10, 0, 0, 0)
        pencil_layout.setSpacing(0)
        self.name_pencil = IconWidget(
            17, "pencil", "#8f8aa2", hover_color=ACCENT, cursor=Qt.CursorShape.PointingHandCursor,
            parent=pencil_wrap,
        )
        self.name_pencil.clicked.connect(self.edit_sync_name)
        bind_tooltip(self.name_pencil, lambda: "修改同步名称")
        pencil_layout.addWidget(self.name_pencil)
        name_layout.addWidget(pencil_wrap, 0, Qt.AlignmentFlag.AlignVCenter)
        name_layout.addStretch(1)
        self.name_pencil_wrap = pencil_wrap
        footer_row.addWidget(self.name_area, 1)

        self.connection_label = plain_label("", self.fonts.small_font, "#727688", footer_bar)
        footer_row.addWidget(self.connection_label, 0, Qt.AlignmentFlag.AlignVCenter)
        footer_row.addSpacing(10)
        footer_row.addWidget(VLine("#dedee7", footer_bar, height=12), 0, Qt.AlignmentFlag.AlignVCenter)
        footer_row.addSpacing(10)
        link_style = style_with(self.styles["Link"], height=26, pad_left=4, pad_right=2)
        self.settings_link = AppButton("去设置", link_style, footer_bar)
        self.settings_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_link.clicked.connect(self.open_connection_settings)
        footer_row.addWidget(self.settings_link, 0, Qt.AlignmentFlag.AlignVCenter)
        self.settings_arrow = IconWidget(
            13, "arrow-right", ACCENT, cursor=Qt.CursorShape.PointingHandCursor, parent=footer_bar,
        )
        self.settings_arrow.clicked.connect(self.open_connection_settings)
        footer_row.addWidget(self.settings_arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        footer_layout.addLayout(footer_row)

        self.name_feedback = QLabel("", footer_bar)
        self.name_feedback.setFont(self.fonts.small_font)
        self.name_feedback.setWordWrap(True)
        self.name_feedback.setStyleSheet(f"color: {ERROR}; background: transparent;")
        self.name_feedback.setVisible(False)
        footer_layout.addWidget(self.name_feedback)

        detail_layout.addWidget(footer_bar)
        detail.attach_footer(footer_bar)
        return detail

    def _build_actions(self, content):
        actions = QWidget(content)
        layout = QHBoxLayout(actions)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        upload_style = style_with(
            self.styles["Primary"], icon="cloud-up", icon_size=20, icon_color="#ffffff",
            icon_hover_color="#ffffff", icon_disabled_color="#9a95ab", icon_gap=7,
            min_text_width=self._measure("上传本地提交", self.fonts.action_font),
            focus_border="#302581",
        )
        pull_style = style_with(
            self.styles["Pull"], icon="cloud-down", icon_size=20, icon_color="#38344f",
            icon_hover_color="#38344f", icon_disabled_color="#9a95ab", icon_gap=7,
            min_text_width=self._measure("拉取远端文件夹", self.fonts.action_font),
        )
        self.upload_button = AppButton("上传本地提交", upload_style, actions)
        self.upload_button.clicked.connect(lambda: self.start("upload"))
        self.pull_button = AppButton("拉取远端提交", pull_style, actions)
        self.pull_button.clicked.connect(lambda: self.start("pull"))
        layout.addWidget(self.upload_button, 1)
        layout.addWidget(self.pull_button, 1)
        return actions

    def _build_hint(self, content):
        hint_row = QWidget(content)
        layout = QHBoxLayout(hint_row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        icon = IconWidget(13, "info", "#8c90a0", parent=hint_row)
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.hint_label = ElidedLabel("", self.fonts.label_font, MUTED, hint_row)
        layout.addWidget(self.hint_label, 1)
        return hint_row

    def _build_banner(self, content):
        banner = RoundedPanel(content, background=BACKGROUND, fill=SUCCESS_FILL,
                              border=SUCCESS_BORDER, padding=(14, 10), radius=12)
        layout = QVBoxLayout(banner)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)
        self.banner_title = ElidedLabel("", self.fonts.log_font, "#137a3d", banner)
        self.banner_caption = ElidedLabel("", self.fonts.small_font, "#4f7f62", banner)
        bind_tooltip(self.banner_caption, lambda: self.banner_message)
        layout.addWidget(self.banner_title)
        layout.addWidget(self.banner_caption)
        return banner

    def _build_log_card(self, content):
        card = RoundedPanel(content, background=BACKGROUND, fill=PANEL, border=BORDER,
                            padding=0, radius=14)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        head = QWidget(card)
        head_layout = QHBoxLayout(head)
        head_layout.setContentsMargins(20, 10, 20, 8)
        head_layout.setSpacing(0)
        terminal = IconWidget(15, "terminal", "#6b6e7f", parent=head)
        head_layout.addWidget(terminal, 0, Qt.AlignmentFlag.AlignVCenter)
        head_layout.addSpacing(8)
        head_layout.addWidget(plain_label("同步日志", self.fonts.log_font, INK, head), 0,
                             Qt.AlignmentFlag.AlignVCenter)
        head_layout.addStretch(1)
        clear_style = style_with(
            self.styles["Quiet"], icon="trash", icon_size=13, icon_color="#6b6e7f",
            icon_hover_color="#6b6e7f", icon_disabled_color="#a4a7b5", icon_gap=5,
            pad_left=8, pad_right=8, disabled_text="#a4a7b5",
        )
        self.clear_log_button = AppButton("清空日志", clear_style, head)
        self.clear_log_button.clicked.connect(self.clear_log)
        head_layout.addWidget(self.clear_log_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(head)
        layout.addWidget(HLine("#f0f0f5", card))
        body = QWidget(card)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 10, 18, 2)
        body_layout.setSpacing(0)
        self.log_stack = QStackedWidget(body)
        self.log_stack.setStyleSheet("QStackedWidget { background: transparent; }")
        self.empty_state = EmptyState(
            self.log_stack, fonts=self.fonts, message="暂无同步记录",
            sub_message="点击「上传本地提交」或「拉取远端提交」后，进度与结果将显示在这里",
        )
        self.log_view = RichLogView(self.log_stack, body_font=self.fonts.body_font,
                                    mono_font=self.fonts.mono_font)
        self.log_stack.addWidget(self.empty_state)
        self.log_stack.addWidget(self.log_view)
        self.log_stack.setCurrentWidget(self.empty_state)
        body_layout.addWidget(self.log_stack)
        layout.addWidget(body, 1)
        self._log_follow_end = True
        return card

    # ------------------------------------------------------------------ 基础交互
    def mousePressEvent(self, event):
        self._drag_offset = None
        if self.titlebar_offset and event.button() == Qt.MouseButton.LeftButton and not self.isFullScreen():
            # 全尺寸标题栏已被 Qt 内容覆盖。以两列实际布局为界，排除忙碌时禁用的按钮。
            point = event.position().toPoint()
            boundary = self.nav_button if point.x() < self.sidebar.width() else self.title_label.parentWidget()
            if point.y() < boundary.mapTo(self, QPoint()).y() and not isinstance(self.childAt(point), AppButton):
                if not self.windowHandle().startSystemMove():
                    self._drag_offset = event.globalPosition().toPoint() - self.pos()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        # 平台不支持原生拖动时用屏幕坐标，避免窗口移动导致局部坐标来回跳动。
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = None
        super().mouseReleaseEvent(event)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonPress):
            if watched is self.default_row and event.button() == Qt.MouseButton.LeftButton:
                self.default_button.click()
                return True
        if watched is getattr(self, "search", None) and watched is not None:
            return False
        if hasattr(self, "search") and watched is self.search.edit:
            if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
                self.update_search_hint()
            elif event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                if self.project_query:
                    self.search.edit.clear()
                    return True
        if hasattr(self, "name_button") and watched is self.name_button:
            if event.type() == QEvent.Type.KeyPress and event.key() in (
                Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2,
            ):
                self.edit_sync_name()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self.branch_menu.is_open:
                self.branch_menu.dismiss()
                return True
            if self.editing_name:
                self.finish_name_edit()
                return True
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_body()
        if self.branch_menu.is_open:
            self.branch_menu.close()
        self.fit_sync_name()
        self._place_success_notice()

    def moveEvent(self, event):
        super().moveEvent(event)
        if self.branch_menu.is_open:
            self.branch_menu.close()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            if self.branch_menu.is_open:
                self.branch_menu.close()

    def _on_query_changed(self, text):
        self.project_query = text
        self.render_project_list()
        self.update_search_hint()

    def update_search_hint(self):
        focused = self.search.edit.hasFocus()
        self.search.edit.setPlaceholderText("" if (self.project_query or focused) else "搜索项目…")

    def focus_project(self):
        self.project_list.focus_selected()

    def _branch_tooltip(self):
        if self.branch:
            return f"{self.branch}\n点击切换本地分支"
        return f"上次分支 {self.branch_text}\n正在检查…"

    # ------------------------------------------------------------------ 名称与路径
    def copy_repo_path(self, event=None):
        """一键复制完整本地路径到剪贴板，并在图标上短暂打勾提示。"""
        path = self.repo_path
        if not path:
            return
        QApplication.clipboard().setText(path)
        if self._copy_timer.isActive():
            self._copy_timer.stop()
        self.repo_copy_btn.hover_color = SUCCESS
        self.repo_copy_btn.set_kind("check", SUCCESS)
        self._copy_timer.start(1500)

    def _finish_copy_feedback(self):
        if self.repo_copy_btn is not None:
            self.repo_copy_btn.hover_color = ACCENT if self.active_project() else None
            self.repo_copy_btn.set_kind("copy", "#9396a6")

    def open_target_url(self, event=None):
        """仅在协议为 http/https 时用系统默认浏览器打开远端 ZFile 目录。"""
        project = self.active_project()
        if not self.ready or project is None:
            return
        connection = project.connection or self.settings.default
        site = connection.site.strip().rstrip("/")
        # 共享目录中的空格、# 和 ? 都是文件名内容，不能让浏览器将其解释为锚点或查询。
        path = self.target_path.removeprefix(site)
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
            self.name_button.setVisible(False)
            self.name_pencil_wrap.setVisible(False)
            self.name_edit.setText(self.sync_name)
            self.name_edit.setVisible(True)
            self.name_actions.setVisible(True)
            self._clear_name_feedback()
            self.fit_sync_name()
            self.name_edit.setFocus(Qt.FocusReason.MouseFocusReason)
            self.name_edit.setCursorPosition(len(self.name_edit.text()))
        else:
            self.name_edit.setFocus(Qt.FocusReason.MouseFocusReason)

    def show_name_error(self, message):
        """仅在出现错误时扩展底栏，正常编辑期间保持上传和拉取按钮的位置。"""
        self.name_feedback.setText(message)
        self.name_feedback.setVisible(True)
        self.name_edit.setStyleSheet(self._name_edit_style(ERROR, ERROR))
        self.name_edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def _name_edit_style(self, border, focus_border):
        return (
            "QLineEdit {"
            f" background-color: {PILL_FILL}; border: 1px solid {border}; border-radius: 6px;"
            f" padding: 0px 10px 0px 10px; color: {INK};"
            " selection-background-color: #dcd5fb; selection-color: #1d1b29; }"
            f"QLineEdit:focus {{ border: 1px solid {focus_border}; }}"
        )

    def _clear_name_feedback(self):
        if self.name_feedback.isVisible():
            self.name_feedback.setVisible(False)
        if self.editing_name:
            self.name_edit.setStyleSheet(self._name_edit_style(PILL_BORDER, ACCENT))

    def clear_name_error(self, *_):
        if self.editing_name and self.name_feedback.isVisible():
            self.name_feedback.setVisible(False)
            self.name_edit.setStyleSheet(self._name_edit_style(PILL_BORDER, ACCENT))

    def save_sync_name(self, event=None):
        """只替换当前项目名称，沿用设置存储的格式、重名和并发写入校验。"""
        project = self.active_project()
        if not self.editing_name or self.busy or project is None:
            return
        name = self.name_edit.text().strip()
        if project.name != name:
            projects = [replace(item, name=name) if item.path == project.path else item
                        for item in self.settings.projects]
            candidate = replace(self.settings, projects=projects)
            try:
                self.save_settings(candidate)
            except (SyncError, OSError, ValueError) as error:
                self.show_name_error(str(error))
                return
            self.settings = candidate
            self.render_project_list()
        self.finish_name_edit()

    def finish_name_edit(self, event=None):
        """退出编辑时从已保存的项目恢复显示，失败的草稿不会进入同步任务。"""
        self.editing_name = False
        project = self.active_project()
        self.sync_name = project.name if project is not None else ""
        self.name_button.setText(self.sync_name)
        self.name_edit.setVisible(False)
        self.name_actions.setVisible(False)
        self.name_feedback.setVisible(False)
        self.name_button.setVisible(True)
        self.name_pencil_wrap.setVisible(True)
        self.fit_sync_name()
        self.name_button.setFocus(Qt.FocusReason.TabFocusReason)

    def leave_name_editor(self):
        """切换项目或启动任务前，既不能误用旧包名，也不能因失焦自动保存草稿。"""
        if not self.editing_name:
            return True
        project = self.active_project()
        if self.name_edit.text() == (project.name if project is not None else ""):
            self.finish_name_edit()
            return True
        self.show_name_error("请先保存或取消对同步名称的修改。")
        return False

    def fit_sync_name(self):
        """只截短静态标签，给铅笔或确认按钮留出位置，编辑框始终持有完整值。"""
        if not hasattr(self, "name_area"):
            return
        available = self.name_area.width()
        if self.editing_name:
            actions_width = self.name_actions.sizeHint().width()
            width = min(260, max(60, available - actions_width - 44))
            if self.name_edit.width() != width:
                self.name_edit.setFixedWidth(int(width))
        else:
            needed = self._measure(self.sync_name, self.fonts.pill_font) + 24
            width = min(max(80, available - 30), max(128, needed))
            width = max(44, width)
            if self.name_button.width() != width:
                self.name_button.setFixedWidth(int(width))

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

    def open_connection_settings(self):
        """打开当前生效的连接设置（项目自定义或默认全局），并直接聚焦站点地址。"""
        project = self.active_project()
        if project is not None and project.connection is not None:
            self.show_settings(project, focus_field="connection")
        else:
            self.show_settings(focus_field="connection")

    # ------------------------------------------------------------------ 设置与探测
    def restore_settings(self):
        try:
            self.settings = self.settings_store.load()
        except (SyncError, OSError, ValueError) as error:
            self.set_status("读取本机设置失败", failed=True)
            self.write_log(str(error), failed=True)
            return
        self.ready = True
        if not self.active_project() and self.settings.projects:
            self.settings = replace(self.settings, selected=self.settings.projects[0].path)
        self.refresh_project(refresh_all=True)
        if self.settings.projects:
            self.project_list.focus_selected()
        else:
            self.add_button.setFocus(Qt.FocusReason.TabFocusReason)

    def active_project(self):
        return next((project for project in self.settings.projects if project.path == self.settings.selected), None)

    def render_project_list(self):
        """只筛选可见项目，不改动已保存的项目列表与当前选择。"""
        folders = [Path(project.path).name or project.name for project in self.settings.projects]
        counts = Counter(folder.casefold() for folder in folders)
        query = self.project_query.strip().casefold()
        self.project_count_text = str(len(self.settings.projects))
        self.count_label.setText(self.project_count_text)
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
            self.project_list.set_empty("")
        else:
            self.project_list.set_empty(
                "没有匹配的项目。" if self.settings.projects else "点击右上角「＋」选择项目目录。"
            )

    def _refresh_project_types(self):
        """打开时核对其余项目，选中项目由本次完整检查处理。"""
        projects = list(self.settings.projects)
        for index, item in enumerate(projects):
            if item.path == self.settings.selected:
                continue
            try:
                _, kind = detect_project(item.path, saved=True)
            except (SyncError, OSError, ValueError, RuntimeError):
                continue
            if item.kind != kind:
                projects[index] = replace(item, kind=kind)
        if projects != self.settings.projects:
            self.settings = replace(self.settings, projects=projects)
            self._schedule_save()
        self.render_project_list()

    def _cancel_probe(self):
        """已启动的只读检查可以自行结束，撤销轮询后不再接收它的结果。"""
        self._probe_timer.stop()
        self._dim_timer.stop()
        if self._probe is not None:
            self._probe.cancel()
            self._probe = None

    def refresh_project(self, *, refresh_all=False, background=False):
        """切换和手动刷新先显示本机信息。任务收尾仍需立即取得实际分支和项目类型。"""
        if not self.leave_name_editor():
            return
        self.branch_menu.close()
        self._cancel_probe()
        self.hide_banner()
        if refresh_all:
            self._refresh_project_types()
        project = self.active_project()
        if project is None:
            self._render_project(None)
            self._show_project_state("", "")
            return

        if background:
            # Git 子进程创建期间可能短暂占用解释器，先提交界面变更再启动它。
            if project.kind == KIND_FOLDER:
                self._probe = self._probes.submit(inspect_project, project.path, project.kind)
            self._render_project(project)
            if self._probe is not None and self._probe.done():
                self._poll_probe()
                return
            # 禁用立即生效，仅在检查较慢时切换为灰色，避免来回闪烁。
            self._dim_timer.start(150)
            self._show_project_state("", "", checking=True)
            self._probe_timer.start(8)
            if self._probe is None:
                self._probe = self._probes.submit(inspect_project, project.path, project.kind)
        else:
            self._apply_probe(*inspect_project(project.path, project.kind), render=True)

    def _poll_probe(self):
        """仅在界面线程读取最新 Future，同一路径 A→B→A 也不会复用旧请求。"""
        if self._probe is None or not self._probe.done():
            self._probe_timer.start(8)
            return
        probe = self._probe
        self._cancel_probe()
        try:
            result = probe.result()
        except Exception:
            # 后台异常也必须结束检查态，并保持同步不可用。
            result = self.kind, "", "项目检查失败，请刷新后重试。"
        self._apply_probe(*result)

    def _dim_actions(self):
        if self._probe is not None and not self._probe.done():
            self.set_busy(self.busy)

    def _apply_probe(self, kind, branch, failure, *, render=False):
        """只在首次展示或类型变化时重排详情，普通检查只更新分支和可用状态。"""
        project = self.active_project()
        if project is None:
            return
        if kind != project.kind:
            # 用户可能已改名或改过连接，只把探测得到的类型合并到最新设置。
            project = replace(project, kind=kind)
            projects = [project if item.path == project.path else item for item in self.settings.projects]
            self.settings = replace(self.settings, projects=projects)
            self._schedule_save()
            self.render_project_list()
            render = True
        if branch:
            self._branch_cache[project.path] = branch
        else:
            self._branch_cache.pop(project.path, None)
        if render:
            self._render_project(project)
        self._show_project_state(branch, failure)

    def _show_project_state(self, branch, failure, *, checking=False):
        """缓存仅供显示，任务和分支菜单只能使用本次检查确认的分支。"""
        project = self.active_project()
        self.branch = branch
        self.target_ready = bool(project and not checking and not failure)
        display = branch
        if project is None:
            self.status_pill.setVisible(False)
        elif checking:
            if self.kind == KIND_GIT:
                display = self._branch_cache.get(project.path, "")
            self.set_status("正在检查…")
        elif failure:
            self.set_status("当前文件夹不可同步" if self.kind == KIND_FOLDER else "当前仓库不可同步", failed=True)
            self.write_log(failure, failed=True)
        else:
            self.set_status("文件夹已就绪" if self.kind == KIND_FOLDER else "仓库已就绪", completed=True)
        self.branch_text = display
        self.branch_button.setText(display)
        self.branch_button.setVisible(bool(display))
        self.set_busy(self.busy)

    def _render_project(self, project):
        """项目或类型变化时更新静态信息，后台返回分支时不重复排版整页。"""
        self.kind = kind = project.kind if project else KIND_GIT
        name = (Path(project.path).name or project.name) if project else ""
        self.title = name or ("选择项目" if project is None else project.name)
        self.repo_path = project.path if project else ""
        if not self.editing_name:
            self.sync_name = project.name if project else ""
            self.name_button.setText(self.sync_name)
        self.title_label.setText(self.title)
        prefix, leaf = self._split_local_path(self.repo_path)
        self.repo_prefix_label.setText(prefix)
        self.repo_leaf_label.setText(leaf)
        if project is None:
            for container in (self.detail_container, self.actions_container, self.hint_container):
                container.setVisible(False)
            self.meta_summary = ""
            self.meta_label.setText("")
            self.target_path = ""
            self.target_prefix_label.setText("")
            self.target_leaf_label.setText("")
            self.connection_summary = ""
            self.connection_label.setText("")
            self.breadcrumb = "项目管理"
            self.breadcrumb_label.setText(self.breadcrumb)
            self.empty_state.set_sub("点击侧栏的「＋」选择目录，自动识别 Git 仓库或普通文件夹")
            self.fit_sync_name()
            return

        for container in (self.detail_container, self.actions_container, self.hint_container):
            container.setVisible(True)
        folder_mode = kind == KIND_FOLDER
        self.repo_title = "本地文件夹" if folder_mode else "本地仓库"
        self.repo_subtitle = "普通文件目录" if folder_mode else "Git 工作目录"
        self.repo_title_label.setText(self.repo_title)
        self.repo_subtitle_label.setText(self.repo_subtitle)
        self.hint_text = (
            "直接打包文件夹中的现有文件；拉取时覆盖同名文件并保留其他文件" if folder_mode
            else "仅上传当前分支已提交到 Git 的历史；拉取校验摘要后仅允许快进更新"
        )
        self.hint_label.setText(self.hint_text)
        connection = project.connection or self.settings.default
        source = "项目自定义设置" if project.connection else "使用默认 ZFile 设置"
        storage = connection.storage.strip("/")
        folder = connection.folder if connection.folder.startswith("/") else "/" + connection.folder
        self.target_path = f"{connection.site.strip().rstrip('/')}/{storage}{folder}"
        target_prefix, target_leaf = self._split_target_url(self.target_path)
        self.target_prefix_label.setText(target_prefix)
        self.target_leaf_label.setText(target_leaf)
        self.connection_summary = source
        self.connection_label.setText(source)
        # 元信息只展示真实配置：公共目录没有账号时不补任何内容。
        meta_parts = ["Git 仓库", "单分支 bundle 同步"] if kind == KIND_GIT else ["普通文件夹", "zip 打包同步"]
        if connection.username:
            meta_parts.append(f"账号 {connection.username}")
        self.meta_summary = "  ·  ".join(meta_parts)
        self.meta_label.setText(self.meta_summary)
        empty_hint = f"点击「{self.upload_label()}」或「{self.pull_label()}」后，进度与结果将显示在这里"
        self.empty_state.set_sub(empty_hint)
        refresh_text = "刷新仓库" if kind == KIND_GIT else "刷新文件夹"
        if self.refresh_button.text() != refresh_text:
            self.refresh_button.setText(refresh_text)
        if not self.busy:
            if self.upload_button.text() != self.upload_label():
                self.upload_button.setText(self.upload_label())
            if self.pull_button.text() != self.pull_label():
                self.pull_button.setText(self.pull_label())
        self.breadcrumb = f"项目管理  /  {self.title}"
        self.breadcrumb_label.setText(self.breadcrumb)
        self.fit_sync_name()

    def _update_clear_log_state(self):
        has_logs = bool(self.project_logs.get(self.settings.selected))
        self.clear_log_button.setEnabled(has_logs and not self.busy)

    def set_busy(self, busy):
        self.busy = busy
        if busy:
            self.branch_menu.close()
            self.stop_button.setVisible(True)
            self.stop_button.setEnabled(not self.stopping)
        else:
            self.stop_button.setVisible(False)
        can_edit = self.ready and not busy
        has_project = self.active_project() is not None
        self.nav_button.setEnabled(can_edit)
        self.add_button.setEnabled(can_edit)
        self.default_button.setEnabled(can_edit)
        self.search.edit.setEnabled(can_edit)
        self.search.update()
        self.project_list.set_enabled(can_edit)
        self.project_button.setEnabled(can_edit and has_project)
        self.refresh_button.setEnabled(can_edit and has_project)
        self.branch_button.setEnabled(can_edit and bool(self.branch))
        self.settings_link.setEnabled(can_edit)
        focusable = can_edit and has_project
        cursor = Qt.CursorShape.PointingHandCursor if focusable else Qt.CursorShape.ArrowCursor
        self.name_button.setCursor(cursor)
        self.name_pencil.setCursor(cursor)
        self.name_pencil.hover_color = ACCENT if focusable else None
        if self._name_focusable != focusable:
            self._name_focusable = focusable
            self.name_button.setEnabled(focusable)
        copy_cursor = Qt.CursorShape.PointingHandCursor if has_project else Qt.CursorShape.ArrowCursor
        self.repo_copy_btn.setCursor(copy_cursor)
        self.url_open_btn.setCursor(copy_cursor)
        self.repo_copy_btn.hover_color = ACCENT if has_project else None
        self.url_open_btn.hover_color = ACCENT if has_project else None
        self._update_clear_log_state()
        target_ready = can_edit and self.target_ready
        checking = self._dim_timer.isActive()
        for button in (self.upload_button, self.pull_button, self.branch_button):
            button.set_keep_enabled_look(checking)
            button.update()
        self.upload_button.setEnabled(target_ready)
        self.pull_button.setEnabled(target_ready)
        self.branch_button.setEnabled(can_edit and bool(self.branch))

    # ------------------------------------------------------------------ 日志与状态
    def write_log(self, text="", *, reset=False, failed=False):
        """按所选项目保存本次打开期间的真实日志，切换项目时不混入别的仓库。"""
        key = self.settings.selected
        if reset:
            self.project_logs[key] = []
        entries = self.project_logs.setdefault(key, [])
        if text:
            entries.append((datetime.now().astimezone().strftime("%H:%M:%S"), text, failed, self.branch))
        render = (key, tuple(entries)) if entries else ()
        if not reset and render == self._log_render:
            return
        self._log_render = render
        self.log_view.set_entries(entries)
        if entries:
            self.log_stack.setCurrentWidget(self.log_view)
        else:
            self.log_stack.setCurrentWidget(self.empty_state)
        self._update_clear_log_state()

    def reveal_log_end(self):
        if self.log_stack.currentWidget() is self.log_view:
            self.log_view.follow_end()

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
        if view == self._status_view and self.status_pill.isVisible():
            return
        self._status_view = view
        self.status_pill.set_colors(fill, border)
        self.status_label.setColor(foreground)
        self.status_label.setText(text)
        self.status_dot.set_color(dot)
        if not self.status_pill.isVisible():
            self.status_pill.setVisible(True)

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
        self.banner_title.setColor(foreground)
        self.banner_title.setText(icon + title)
        self.banner_message = caption
        self.banner_caption.setColor(caption_color)
        self.banner_caption.setText(caption)
        self.banner_container.setVisible(True)

    def hide_banner(self):
        if hasattr(self, "banner_container") and self.banner_container.isVisible():
            self.banner_container.setVisible(False)

    def show_success_notice(self, label, project, branch, elapsed):
        """成功提醒停留三秒，不创建模态窗口、不抢焦点，后续操作可立即继续。"""
        self.dismiss_success_notice()
        notice = RoundedPanel(self.content, background=BACKGROUND, fill=SUCCESS_FILL,
                              border=SUCCESS_BORDER, padding=14, radius=12)
        layout = QVBoxLayout(notice)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(0)
        title = plain_label(f"✓  {label}成功", self.fonts.section_font, "#137a3d", notice)
        layout.addWidget(title)
        layout.addSpacing(5)
        # 浮层只省略展示文本，完整项目和分支继续保留在同步日志中。
        details = [ellipsize(f"项目：{project}", self.body_font, 360)]
        if branch:
            details.append(ellipsize(f"分支：{branch}", self.body_font, 360))
        if elapsed is not None:
            details.append(f"用时：{elapsed:.1f} 秒")
        detail_label = plain_label("\n".join(details), self.body_font, "#137a3d", notice)
        layout.addWidget(detail_label)
        notice.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        notice.adjustSize()
        self.success_notice = notice
        self._place_success_notice()
        notice.show()
        notice.raise_()
        self._notice_timer.start(3000)

    def _place_success_notice(self):
        notice = self.success_notice
        if notice is None or not hasattr(self, "content"):
            return
        notice.adjustSize()
        x = max(0, self.content.width() - notice.width() - 22)
        y = max(0, self.content.height() - notice.height() - 22)
        notice.move(x, y)

    def dismiss_success_notice(self):
        """替换提醒、开始新任务或关闭窗口时，一并回收浮层和旧计时器。"""
        if self._notice_timer.isActive():
            self._notice_timer.stop()
        if self.success_notice is not None:
            self.success_notice.setParent(None)
            self.success_notice.deleteLater()
            self.success_notice = None

    # ------------------------------------------------------------------ 项目操作
    def add_project(self):
        if not self.ready or self.busy or not self.leave_name_editor():
            return
        self.branch_menu.close()
        selected = QFileDialog.getExistingDirectory(
            self, "选择项目目录", str(Path.home()), QFileDialog.Option.ShowDirsOnly,
        )
        if not selected:
            return
        try:
            target, kind = detect_project(selected)
            if kind == KIND_GIT:
                require_repository_root(target)
        except (SyncError, OSError, ValueError) as error:
            self.set_status("添加项目失败", failed=True)
            self.write_log(str(error), failed=True)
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
        elif stored.kind != kind:
            projects = [replace(item, kind=kind) if item is stored else item for item in projects]
        if self.save_project_choice(replace(self.settings, projects=projects, selected=stored.path), reveal=True):
            self.project_list.focus_selected()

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
            parent.accept()
        # 已移除项目的会话日志不再保留，避免残留在内存中。
        self.project_logs.pop(project.path, None)
        self._branch_cache.pop(project.path, None)
        self.set_status(f"已从列表移除「{folder}」，本地文件夹未改动。", completed=True)
        if parent is None:
            if remaining:
                self.project_list.focus_selected()
            else:
                self.add_button.setFocus(Qt.FocusReason.TabFocusReason)

    def confirm_remove_project(self, project, folder, *, parent=None):
        """移除确认框：明确只清列表，本地文件夹、共享目录和已上传的同步包都不受影响。"""
        dialog = QDialog(parent or self)
        dialog.setWindowTitle("移除项目")
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setModal(True)
        dialog.setStyleSheet(f"QDialog {{ background-color: {BACKGROUND}; }}")
        dialog.setFixedWidth(504)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(0)
        heading = plain_label(f"从项目列表移除「{folder}」？", self.fonts.section_font, INK, dialog, wrap=True)
        heading.setFixedWidth(460)
        layout.addWidget(heading)
        layout.addSpacing(6)
        path_label = plain_label(project.path, self.fonts.body_font, MUTED, dialog, wrap=True)
        path_label.setFixedWidth(460)
        path_label.setToolTip(project.path)
        layout.addWidget(path_label)
        layout.addSpacing(10)
        explanation = plain_label(
            "只移除本机项目列表中的记录，不会删除本地文件夹、共享目录或已上传的同步包；"
            "路径失效的项目也可以这样清理，之后重新添加同一路径即可恢复。",
            self.fonts.body_font, MUTED, dialog, wrap=True,
        )
        explanation.setFixedWidth(460)
        layout.addWidget(explanation)
        layout.addSpacing(16)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addStretch(1)
        cancel_button = AppButton("取消", self.styles["TButton"], dialog)
        cancel_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        remove_button = AppButton("从列表移除", self.styles["Stop"], dialog)
        remove_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        chosen = []
        cancel_button.clicked.connect(dialog.reject)
        remove_button.clicked.connect(lambda: (chosen.append(True), dialog.accept()))
        row.addWidget(cancel_button)
        row.addWidget(remove_button)
        layout.addLayout(row)
        dialog.adjustSize()
        # 默认焦点留在取消上，回车不会直接移除项目。
        cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)
        dialog.exec()
        return bool(chosen)

    def choose_branch(self, anchor=None):
        """在分支选择器下方展开本地分支下拉列表，点选即由后台进程执行 git checkout。"""
        # 信号可能附带按钮勾选状态，只接受真实控件作为展开锚点。
        if anchor is not None and not hasattr(anchor, "mapTo"):
            anchor = None
        self.branch_menu.choose(anchor)

    def focus_branch_trigger(self):
        if not self.busy:
            self.branch_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def select_project(self, path):
        """鼠标和键盘切换只更新当前选择，合并连续切换产生的配置写入。"""
        if not self.ready or self.busy or not self.leave_name_editor():
            return
        if path != self.settings.selected and any(project.path == path for project in self.settings.projects):
            self.settings = replace(self.settings, selected=path)
            self._schedule_save()
            self.render_project_list()
            self.write_log()
            self.project_list.focus_row(path)
            self.refresh_project(background=True)

    def _schedule_save(self):
        """连续操作只保存最后一次选择，关闭窗口时提前写入。"""
        self._save_timer.start(300)

    def save_settings(self, candidate):
        """显式保存已包含最新选择，成功后取消多余的定时写入。"""
        self.settings_store.save(candidate)
        self._save_timer.stop()

    def _flush_selection(self, *, exiting=False):
        """按写入时的最新设置保存，沿用文件锁和并发修改保护。"""
        try:
            self.settings_store.save(self.settings)
        except (SyncError, OSError, ValueError) as error:
            message = f"未能保存最近的项目选择或类型。{error}"
            if exiting:
                # 退出时日志即将消失，保留原配置并明确提示写入失败。
                QMessageBox.warning(self, "保存项目选择失败", message)
            else:
                self.write_log(message, failed=True)

    def save_project_choice(self, candidate, *, reveal=False):
        """添加或移除项目必须先保存成功，再替换窗口内的项目列表。"""
        try:
            self.save_settings(candidate)
        except (SyncError, OSError, ValueError) as error:
            self.render_project_list()
            self.set_status("保存项目列表失败", failed=True)
            self.write_log(str(error), failed=True)
            return False
        self.settings = candidate
        # 仅添加项目时清掉旧筛选，连续切换搜索结果时保留列表位置。
        if self.project_query and (reveal or not candidate.projects):
            self.project_query = ""
            self.search.edit.blockSignals(True)
            self.search.edit.clear()
            self.search.edit.blockSignals(False)
            self.update_search_hint()
            self.render_project_list()
        else:
            self.render_project_list()
        self.write_log()
        self.refresh_project()
        return True

    def show_settings(self, project=None, *, focus_field=None):
        show_settings(self, project, focus_field=focus_field)

    # ------------------------------------------------------------------ 同步任务
    def switch_branch(self, branch):
        """在后台进程执行 git checkout，不阻塞窗口，完成后刷新项目状态。"""
        project = self.active_project()
        if (
            self.busy or not self.ready or not self.target_ready or not project or project.kind != KIND_GIT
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
        self._poll_label = label
        self._result_timer.start(100)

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
        self.upload_button.setText("正在上传…" if action == "upload" else self.upload_label())
        self.pull_button.setText("正在拉取…" if action == "pull" else self.pull_label())
        self.set_status(f"正在{label}…")
        detail = f"{project.name} · {self.branch}" if self.branch else project.name
        self.write_log(f"开始{label}  {detail}")
        try:
            self.worker = SyncWorker(action, project, self.branch, connection)
            self.events = self.worker.events
        except (OSError, ValueError):
            self.events.put((EVENT_ERROR, "无法启动同步进程，请点击重试。"))
        self._poll_label = label
        self._result_timer.start(100)

    def stop(self):
        """点击后立即终止同步，并忽略取消期间到达的旧进度和完成事件。"""
        if not self.busy or self.stopping:
            return
        self.stopping = True
        self.stop_button.setEnabled(False)
        self.set_status("正在停止…")
        if self.worker is not None:
            self.worker.stop()
        else:
            self.events.put((EVENT_STOPPED, ""))

    def _poll_results_tick(self):
        label = self._poll_label
        try:
            while True:
                event, message = self.events.get_nowait()
                if event == EVENT_STOP_ERROR:
                    self.stopping = False
                    self.closing = False
                    self.stop_button.setEnabled(True)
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
                    elif completed_kind == KIND_FOLDER and label == "上传":
                        caption = "文件夹包和校验说明已上传，可在另一台电脑拉取。"
                    elif completed_kind == KIND_FOLDER:
                        caption = "已按远端覆盖同名文件；本地其他文件保留。"
                    else:
                        caption = "上传仅包含已提交代码；两端使用相同的同步名称和分支。"
                    self.show_result_banner("success", result, caption)
                elif event == EVENT_ERROR:
                    self.show_result_banner("error", result, "详细错误见下方同步日志。")
                else:
                    if completed_kind == KIND_FOLDER:
                        caption = "已停止同步。请核对文件夹内容后再操作。"
                    else:
                        caption = ("已终止本次分支切换；请确认仓库状态。" if label == "切换分支"
                                   else "已终止本次同步；重新操作前请确认仓库状态。")
                    self.show_result_banner("stopped", result, caption)
                if self.worker is not None:
                    try:
                        self.worker.cleanup()
                    except OSError:
                        # 文件被其他程序占用时仍需恢复窗口，不能把已完成的传输误报为失败。
                        self.write_log("临时文件未清理，请确认文件未被其他程序占用。", failed=True)
                    self.worker = None
                self.stopping = False
                self.set_busy(False)
                self.render_project_list()
                # 目录类型已改变时不能把另一种传输标成刚才操作的重试。
                retry = event == EVENT_ERROR and completed_kind == self.kind
                self.upload_button.setText(
                    "重试上传" if retry and label == "上传" else self.upload_label(),
                )
                self.pull_button.setText(
                    "重试拉取" if retry and label == "拉取" else self.pull_label(),
                )
                if self.closing:
                    self.close()
                    return
                QTimer.singleShot(0, self.reveal_log_end)
                if event == EVENT_DONE:
                    # 回收任务并恢复按钮后显示非阻塞提醒；停止和退出不提示成功。
                    self.show_success_notice(label, completed_project, completed_branch, elapsed)
                return
        except Empty:
            self._result_timer.start(100)

    # ------------------------------------------------------------------ 退出流程
    def begin_quit(self):
        """应用菜单退出时与窗口关闭使用同一清理流程。"""
        if self._shutting_down:
            return
        if self.busy:
            self.closing = True
            self.stop()
        else:
            self.close()

    def prepare_exit(self):
        if self._exiting_done:
            return
        self._exiting_done = True
        self.dismiss_success_notice()
        self.branch_menu.close()
        self._cancel_probe()
        self._result_timer.stop()
        self._probes.shutdown(wait=False, cancel_futures=True)
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._flush_selection(exiting=True)
        self._shutting_down = True

    def cleanup_on_exit(self):
        """事件循环结束时回收可能仍在运行的同步子进程。"""
        if self.worker is not None:
            try:
                self.worker.terminate()
                self.worker.cleanup()
            except OSError:
                pass
            self.worker = None

    def closeEvent(self, event):
        if self._shutting_down:
            event.accept()
            return
        if self.busy:
            self.closing = True
            self.stop()
            event.ignore()
            return
        self.prepare_exit()
        event.accept()


def main():
    try:
        ensure_runtime()
    except RuntimeError as error:
        report_startup_error(str(error))
        return 1
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    application = QApplication.instance()
    if application is None:
        application = SyncApplication(sys.argv[:1])
    application.setApplicationName("ZFile 代码同步")
    application.setQuitOnLastWindowClosed(True)
    app = SyncApp()
    if isinstance(application, SyncApplication):
        application.sync_app = app
    application.aboutToQuit.connect(app.cleanup_on_exit)
    app.show()
    app.raise_()
    app.activateWindow()
    try:
        return int(application.exec())
    finally:
        app.cleanup_on_exit()


if __name__ == "__main__":
    sys.exit(main())
