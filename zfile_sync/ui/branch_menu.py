"""分支下拉浮层：搜索、键盘选择、自适应高度与收起条件。"""

import tkinter as tk
from tkinter import ttk

from zfile_sync.core.errors import SyncError
from zfile_sync.infra.git import list_local_branches
from zfile_sync.services.repository import require_repository_root
from zfile_sync.ui.icons import ButtonIcon, vector_icon
from zfile_sync.ui.theme import ACCENT, MENU_BORDER, MENU_FIELD, MUTED, PANEL, SEARCH_HINT, TINT
from zfile_sync.ui.widgets import PopupPanel, ScrollThumb, attach_tooltip, descends_from, ellipsize


class BranchMenu:
    """贴着触发控件展开的分支浮层；状态由本对象持有，窗口只提供当前分支与切换回调。"""

    def __init__(self, app):
        self.app = app
        self.panel = None
        self.anchor = None
        self.buttons = []
        self.visible_rows = []
        self.canvas = None
        self.inner = None
        self.search = None
        self.active = 0
        self.root_bounds = None
        self.focus_after = None

    @property
    def is_open(self):
        """当前是否有浮层正在显示。"""
        return self.panel is not None

    def choose(self, anchor=None):
        """在分支选择器下方展开本地分支下拉列表，点选即由后台进程执行 git checkout。"""
        project = self.app.active_project()
        if not self.app.ready or self.app.busy or not project or not self.app.branch or not self.app.leave_name_editor():
            return
        anchor = self.app.branch_button if anchor is None else anchor
        if self.panel is not None:
            same_anchor = self.anchor is anchor
            self.close()
            if same_anchor:
                return
        try:
            branches = list_local_branches(require_repository_root(project.path))
        except (SyncError, OSError, ValueError) as error:
            self.app.set_status("读取本地分支失败", failed=True)
            self.app.write_log(str(error))
            return
        if not branches:
            self.app.set_status("没有可切换的本地分支", failed=True)
            self.app.write_log("仓库中还没有本地分支，请先在 Git 中创建分支。")
            return
        self.open(anchor, branches)

    def open(self, anchor, branches):
        """贴着触发控件展开：顶部搜索框实时筛选，当前分支打勾，点选或回车切换。"""
        menu_padding, row_gap, max_visible = 12, 2, 8
        overflowing = len(branches) > max_visible
        scroll_width = 11 if overflowing else 0
        # 每行固定占用：左内边距 10 + 分支图标 15 + 间距 7 + 右侧勾选与留白 32。
        fixed_width = 64
        width_cap = 440
        cap_text = width_cap - 2 * menu_padding - scroll_width - fixed_width
        widest = max(self.app.body_font.measure(ellipsize(branch, self.app.body_font, cap_text)) for branch in branches)
        needed = 2 * menu_padding + scroll_width + fixed_width + widest
        anchor_width = anchor.winfo_width() if anchor is not None and anchor.winfo_exists() else 0
        inner_width = max(220, min(width_cap, max(needed, anchor_width if anchor_width > 1 else 0)))
        menu_width = inner_width
        text_width = inner_width - 2 * menu_padding - scroll_width - fixed_width

        panel = PopupPanel(self.app.root, fill=PANEL, border=MENU_BORDER, padding=menu_padding, radius=12)
        panel.bind("<FocusOut>", self.on_focus_out, add="+")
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
                        font=self.app.body_font)
        hint.bind("<Button-1>", lambda event: search.focus_set())

        def update_hint(*args):
            if query.get():
                hint.place_forget()
            else:
                hint.place(x=38, rely=0.5, anchor="w")

        search.bind("<FocusIn>", update_hint, add="+")
        search.bind("<FocusOut>", update_hint, add="+")

        caption = tk.Label(content, text="本地分支", background=PANEL, foreground=MUTED,
                           font=self.app.menu_caption_font, anchor="w")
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
        self.panel = panel
        self.anchor = anchor
        self.canvas = canvas
        self.inner = inner
        self.search = search
        self.buttons = buttons
        self.visible_rows = visible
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
                current = branch == self.app.branch
                label_text = ellipsize(branch, self.app.body_font, text_width)
                button = ttk.Button(
                    inner, text=label_text, width=1, style="BranchRow.TButton",
                    command=lambda value=branch: self.pick(value),
                )
                button.grid(row=index, column=0, sticky="ew", pady=(0, row_gap))
                ButtonIcon(
                    button, "branch", size=15, color=ACCENT if current else MUTED, font=self.app.body_font,
                    bg=PANEL, hover_bg=TINT, gap=7, padx=10, anchor="w",
                )
                if current:
                    check = tk.Label(button, text="✓", background=PANEL, foreground=ACCENT, font=self.app.body_font)
                    check.place(relx=1.0, x=-12, rely=0.5, anchor="e")
                    check.bind("<Button-1>", lambda event, row=button: row.invoke())
                    button.bind("<Enter>", lambda event, label=check: label.configure(background=TINT), add="+")
                    button.bind("<Leave>", lambda event, label=check: label.configure(background=PANEL), add="+")
                if label_text != branch:
                    attach_tooltip(button, lambda value=branch: value, typeface=self.app.body_font)
                button.bind("<Up>", lambda event, item=index: (
                    self.move(item - 1) if item else self.focus_search()
                ))
                button.bind("<Down>", lambda event, item=index: self.move(item + 1))
                button.bind("<Home>", lambda event: self.move(0))
                button.bind("<End>", lambda event: self.move(len(visible) - 1))
                button.bind("<Return>", lambda event, value=branch: self.pick(value))
                button.bind("<Escape>", self.dismiss)
                button.bind("<MouseWheel>", self.scroll)
                buttons.append(button)
            # 未输入关键词时默认停在当前分支；有筛选时停在第一条匹配上。
            self.active = (
                filtered.index(self.app.branch) if not wanted and self.app.branch in filtered else 0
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
                index = min(self.active, len(buttons) - 1)
                buttons[index].focus_set()
                self.reveal(index)
            return "break"

        def pick_active(event=None):
            if visible and 0 <= self.active < len(visible):
                self.pick(visible[self.active])
            return "break"

        search.bind("<Down>", focus_active_row)
        search.bind("<Return>", pick_active)
        search.bind("<Escape>", self.dismiss)
        canvas.bind("<MouseWheel>", self.scroll)
        inner.bind("<MouseWheel>", self.scroll)

        rebuild()
        self.app.root.update_idletasks()
        row_height = buttons[0].winfo_reqheight() if buttons else 0
        if row_height <= 1:
            row_height = self.app.body_font.metrics("linespace") + 12
        search_height = search.winfo_reqheight()
        if search_height <= 1:
            search_height = self.app.body_font.metrics("linespace") + 12
        caption_height = caption.winfo_reqheight()
        if caption_height <= 1:
            caption_height = self.app.menu_caption_font.metrics("linespace")

        def height_for(rows):
            # 每行按钮都带底部 row_gap，内容高度与面板高度对齐后筛选结果才不会多出 2 像素滚动条。
            inner_height = (2 * menu_padding + search_height + 8 + caption_height + 2
                            + rows * (row_height + row_gap))
            return inner_height

        layout["height_for"] = height_for
        menu_height = height_for(min(len(branches), max_visible))

        root_width = max(self.app.root.winfo_width(), menu_width + 24)
        root_height = max(self.app.root.winfo_height(), menu_height + 24)
        if anchor is not None and anchor.winfo_exists():
            ax = anchor.winfo_rootx() - self.app.root.winfo_rootx()
            ay = anchor.winfo_rooty() - self.app.root.winfo_rooty()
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
        panel.show(self.app.root.winfo_rootx() + x, self.app.root.winfo_rooty() + y, menu_width, menu_height)
        # 无边框浮层使用屏幕坐标，主窗口移动或缩放时都应收起。
        self.root_bounds = (self.app.root.winfo_x(), self.app.root.winfo_y(),
                                       self.app.root.winfo_width(), self.app.root.winfo_height())
        query.trace_add("write", rebuild)
        update_hint()
        # 无边框窗口不会自动成为键盘目标，展开后明确把输入交给分支搜索。
        search.focus_force()
        self.reveal(self.active)

    def close(self):
        """收起分支下拉列表并解除引用；调用方负责把焦点还给触发入口。"""
        if self.focus_after is not None:
            self.app.root.after_cancel(self.focus_after)
            self.focus_after = None
        menu, self.panel = self.panel, None
        self.anchor = None
        self.buttons = []
        self.visible_rows = []
        self.canvas = None
        self.inner = None
        self.search = None
        self.root_bounds = None
        if menu is not None:
            menu.destroy()

    def on_focus_out(self, event):
        """等内部焦点转移完成后再判断，切换应用或离开浮层时自动关闭。"""
        menu = self.panel
        if menu is None or not descends_from(event.widget, menu):
            return
        if self.focus_after is not None:
            self.app.root.after_cancel(self.focus_after)

        def dismiss_if_outside():
            self.focus_after = None
            if self.panel is menu and not descends_from(self.app.root.focus_get(), menu):
                self.close()

        self.focus_after = self.app.root.after_idle(dismiss_if_outside)

    def focus_search(self):
        search = self.search
        if search is not None and search.winfo_exists():
            search.focus_set()
        return "break"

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
        return "break"

    def move(self, index):
        """方向键在分支行之间移动焦点，列表较长时把目标行滚入可见区域。"""
        if self.panel is None or not self.buttons:
            return "break"
        index = max(0, min(len(self.buttons) - 1, index))
        self.active = index
        self.buttons[index].focus_set()
        self.reveal(index)
        return "break"

    def reveal(self, index):
        canvas, inner = self.canvas, self.inner
        if canvas is None or inner is None or not canvas.winfo_exists():
            return
        buttons = self.buttons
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

    def scroll(self, event):
        canvas, inner = self.canvas, self.inner
        if canvas is not None and inner is not None and canvas.winfo_exists():
            if inner.winfo_height() > canvas.winfo_height() and event.delta:
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def on_root_click(self, event):
        """点击下拉面板及分支入口以外的区域时收起列表，入口本身的点击由开关逻辑处理。"""
        if not self.is_open or event.widget is None:
            return
        if descends_from(event.widget, self.panel):
            return
        if descends_from(event.widget, self.app.branch_button):
            return
        self.close()

    def on_root_configure(self, event):
        if event.widget is not self.app.root or not self.is_open:
            return
        if event.type == tk.EventType.Unmap:
            self.close()
            return
        # macOS 在回调返回后才更新 winfo 坐标，当前移动位置以事件携带的值为准。
        bounds = (event.x, event.y, event.width, event.height)
        if bounds != self.root_bounds:
            self.close()
