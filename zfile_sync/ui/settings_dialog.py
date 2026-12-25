"""设置弹窗：项目与默认 ZFile 设置的分组卡片、账号验证和底部固定操作栏。"""

import sys
from dataclasses import replace

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QSizePolicy,
    QVBoxLayout, QWidget,
)

from zfile_sync.core.errors import SyncError
from zfile_sync.core.models import Connection
from zfile_sync.ui.icons import IconWidget
from zfile_sync.ui.theme import (
    ACCENT, BORDER, DIALOG_BG, ERROR, ERROR_BORDER, ERROR_FILL, FOOTER_BG, INK,
    INPUT_BORDER, MUTED, PANEL,
)
from zfile_sync.ui.widgets import (
    AppButton, CheckItem, HLine, PasswordEntry, RoundedPanel, ScrollArea, ToggleSwitch,
    button_styles, configure_edit, plain_label,
)


class ClickableLabel(QLabel):
    """可点击的说明文字，用于开关旁的文案。"""

    clicked = Signal()

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


def _field(parent, font, text=""):
    edit = QLineEdit(text, parent)
    configure_edit(
        edit, font=font, height=36, fill=PANEL, border=INPUT_BORDER, radius=9,
        pad_left=10, pad_right=10, foreground=INK, focus_border=ACCENT,
    )
    return edit


def _label_row(parent, text, hint="", *, font, hint_font, bottom=3):
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, bottom)
    row.setSpacing(0)
    row.addWidget(plain_label(text, font, "#323443", parent))
    row.addStretch(1)
    if hint:
        row.addWidget(plain_label(hint, hint_font, MUTED, parent))
    return row


def show_settings(app, project=None, *, focus_field=None):
    if not app.ready or app.busy or not app.leave_name_editor():
        return
    app.branch_menu.close()
    previous_focus = QApplication.focusWidget()
    connection = (project.connection if project else None) or app.settings.default
    saved_login, saved_folder = "", ""
    credential_error = ""
    try:
        saved_login, saved_folder = app.credential_store.read(connection)
    except (SyncError, OSError, ValueError) as error:
        credential_error = f"无法读取已保存的密码。{error}"
    dialog_width = 586
    styles = button_styles(app.fonts)

    dialog = QDialog(app.root)
    dialog.setWindowTitle("项目设置" if project else "默认 ZFile 设置")
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setModal(True)
    dialog.setStyleSheet(f"QDialog {{ background-color: {DIALOG_BG}; }}")
    outer = QVBoxLayout(dialog)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)

    scroll = ScrollArea(dialog, thumb="#cbc7d4", active="#a9a4b6", width=7)
    scroll.setWidgetResizable(False)
    scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
    body = QWidget()
    body.setFixedWidth(dialog_width - 40)
    scroll.setWidget(body)
    body_layout = QVBoxLayout(body)
    body_layout.setContentsMargins(0, 16, 0, 14)
    body_layout.setSpacing(14)

    inherited_initial = bool(project and project.connection is None)
    account_initial = bool(connection.username)
    project_name_edit = None
    inherit_switch = None
    cards = []
    entries = []
    account_entries = []

    def add_card(title, subtitle="", right_layout=None):
        card = RoundedPanel(body, background=DIALOG_BG, fill=PANEL, border=BORDER,
                            padding=(22, 18), radius=13)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 12)
        head.setSpacing(8)
        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(2)
        title_box.addWidget(plain_label(title, app.dialog_title_font, INK, card))
        if subtitle:
            title_box.addWidget(plain_label(subtitle, app.brand_sub_font, MUTED, card))
        head.addLayout(title_box)
        head.addStretch(1)
        if right_layout is not None:
            head.addLayout(right_layout)
        layout.addLayout(head)
        body_layout.addWidget(card)
        cards.append(card)
        return card, layout

    if project:
        card, layout = add_card("项目", "设置同步包名称与连接继承方式")
        layout.addLayout(_label_row(
            card, "同步名称", "两端保持一致",
            font=app.field_label_font, hint_font=app.brand_sub_font, bottom=3,
        ))
        project_name_edit = _field(card, app.body_font, project.name)
        layout.addWidget(project_name_edit)
        layout.addSpacing(12)
        inherit_row = QHBoxLayout()
        inherit_row.setContentsMargins(0, 0, 0, 2)
        inherit_row.setSpacing(0)
        inherit_switch = ToggleSwitch(card, checked=inherited_initial, on_color=ACCENT, width=40, height=22)
        inherit_label = ClickableLabel("使用默认 ZFile 设置", card)
        inherit_label.setFont(app.body_font)
        inherit_label.setStyleSheet(f"color: {INK}; background: transparent;")
        inherit_label.clicked.connect(inherit_switch.click)
        inherit_row.addWidget(inherit_switch)
        inherit_row.addSpacing(9)
        inherit_row.addWidget(inherit_label)
        inherit_row.addStretch(1)
        layout.addLayout(inherit_row)

    local_tip = "密码和令牌以明文保存在本机" if sys.platform == "darwin" else ""
    card, layout = add_card("连接", local_tip if project and local_tip else "站点地址、存储源与共享目录")
    layout.addLayout(_label_row(
        card, "站点地址", font=app.field_label_font, hint_font=app.brand_sub_font,
    ))
    site_entry = _field(card, app.body_font, connection.site)
    layout.addWidget(site_entry)
    layout.addSpacing(12)
    site_grid = QGridLayout()
    site_grid.setContentsMargins(0, 0, 0, 0)
    site_grid.setHorizontalSpacing(12)
    site_grid.setVerticalSpacing(0)
    site_grid.setColumnStretch(0, 1)
    site_grid.setColumnStretch(1, 1)
    site_grid.addLayout(_label_row(
        card, "存储源", font=app.field_label_font, hint_font=app.brand_sub_font,
    ), 0, 0)
    site_grid.addLayout(_label_row(
        card, "共享目录", font=app.field_label_font, hint_font=app.brand_sub_font,
    ), 0, 1)
    storage_entry = _field(card, app.body_font, connection.storage)
    folder_entry = _field(card, app.body_font, connection.folder)
    site_grid.addWidget(storage_entry, 1, 0)
    site_grid.addWidget(folder_entry, 1, 1)
    layout.addLayout(site_grid)
    layout.addSpacing(12)
    layout.addLayout(_label_row(
        card, "共享目录密码", "网页文件夹访问密码，留空保留已存密码",
        font=app.field_label_font, hint_font=app.brand_sub_font,
    ))
    folder_password_entry = PasswordEntry(card, font=app.body_font, height=40)
    folder_password_entry.setText(saved_folder)
    layout.addWidget(folder_password_entry)
    layout.addSpacing(10)
    clear_item = CheckItem(
        "清除已保存的共享目录密码", font=app.label_font, background=PANEL,
        accent=ACCENT, foreground="#505364", parent=card,
    )
    layout.addWidget(clear_item, 0, Qt.AlignmentFlag.AlignLeft)
    entries.extend((site_entry, storage_entry, folder_entry, folder_password_entry, clear_item))

    account_switch = ToggleSwitch(checked=account_initial, on_color=ACCENT, width=40, height=22)
    account_state_label = ClickableLabel("已启用" if account_initial else "未启用")
    account_state_label.setFont(app.label_font)
    account_state_label.setStyleSheet("color: #5a5d6e; background: transparent;")
    account_state_label.clicked.connect(account_switch.click)
    account_header_right = QHBoxLayout()
    account_header_right.setContentsMargins(0, 0, 0, 0)
    account_header_right.setSpacing(8)
    account_header_right.addWidget(account_state_label, 0, Qt.AlignmentFlag.AlignVCenter)
    account_header_right.addWidget(account_switch, 0, Qt.AlignmentFlag.AlignVCenter)
    card, layout = add_card("账号验证", "公共目录可保持关闭；站点要求登录时开启", account_header_right)
    account_divider_wrap = QWidget(card)
    divider_layout = QVBoxLayout(account_divider_wrap)
    divider_layout.setContentsMargins(0, 0, 0, 14)
    divider_layout.setSpacing(0)
    account_divider = HLine("#f0f0f5", account_divider_wrap)
    divider_layout.addWidget(account_divider)
    layout.addWidget(account_divider_wrap)
    account_panel = QWidget(card)
    account_grid = QGridLayout(account_panel)
    account_grid.setContentsMargins(0, 0, 0, 0)
    account_grid.setHorizontalSpacing(12)
    account_grid.setVerticalSpacing(0)
    account_grid.setColumnStretch(0, 1)
    account_grid.setColumnStretch(1, 1)
    account_grid.addLayout(_label_row(
        account_panel, "ZFile 账号", font=app.field_label_font, hint_font=app.brand_sub_font,
    ), 0, 0)
    account_grid.addLayout(_label_row(
        account_panel, "登录密码", "留空保留",
        font=app.field_label_font, hint_font=app.brand_sub_font,
    ), 0, 1)
    username_entry = _field(account_panel, app.body_font, connection.username)
    login_entry = PasswordEntry(account_panel, font=app.body_font, height=40)
    login_entry.setText(saved_login)
    account_grid.addWidget(username_entry, 1, 0)
    account_grid.addWidget(login_entry, 1, 1)
    layout.addWidget(account_panel)
    account_entries.extend((username_entry, login_entry))

    error_panel = RoundedPanel(body, background=DIALOG_BG, fill=ERROR_FILL, border=ERROR_BORDER,
                               padding=(14, 10), radius=12)
    error_layout = QVBoxLayout(error_panel)
    error_layout.setContentsMargins(14, 10, 14, 10)
    error_layout.setSpacing(0)
    error_label = plain_label("", app.label_font, ERROR, error_panel, wrap=True)
    error_label.setFixedWidth(dialog_width - 40 - 44 - 28)
    error_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
    error_layout.addWidget(error_label)
    body_layout.addWidget(error_panel)
    body_layout.addStretch(1)

    footer = QWidget(dialog)
    footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    footer.setStyleSheet(f"background-color: {FOOTER_BG};")
    footer_layout = QVBoxLayout(footer)
    footer_layout.setContentsMargins(22, 14, 22, 14)
    footer_layout.setSpacing(0)
    footer_row = QHBoxLayout()
    footer_row.setContentsMargins(0, 0, 0, 0)
    footer_row.setSpacing(8)
    if project:
        remove_button = AppButton("移除项目", styles["Stop"], footer)
        remove_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        remove_button.clicked.connect(lambda: app.remove_project(project.path, parent=dialog))
        footer_row.addWidget(remove_button)
    else:
        store_tip = local_tip or "密码仅保存在系统凭据管理器"
        footer_row.addWidget(IconWidget(13, "info" if local_tip else "lock", "#626679", parent=footer))
        footer_row.addSpacing(6)
        footer_row.addWidget(plain_label(store_tip, app.brand_sub_font, "#626679", footer))
    footer_row.addStretch(1)
    cancel_button = AppButton("取消", styles["TButton"], footer)
    cancel_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    save_button = AppButton("保存设置", styles["Save"], footer)
    save_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    footer_row.addWidget(cancel_button)
    footer_row.addWidget(save_button)
    footer_layout.addLayout(footer_row)

    outer.addWidget(scroll)
    outer.addWidget(HLine(BORDER, dialog))
    outer.addWidget(footer)

    positioned = [False]

    def set_error(message):
        error_label.setText(message)
        error_panel.setVisible(bool(message))
        error_panel.updateGeometry()

    set_error(credential_error)

    def resize_dialog():
        # 先处理隐藏卡片触发的布局请求，再按最新内容计算高度，避免弹窗收起时残留空白。
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        body_layout.invalidate()
        body_layout.activate()
        body_hint = body_layout.sizeHint().height()
        body.setFixedHeight(body_hint)
        footer.layout().activate()
        footer_h = footer.sizeHint().height()
        screen = dialog.screen().availableGeometry() if dialog.screen() else QApplication.primaryScreen().availableGeometry()
        available = max(260, screen.height() - 100)
        view_h = min(body_hint, max(220, available - footer_h - 1))
        scroll.setFixedHeight(view_h)
        total_h = view_h + 1 + footer_h
        dialog.setFixedSize(dialog_width, total_h)
        if not positioned[0]:
            root = app.root
            center = root.mapToGlobal(QPoint(root.width() // 2, root.height() // 2))
            x = center.x() - dialog_width // 2
            y = center.y() - total_h // 2
        else:
            x, y = dialog.x(), dialog.y()
        x = max(screen.left(), min(x, screen.right() - dialog_width + 1))
        y = max(screen.top() + 36, min(y, screen.bottom() - total_h - 60))
        dialog.move(x, y)
        positioned[0] = True
        if error_label.text():
            QTimer.singleShot(0, lambda: scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum()))

    def clear_previous_passwords(*_):
        # 地址或账号变化时，不能把回填的旧密码误保存到另一个连接。
        site = site_entry.text().strip()
        storage = storage_entry.text().strip()
        folder = folder_entry.text().strip()
        username = username_entry.text().strip() if account_switch.isChecked() else ""
        login_changed = (site.rstrip("/"), username) != (connection.site.rstrip("/"), connection.username)
        folder_changed = login_changed or (storage, folder) != (connection.storage, connection.folder)
        if login_changed and login_entry.text() == saved_login:
            login_entry.setText("")
        if folder_changed and folder_password_entry.text() == saved_folder:
            folder_password_entry.setText("")

    def update_connection_fields(*_):
        use_default = bool(inherit_switch is not None and inherit_switch.isChecked())
        # 继承时只展示项目卡，避免把只读的默认凭据误认为当前项目可编辑的配置。
        for card_widget in cards[-2:]:
            card_widget.setVisible(not use_default)
        enabled = not use_default
        for widget in (*entries, account_switch, *account_entries):
            widget.setEnabled(enabled)
        account_state_label.setText("已启用" if account_switch.isChecked() else "未启用")
        show_account = account_switch.isChecked() and not use_default
        account_divider_wrap.setVisible(show_account)
        account_panel.setVisible(show_account)
        if not use_default and clear_item.isChecked():
            folder_password_entry.setEnabled(False)
        resize_dialog()

    def accept():
        use_default = bool(inherit_switch is not None and inherit_switch.isChecked())
        name = project_name_edit.text().strip() if project_name_edit is not None else ""
        site = site_entry.text()
        storage = storage_entry.text()
        folder = folder_entry.text()
        folder_password = folder_password_entry.text()
        if account_switch.isChecked():
            username = username_entry.text()
            login_password = login_entry.text()
        else:
            username, login_password = "", ""
        try:
            custom = None
            if not use_default:
                custom = Connection(site.strip(), storage.strip(), folder.strip(), username.strip())
                if account_switch.isChecked() and not custom.username:
                    raise SyncError("站点需要账号验证时，请填写 ZFile 账号。")
                if login_password and not custom.username:
                    raise SyncError("请先填写 ZFile 账号，再保存登录密码。")
            if project:
                projects = [
                    replace(item, name=name, connection=custom) if item.path == project.path else item
                    for item in app.settings.projects
                ]
                candidate = replace(app.settings, projects=projects)
            else:
                candidate = replace(app.settings, default=custom)
            app.save_settings(candidate)
        except (SyncError, OSError, ValueError) as error:
            set_error(str(error))
            resize_dialog()
            return

        app.settings = candidate
        app.render_project_list()
        app.refresh_project()
        # 只有项目设置有效并已落盘时，才更新本机凭据。留空不动对应的旧凭据。
        if custom is not None:
            login_update = login_password or None
            folder_update = "" if clear_item.isChecked() else (folder_password or None)
            if login_update is not None or folder_update is not None:
                try:
                    app.credential_store.save(custom, login_password=login_update, folder_password=folder_update)
                except (SyncError, OSError, ValueError) as error:
                    app.set_status("设置已保存，密码未全部保存", failed=True)
                    set_error(f"请重试保存密码。{error}")
                    resize_dialog()
                    return
        dialog.accept()

    if inherit_switch is not None:
        inherit_switch.toggled.connect(update_connection_fields)
    clear_item.toggled.connect(update_connection_fields)
    account_switch.toggled.connect(update_connection_fields)
    account_switch.toggled.connect(clear_previous_passwords)
    for entry_widget in (site_entry, storage_entry, folder_entry, username_entry):
        entry_widget.textChanged.connect(clear_previous_passwords)
    cancel_button.clicked.connect(dialog.reject)
    save_button.clicked.connect(accept)

    update_connection_fields()
    resize_dialog()

    def reveal_focus(_old, new):
        if new is None:
            return
        if new is body or body.isAncestorOf(new):
            scroll.ensureWidgetVisible(new, 0, 34)

    application = QApplication.instance()
    application.focusChanged.connect(reveal_focus)

    def initial_focus():
        if focus_field == "connection" and not (inherit_switch is not None and inherit_switch.isChecked()):
            site_entry.setFocus()
            site_entry.setCursorPosition(len(site_entry.text()))
        elif project_name_edit is not None:
            project_name_edit.setFocus()
            project_name_edit.selectAll()
        else:
            site_entry.setFocus()
            site_entry.setCursorPosition(len(site_entry.text()))

    QTimer.singleShot(0, initial_focus)
    try:
        dialog.exec()
    finally:
        application.focusChanged.disconnect(reveal_focus)
    app.root.activateWindow()
    if previous_focus is not None and previous_focus.isVisible():
        previous_focus.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
    else:
        target = app.project_button if project else app.default_button
        if target is not None:
            target.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
