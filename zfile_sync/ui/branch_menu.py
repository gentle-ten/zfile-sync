"""分支下拉浮层：搜索、键盘选择、自适应高度与收起条件。"""

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QFontMetricsF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from zfile_sync.core.errors import SyncError
from zfile_sync.infra.git import list_local_branches
from zfile_sync.services.repository import require_repository_root
from zfile_sync.ui.theme import ACCENT, BORDER, INK, MENU_BORDER, MENU_FIELD, MUTED, PANEL, TINT
from zfile_sync.ui.widgets import (
    AppButton, PopupPanel, ScrollArea, SearchEdit, bind_tooltip, ellipsize, make_style, plain_label,
)


class BranchMenu(QObject):
    """贴着触发控件展开的分支浮层；状态由本对象持有，窗口只提供当前分支与切换回调。"""

    ROW_GAP = 2
    MAX_VISIBLE = 8

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.panel = None
        self.anchor = None
        self.buttons = []
        self.visible = []
        self.scroll = None
        self.list_content = None
        self.list_layout = None
        self.search = None
        self.empty_label = None
        self.active = 0
        self.branches = []
        self.menu_width = 0
        self.text_width = 0
        self.row_height = 34
        self.caption_height = 18
        self.reveal_timer = None

    @property
    def is_open(self):
        """当前是否有浮层正在显示。"""
        return self.panel is not None

    def choose(self, anchor=None):
        """在分支选择器下方展开本地分支下拉列表，点选即由后台进程执行 git checkout。"""
        project = self.app.active_project()
        if not self.app.ready or self.app.busy or not project or not self.app.branch or not self.app.leave_name_editor():
            return
        anchor = self.app.branch_button if anchor is None or not hasattr(anchor, "mapTo") else anchor
        if self.panel is not None:
            same_anchor = self.anchor is anchor
            self.close()
            if same_anchor:
                return
        try:
            branches = list_local_branches(require_repository_root(project.path))
        except (SyncError, OSError, ValueError) as error:
            self.app.set_status("读取本地分支失败", failed=True)
            self.app.write_log(str(error), failed=True)
            return
        if not branches:
            self.app.set_status("没有可切换的本地分支", failed=True)
            self.app.write_log("仓库中还没有本地分支，请先在 Git 中创建分支。", failed=True)
            return
        self.open(anchor, branches)

    def open(self, anchor, branches):
        """贴着触发控件展开：顶部搜索框实时筛选，当前分支打勾，点选或回车切换。"""
        menu_padding = 12
        overflowing = len(branches) > self.MAX_VISIBLE
        scroll_width = 11 if overflowing else 0
        fixed_width = 64
        width_cap = 440
        font = self.app.body_font
        metrics = QFontMetricsF(font)
        cap_text = width_cap - 2 * menu_padding - scroll_width - fixed_width
        widest = max(metrics.horizontalAdvance(ellipsize(branch, font, cap_text)) for branch in branches)
        needed = 2 * menu_padding + scroll_width + fixed_width + widest
        anchor_width = anchor.width() if anchor is not None and hasattr(anchor, "width") else 0
        inner_width = int(max(220, min(width_cap, max(needed, anchor_width))))
        self.menu_width = inner_width
        self.text_width = max(120, inner_width - 2 * menu_padding - scroll_width - fixed_width)
        self.branches = list(branches)
        self.row_height = max(30, int(metrics.height() + 14))
        self.caption_height = int(QFontMetricsF(self.app.menu_caption_font).height() + 2)

        panel = PopupPanel(self.app.root, fill=PANEL, border=MENU_BORDER,
                           padding=menu_padding, radius=12)
        panel.set_closed_callback(self._on_panel_closed)
        layout = panel.layout()
        self.search = SearchEdit(
            panel, placeholder="搜索分支", fill=MENU_FIELD, border=BORDER, radius=10,
            height=38, font=font, hint_color="#77718a", pad_left=10,
        )
        self.search.edit.textChanged.connect(self._on_query_changed)
        self.search.edit.installEventFilter(self)
        layout.addWidget(self.search)

        layout.addSpacing(8)
        caption_row = QWidget(panel)
        caption_layout = QHBoxLayout(caption_row)
        caption_layout.setContentsMargins(10, 0, 0, 0)
        caption_layout.setSpacing(0)
        caption = plain_label("本地分支", self.app.menu_caption_font, MUTED, caption_row)
        caption_layout.addWidget(caption)
        caption_row.setFixedHeight(self.caption_height)
        layout.addWidget(caption_row)
        layout.addSpacing(2)

        self.scroll = ScrollArea(panel, thumb="#d8d2ea", active="#bdb3dd", width=8)
        self.list_content = QWidget(self.scroll)
        self.list_content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.list_layout = QVBoxLayout(self.list_content)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(self.ROW_GAP)
        self.scroll.setWidget(self.list_content)
        layout.addWidget(self.scroll, 1)

        self.empty_label = plain_label("没有匹配的分支。", self.app.small_font, MUTED, self.list_content)
        self.empty_label.setContentsMargins(10, 6, 10, 6)
        self.empty_label.setVisible(False)

        self.panel = panel
        self.anchor = anchor
        self.buttons = []
        self.visible = []
        self._rebuild()
        self.show_below()
        return panel

    def _on_panel_closed(self):
        """用户点击浮层外部或切换应用时，Qt 自动收起浮层并清理状态。"""
        panel = self.panel
        if panel is None:
            return
        self._clear_state()
        panel.deleteLater()

    def _clear_state(self):
        if self.reveal_timer is not None:
            self.reveal_timer.stop()
            self.reveal_timer = None
        self.panel = None
        self.anchor = None
        self.buttons = []
        self.visible = []
        self.scroll = None
        self.list_content = None
        self.list_layout = None
        self.search = None
        self.empty_label = None

    def _height_for(self, rows):
        return int(2 * 12 + 38 + 8 + self.caption_height + 2
                   + rows * (self.row_height + self.ROW_GAP))

    def _on_query_changed(self, *_):
        self._rebuild()

    def _clear_rows(self):
        for button in self.buttons:
            button.setParent(None)
            button.deleteLater()
        self.buttons = []
        self.visible = []
        if self.empty_label is not None:
            self.empty_label.setVisible(False)

    def _rebuild(self):
        if self.panel is None or self.list_layout is None:
            return
        query = self.search.edit.text().strip().casefold()
        filtered = [branch for branch in self.branches if not query or query in branch.casefold()]
        self._clear_rows()
        self.visible = filtered
        # 未输入关键词时默认停在当前分支；有筛选时停在第一条匹配上。
        self.active = (
            filtered.index(self.app.branch) if not query and self.app.branch in filtered else 0
        )
        if not filtered:
            self.empty_label.setVisible(True)
            self.list_layout.addWidget(self.empty_label)
        elif self.empty_label is not None:
            self.empty_label.setVisible(False)
            self.list_layout.removeWidget(self.empty_label)
        for index, branch in enumerate(filtered):
            current = branch == self.app.branch
            label_text = ellipsize(branch, self.app.body_font, self.text_width)
            style = make_style(
                fill=PANEL, border=PANEL, text=INK, hover=TINT, pressed=TINT,
                hover_border=PANEL, font=self.app.body_font, radius=8, height=self.row_height,
                padding=(10, 32), align="left", focus_border=ACCENT,
                icon="branch", icon_size=15, icon_color=ACCENT if current else MUTED,
                icon_hover_color=ACCENT if current else MUTED, icon_gap=7,
                elide=True, check_color=ACCENT if current else None,
            )
            button = AppButton(label_text, style, self.list_content)
            button.setToolTip(f"{branch}\n点击切换本地分支" if not current else f"{branch}\n当前分支")
            button.clicked.connect(lambda _checked=False, value=branch: self.pick(value))
            button.installEventFilter(self)
            if label_text != branch:
                bind_tooltip(button, lambda value=branch: value)
            self.list_layout.addWidget(button)
            self.buttons.append(button)
        rows = max(1, min(len(filtered), self.MAX_VISIBLE))
        list_height = rows * (self.row_height + self.ROW_GAP)
        self.scroll.setFixedHeight(list_height)
        if self.panel is not None:
            height = self._height_for(rows)
            panel = self.panel
            # 筛选后自动收缩高度，保持左上角与触发控件对齐。
            x, y = panel.x(), panel.y()
            panel.setFixedSize(self.menu_width, height)
            if panel.isVisible():
                panel.setGeometry(x, y, self.menu_width, height)
        self.scroll.verticalScrollBar().setValue(0)
        QTimer.singleShot(0, self._reveal_active)

    def show_below(self):
        """计算相对主窗口的位置并显示浮层，焦点交给分支搜索框。"""
        panel = self.panel
        if panel is None:
            return
        root = self.app.root
        anchor = self.anchor
        menu_width = self.menu_width
        rows = max(1, min(len(self.visible), self.MAX_VISIBLE))
        menu_height = self._height_for(rows)
        root_width = max(root.width(), menu_width + 24)
        root_height = max(root.height(), menu_height + 24)
        if anchor is not None:
            origin = anchor.mapTo(root, QPoint(0, 0))
            ax, ay, aw, ah = origin.x(), origin.y(), anchor.width(), anchor.height()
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
        panel.setFixedSize(menu_width, menu_height)
        target_x = root.mapToGlobal(QPoint(x, y)).x()
        target_y = root.mapToGlobal(QPoint(x, y)).y()
        panel.setGeometry(target_x, target_y, menu_width, menu_height)
        panel.show()
        # macOS 首次显示 Qt.Popup 时系统会调整初始位置，显示后按目标坐标再校正一次。
        panel.setGeometry(target_x, target_y, menu_width, menu_height)
        panel.raise_()
        panel.activateWindow()
        self.search.edit.setFocus(Qt.FocusReason.PopupFocusReason)
        QTimer.singleShot(0, self._reveal_active)

    def close(self):
        """收起分支下拉列表并解除引用；调用方负责把焦点还给触发入口。"""
        panel, self.panel = self.panel, None
        self._clear_state()
        if panel is not None:
            panel.set_closed_callback(None)
            panel.close_silently()
            panel.deleteLater()

    def focus_search(self):
        if self.search is not None and self.search.edit is not None:
            self.search.edit.setFocus(Qt.FocusReason.BacktabFocusReason)
        return True

    def pick(self, branch):
        """点选分支：与当前分支相同则仅收起，否则交给后台进程执行 checkout。"""
        if self.panel is None:
            return
        self.close()
        if branch != self.app.branch:
            self.app.switch_branch(branch)
        else:
            self.app.focus_branch_trigger()

    def dismiss(self, event=None):
        self.close()
        self.app.focus_branch_trigger()
        return True

    def move(self, index):
        """方向键在分支行之间移动焦点，列表较长时把目标行滚入可见区域。"""
        if self.panel is None or not self.buttons:
            return True
        index = max(0, min(len(self.buttons) - 1, index))
        self.active = index
        self.buttons[index].setFocus(Qt.FocusReason.TabFocusReason)
        self._reveal(index)
        return True

    def _reveal_active(self):
        if self.panel is None or not self.buttons:
            return
        self._reveal(min(self.active, len(self.buttons) - 1))

    def _reveal(self, index):
        if self.scroll is None or index < 0 or index >= len(self.buttons):
            return
        self.scroll.ensureWidgetVisible(self.buttons[index], 0, 0)

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.KeyPress:
            return False
        key = event.key()
        if watched is getattr(self.search, "edit", None):
            if key == Qt.Key.Key_Down:
                if self.buttons:
                    self.move(self.active)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if self.visible and 0 <= self.active < len(self.visible):
                    self.pick(self.visible[self.active])
                return True
            if key == Qt.Key.Key_Escape:
                return self.dismiss()
            return False
        for index, button in enumerate(self.buttons):
            if watched is button:
                if key == Qt.Key.Key_Up:
                    if index == 0:
                        self.focus_search()
                    else:
                        self.move(index - 1)
                    return True
                if key == Qt.Key.Key_Down:
                    self.move(index + 1)
                    return True
                if key == Qt.Key.Key_Home:
                    self.move(0)
                    return True
                if key == Qt.Key.Key_End:
                    self.move(len(self.buttons) - 1)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.pick(self.visible[index])
                    return True
                if key == Qt.Key.Key_Escape:
                    return self.dismiss()
                break
        return False
