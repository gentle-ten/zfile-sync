"""桌面工作台的圆角容器和原生按钮外观，不依赖额外 GUI 组件。"""

import tkinter as tk
from tkinter import ttk


def _eye_image(master, *, crossed=False):
    """用原生像素图绘制眼睛，避免跨系统 emoji 缺字或改变按钮高度。"""
    photo = tk.PhotoImage(master=master, width=22, height=18)
    for y in range(18):
        for x in range(22):
            dx, dy = x - 10.5, y - 8.5
            curve = 5 * max(0, 1 - (dx / 9.5) ** 2)
            outline = abs(dx) <= 9.5 and abs(abs(dy) - curve) < 0.8
            pupil = dx * dx + dy * dy <= 6
            slash = crossed and 2 <= x <= 19 and abs(y - (17 - x * 0.7)) < 0.9
            if outline or pupil or slash:
                photo.put("#53647e", (x, y))
    return photo


class PasswordEntry(ttk.Frame):
    """密码值仍由原变量保存；小眼睛只切换显示，不改动凭据内容。"""

    def __init__(self, parent, *, textvariable, width=46):
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.visible = False
        self.eye_images = (_eye_image(self), _eye_image(self, crossed=True))
        self.entry = ttk.Entry(self, textvariable=textvariable, width=width, show="•")
        self.entry.grid(row=0, column=0, sticky="ew")
        # 保留文字和原生按钮键盘语义，既能看图标，也能用 Tab／空格切换。
        self.toggle_button = ttk.Button(
            self, text="显示", image=self.eye_images[0], compound="left",
            width=6, command=self.toggle_password, takefocus=True,
        )
        self.toggle_button.grid(row=0, column=1, sticky="ns", padx=(6, 0))

    def toggle_password(self):
        """每个密码框独立切换，重新打开设置时默认恢复遮挡。"""
        self.visible = not self.visible
        self.entry.configure(show="" if self.visible else "•")
        self.toggle_button.configure(text="隐藏" if self.visible else "显示", image=self.eye_images[int(self.visible)])

    def state(self, statespec=None):
        """继承默认连接或清除密码时，同时禁用输入和小眼睛并恢复遮挡。"""
        if statespec is None:
            return self.entry.state()
        changed = self.entry.state(statespec)
        disabled = self.entry.instate(("disabled",))
        if disabled and self.visible:
            self.toggle_password()
        self.toggle_button.state(("disabled",) if disabled else ("!disabled",))
        return changed

    def focus_set(self):
        self.entry.focus_set()


class RoundedPanel(tk.Frame):
    """保留正常的 Tk 布局与键盘语义，仅在内容后方绘制圆角背景。"""

    def __init__(self, parent, *, background, fill, border, padding=16, radius=12):
        super().__init__(parent, background=background, borderwidth=0)
        self.fill = fill
        self.border = border
        self.radius = radius
        self.surface = tk.Canvas(self, background=background, highlightthickness=0, takefocus=False)
        self.surface.place(x=0, y=0, relwidth=1, relheight=1)
        self.content = tk.Frame(self, background=fill, borderwidth=0)
        self.content.pack(fill="both", expand=True, padx=padding, pady=padding)
        self.bind("<Configure>", self.draw)

    def draw(self, event=None):
        width, height = self.winfo_width(), self.winfo_height()
        radius = min(self.radius, width / 2, height / 2)
        points = (
            radius, 1, width - radius, 1, width - 1, 1, width - 1, radius,
            width - 1, height - radius, width - 1, height - 1, width - radius, height - 1,
            radius, height - 1, 1, height - 1, 1, height - radius, 1, radius, 1, 1,
        )
        self.surface.delete("all")
        self.surface.create_polygon(points, smooth=True, splinesteps=24, fill=self.fill, outline=self.border)

    def set_colors(self, fill, border):
        self.fill, self.border = fill, border
        self.content.configure(background=fill)
        self.draw()


def _rounded_image(master, fill, border, background):
    """在小背景图上做边缘采样，放大显示时圆角仍保持平滑。"""
    size, radius = 26, 8
    palette = [tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))
               for color in (fill, border, background)]
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            channels = [0, 0, 0]
            for sy in range(4):
                for sx in range(4):
                    px, py = x + (sx + 0.5) / 4, y + (sy + 0.5) / 4
                    distance = max(radius - px, px - (size - radius), 0) ** 2
                    distance += max(radius - py, py - (size - radius), 0) ** 2
                    inside = distance <= radius ** 2
                    inner = 1 <= px <= size - 1 and 1 <= py <= size - 1 and distance <= (radius - 1) ** 2
                    color = palette[0 if inner else 1 if inside else 2]
                    for index, value in enumerate(color):
                        channels[index] += value
            row.append("#" + "".join(f"{round(value / 16):02x}" for value in channels))
        rows.append("{" + " ".join(row) + "}")
    photo = tk.PhotoImage(master=master, width=size, height=size)
    photo.put(" ".join(rows))
    return photo


def button_style(style, master, name, *, fill, border, foreground, hover, canvas_background, font=None):
    """为 ttk.Button 换上可伸缩背景，保留系统按钮的焦点和键盘操作。"""
    colors = (
        (fill, border), ("#e6ebf3", "#d4dce9"), (hover, border),
        (hover, border), (fill, "#2563eb"),
    )
    images = [_rounded_image(master, face, edge, canvas_background) for face, edge in colors]
    element = name.replace(".", "_") + ".surface"
    style.element_create(
        element, "image", images[0], ("disabled", images[1]), ("pressed", images[2]),
        ("active", images[3]), ("focus", images[4]), border=8, sticky="nsew",
    )
    style.layout(name, [(element, {"sticky": "nsew", "children": [
        ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]}),
    ]})])
    options = dict(foreground=foreground, padding=(10, 2), anchor="center")
    if font is not None:
        options["font"] = font
    style.configure(name, **options)
    style.map(name, foreground=[("disabled", "#7b899e"), ("!disabled", foreground)])
    # PhotoImage 没有 Python 引用时会被 Tk 回收，调用方必须保存到窗口生命周期结束。
    return images


def entry_style(style, master, name, *, background, fill, border, foreground):
    """搜索框和配置字段共用圆角输入外观，并保留原生编辑与复制能力。"""
    images = [_rounded_image(master, fill, color, background) for color in (border, "#2165e9")]
    element = name.replace(".", "_") + ".field"
    style.element_create(element, "image", images[0], ("focus", images[1]), border=8, sticky="nsew")
    style.layout(name, [(element, {"sticky": "nsew", "children": [
        ("Entry.padding", {"sticky": "nsew", "children": [("Entry.textarea", {"sticky": "nsew"})]}),
    ]})])
    style.configure(name, foreground=foreground, padding=(3, 0), fieldbackground=fill, insertcolor=foreground)
    return images


def ellipsize(text, typeface, width):
    """只缩短显示文本，原始项目名和路径继续保留给设置与提示。"""
    if typeface.measure(text) <= width:
        return text
    left, right = 0, len(text)
    while left < right:
        middle = (left + right + 1) // 2
        if typeface.measure(text[:middle] + "…") <= width:
            left = middle
        else:
            right = middle - 1
    return text[:left] + "…"


class AutoScrollbar(ttk.Scrollbar):
    """内容能完整显示时隐藏轨道，避免空列表仍占一条灰色滚动栏。"""

    def set(self, first, last):
        if float(first) <= 0 and float(last) >= 1:
            self.grid_remove()
        else:
            self.grid()
        super().set(first, last)


class ProjectList(ttk.Frame):
    """使用原生按钮展示项目，统一圆角选中态、键盘操作和长名称提示。"""

    def __init__(self, parent, *, background, icon, typeface, on_select):
        super().__init__(parent, style="Side.TFrame")
        self.icon = icon
        self.typeface = typeface
        self.on_select = on_select
        self.rows = []
        self.buttons = []
        self.selected = ""
        self.enabled = True
        self.tooltip = None
        self.tooltip_after = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, background=background, highlightthickness=0, takefocus=False, width=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.inner = ttk.Frame(self.canvas, style="Side.TFrame")
        self.inner.columnconfigure(0, weight=1)
        self.window = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.scroll = AutoScrollbar(self, orient="vertical", style="Slim.Vertical.TScrollbar", command=self.canvas.yview)
        self.scroll.grid(row=0, column=1, sticky="ns", padx=(5, 0))
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.inner.bind("<Configure>", self.update_scroll_region)
        self.canvas.bind("<Configure>", self.resize)
        self.canvas.bind("<MouseWheel>", self.scroll_wheel)

    def set_rows(self, rows, selected):
        """rows 中保留完整名称与路径，只对按钮上的可见文本做省略。"""
        self.hide_tooltip()
        for button in self.buttons:
            button.destroy()
        self.rows, self.buttons, self.selected = rows, [], selected
        for index, (name, path) in enumerate(rows):
            button = ttk.Button(
                self.inner, text=name, width=1, image=self.icon, compound="left",
                style="SelectedProject.TButton" if path == selected else "Project.TButton",
                command=lambda value=path: self.on_select(value),
            )
            button.grid(row=index, column=0, sticky="ew", pady=(0, 8))
            button.bind("<Configure>", lambda event: self.fit_names())
            button.bind("<Enter>", lambda event, item=index: self.schedule_tooltip(item))
            button.bind("<Leave>", lambda event: self.hide_tooltip())
            button.bind("<FocusIn>", lambda event, value=path: self.ensure_selected_visible(value))
            button.bind("<FocusOut>", lambda event: self.hide_tooltip())
            button.bind("<MouseWheel>", self.scroll_wheel)
            for key in ("Up", "Down", "Home", "End"):
                button.bind(f"<{key}>", lambda event, item=index: self.navigate(event, item))
            button.state(("!disabled",) if self.enabled else ("disabled",))
            self.buttons.append(button)
        self.after_idle(self.fit_names)
        self.after_idle(self.ensure_selected_visible)

    def resize(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)
        self.fit_names()

    def update_scroll_region(self, event):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        # 首次布局时子按钮的位置晚于容器创建，需等布局完成后再定位当前项目。
        self.after_idle(self.ensure_selected_visible)

    def fit_names(self):
        for (name, _), button in zip(self.rows, self.buttons):
            # 为文件夹图标、间距和焦点边框预留空间，不能只按文字宽度截取。
            available = max(20, button.winfo_width() - 60)
            label = ellipsize(name, self.typeface, available)
            button.configure(text="  " + label)

    def state(self, statespec=None):
        """容器禁用不会自动传给子按钮，同步期间需逐个禁用项目操作。"""
        if statespec is not None:
            if "disabled" in statespec:
                self.enabled = False
            elif "!disabled" in statespec:
                self.enabled = True
            for button in self.buttons:
                button.state(statespec)
        return super().state(statespec)

    def focus_set(self):
        for (_, path), button in zip(self.rows, self.buttons):
            if path == self.selected:
                button.focus_set()
                return
        if self.buttons:
            self.buttons[0].focus_set()

    def ensure_selected_visible(self, focused_path=None):
        """重新绘制或键盘移动焦点后，把目标项目滚动到可见区域。"""
        height = self.canvas.winfo_height()
        total = self.inner.winfo_height()
        top = self.canvas.canvasy(0)
        if total <= height:
            return
        for (_, path), button in zip(self.rows, self.buttons):
            if path != (focused_path or self.selected):
                continue
            y, bottom = button.winfo_y(), button.winfo_y() + button.winfo_height()
            if y < top:
                self.canvas.yview_moveto(y / total)
            elif bottom > top + height:
                self.canvas.yview_moveto(max(0, bottom - height) / total)
            break

    def navigate(self, event, index):
        """方向键和鼠标使用同一选择入口，继续保存上次选中的项目。"""
        if self.enabled:
            target = {"Up": max(0, index - 1), "Down": min(len(self.rows) - 1, index + 1),
                      "Home": 0, "End": len(self.rows) - 1}[event.keysym]
            self.on_select(self.rows[target][1])
            self.focus_set()
        return "break"

    def scroll_wheel(self, event):
        if self.scroll.winfo_ismapped() and event.delta:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def schedule_tooltip(self, index):
        self.hide_tooltip()
        self.tooltip_after = self.after(650, self.show_tooltip, index)

    def show_tooltip(self, index):
        self.tooltip_after = None
        if not self.winfo_exists() or index >= len(self.rows):
            return
        name, path = self.rows[index]
        button = self.buttons[index]
        self.tooltip = tk.Toplevel(self)
        self.tooltip.overrideredirect(True)
        label = tk.Label(self.tooltip, text=f"{name}\n{path}", background="#ffffff", foreground="#182944",
                         font=self.typeface, padx=10, pady=7, justify="left", wraplength=400,
                         relief="solid", borderwidth=1)
        label.pack()
        self.tooltip.update_idletasks()
        x = min(button.winfo_rootx(), self.winfo_screenwidth() - self.tooltip.winfo_reqwidth() - 12)
        y = min(button.winfo_rooty() + button.winfo_height() + 4,
                self.winfo_screenheight() - self.tooltip.winfo_reqheight() - 20)
        self.tooltip.geometry(f"+{max(0, x)}+{max(0, y)}")

    def hide_tooltip(self):
        if self.tooltip_after is not None:
            self.after_cancel(self.tooltip_after)
            self.tooltip_after = None
        if self.tooltip is not None:
            self.tooltip.destroy()
            self.tooltip = None


def folder_image(master, size, *, color="#5b9af1", edge="#3d7ed6"):
    """生成跟随显示缩放的简单文件夹图标，避免跨系统 emoji 外观不同。"""
    photo = tk.PhotoImage(master=master, width=size, height=size)
    for y in range(size):
        v = y * 24 / size
        for x in range(size):
            u = x * 24 / size
            tab = 3 <= u < 11 and 4 <= v < 8
            body = 2 <= u < 22 and 7 <= v < 21
            if tab or body:
                outline = u < 3 or u >= 21 or v >= 20 or (v < 5 if tab else v < 8)
                photo.put(edge if outline else color, (x, y))
    return photo
