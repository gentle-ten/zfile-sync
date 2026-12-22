"""设置弹窗：项目与默认 ZFile 设置的分组卡片、账号验证和底部固定操作栏。"""

import sys
import tkinter as tk
from dataclasses import replace
from tkinter import ttk

from zfile_sync.core.errors import SyncError
from zfile_sync.core.models import Connection
from zfile_sync.ui.icons import vector_icon
from zfile_sync.ui.native import adopt_macos_window_chrome
from zfile_sync.ui.theme import (
    ACCENT, BORDER, DIALOG_BG, ERROR, ERROR_BORDER, ERROR_FILL, FOOTER_BG, INK, INPUT_BORDER, MUTED, PANEL,
)
from zfile_sync.ui.widgets import (
    CheckItem, PasswordEntry, RoundedPanel, ScrollThumb, ToggleSwitch, descends_from,
)


def show_settings(app, project=None, *, focus_field=None):
    if not app.ready or app.busy or not app.leave_name_editor():
        return
    app.branch_menu.close()
    previous_focus = app.root.focus_get()
    connection = (project.connection if project else None) or app.settings.default
    saved_login, saved_folder = "", ""
    credential_error = ""
    try:
        saved_login, saved_folder = app.credential_store.read(connection)
    except (SyncError, OSError, ValueError) as error:
        credential_error = f"无法读取已保存的密码，请检查系统凭据库或重新输入。{error}"
    dialog_width = 586
    dialog = tk.Toplevel(app.root, background=DIALOG_BG)

    def close_dialog():
        """取消、Esc 和保存后都把键盘交还主窗口，避免关闭弹窗后无焦点。"""
        dialog.destroy()
        app.root.focus_force()
        if previous_focus is not None and previous_focus.winfo_exists():
            previous_focus.focus_set()
        else:
            (app.project_button if project else app.default_button).focus_set()

    dialog.protocol("WM_DELETE_WINDOW", close_dialog)
    dialog.title("项目设置" if project else "默认 ZFile 设置")
    dialog.transient(app.root)
    dialog.resizable(False, False)
    dialog.columnconfigure(0, weight=1)
    offset = adopt_macos_window_chrome(dialog, hide_title=True, hide_buttons=True)
    if offset:
        tk.Label(dialog, text=dialog.title(), background=DIALOG_BG, foreground=INK,
                 font=app.field_label_font).place(relx=0.5, y=offset // 2 + 5, anchor="center")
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
        ttk.Label(title_box, text=title, style="Card.TLabel", font=app.dialog_title_font,
                  foreground=INK).pack(anchor="w")
        if subtitle:
            ttk.Label(title_box, text=subtitle, style="CardCaption.TLabel").pack(anchor="w", pady=(2, 0))
        return content, head

    def add_label_row(parent, text, hint="", row=0, column=0, columnspan=1, padx=(0, 0), pady=(0, 3)):
        line = tk.Frame(parent, background=PANEL)
        line.grid(row=row, column=column, columnspan=columnspan, sticky="ew", padx=padx, pady=pady)
        tk.Label(line, text=text, background=PANEL, foreground="#323443", padx=0,
                 font=app.field_label_font).pack(side="left")
        if hint:
            tk.Label(line, text=hint, background=PANEL, foreground=MUTED, padx=0,
                     font=app.brand_sub_font).pack(side="right")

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
                                 font=app.body_font, cursor="hand2")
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
        border=INPUT_BORDER, focus_border=ACCENT, foreground=INK, typeface=app.body_font,
    )
    folder_password_entry.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(0, 10))
    clear_item = CheckItem(
        content, text="清除已保存的共享目录密码", variable=clear_folder_password,
        background=PANEL, typeface=app.label_font, accent=ACCENT, foreground="#505364",
    )
    clear_item.grid(row=7, column=0, columnspan=2, sticky="w")
    entries.extend((site_entry, storage_entry, folder_entry, folder_password_entry))

    content, head = add_card("账号验证", "公共目录可保持关闭；站点要求登录时开启")
    toggle_group = tk.Frame(head, background=PANEL)
    toggle_group.pack(side="right", anchor="center")
    account_hint = tk.Label(toggle_group, textvariable=account_state_text, background=PANEL,
                            foreground="#5a5d6e", font=app.label_font, cursor="hand2")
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
        border=INPUT_BORDER, focus_border=ACCENT, foreground=INK, typeface=app.body_font,
    )
    login_entry.grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=(0, 2))
    account_entries.extend((username_entry, login_entry))

    error_text = tk.StringVar(dialog, credential_error)
    error_panel = RoundedPanel(body, background=DIALOG_BG, fill=ERROR_FILL, border=ERROR_BORDER,
                               padding=(14, 10), radius=12)
    error_label = tk.Label(error_panel.content, textvariable=error_text, background=ERROR_FILL,
                           foreground=ERROR, font=app.label_font, justify="left", anchor="w",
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
            x = app.root.winfo_rootx() + (app.root.winfo_width() - dialog_width) // 2
            y = app.root.winfo_rooty() + (app.root.winfo_height() - height) // 2
        x = max(0, min(x, dialog.winfo_screenwidth() - dialog_width))
        y = max(36, min(y, dialog.winfo_screenheight() - height - 60))
        dialog.geometry(f"{dialog_width}x{height}+{x}+{y}")
        if error_text.get():
            viewport.yview_moveto(1)

    def reveal_field(event):
        if not descends_from(event.widget, body):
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
                    for item in app.settings.projects
                ]
                candidate = replace(app.settings, projects=projects)
            else:
                candidate = replace(app.settings, default=custom)

            app.settings_store.save(candidate)
        except (SyncError, OSError, ValueError) as error:
            error_text.set(str(error))
            resize_dialog()
            return

        app.settings = candidate
        app.render_project_list()
        app.refresh_project()
        # 只有项目设置有效并已落盘时，才更新系统凭据。留空不动对应的旧凭据。
        if custom is not None:
            login_update = login_password or None
            folder_update = "" if clear_folder_password.get() else (folder_password or None)
            if login_update is not None or folder_update is not None:
                try:
                    app.credential_store.save(custom, login_password=login_update, folder_password=folder_update)
                except (SyncError, OSError, ValueError) as error:
                    app.set_status("设置已保存，密码未全部保存", failed=True)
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
                   command=lambda: app.remove_project(project.path, parent=dialog)).grid(
                       row=0, column=0, sticky="w")
    else:
        store_tip = "密码仅保存在本机钥匙串" if sys.platform == "darwin" else "密码仅保存在系统凭据管理器"
        hint_box = tk.Frame(footer_inner, background=FOOTER_BG)
        hint_box.grid(row=0, column=0, sticky="w")
        vector_icon(hint_box, 13, background=FOOTER_BG, kind="lock", color="#858898").pack(side="left")
        tk.Label(hint_box, text=store_tip, background=FOOTER_BG, foreground="#858898",
                 font=app.brand_sub_font).pack(side="left", padx=(6, 0))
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
