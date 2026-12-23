"""桌面工作台的圆角容器、输入控件与样式，不依赖额外 GUI 组件。"""

import ctypes
import sys
import tkinter as tk
from tkinter import font as tkfont, ttk

from zfile_sync.ui.canvas import IconCanvas
from zfile_sync.ui.graphics import _rounded_image, blend_color, rounded_points
from zfile_sync.ui.icons import ButtonIcon, _paint_icon, vector_icon
from zfile_sync.ui.native import _NSPoint, _NSRect, _graphics, _objc, _objc_send, _window_with_title


# 与动作按钮的 ttk 圆角半径一致。额外一像素覆盖曲线与直边连接处。
ACTION_RADIUS = 10


class ActionButton(ttk.Button):
    """按钮保留 ttk 的输入行为，macOS 用原生图层覆盖左右圆角。"""

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self._corners = []
        if sys.platform != "darwin":
            return
        for right in (False, True):
            corner = _ActionCorner(master, self, right)
            # Canvas 在 Tk 层位于按钮下方，只有它的绘制图层盖住两端。
            self.tk.call("lower", str(corner), str(self))
            self._corners.append(corner)
        for event in ("<Enter>", "<Leave>", "<FocusIn>", "<FocusOut>",
                      "<ButtonPress-1>", "<ButtonRelease-1>", "<KeyPress-space>", "<KeyRelease-space>",
                      "<Configure>"):
            self.bind(event, self._queue_corners, add="+")
        self.bind("<Unmap>", self._hide_corners, add="+")
        self.bind("<Map>", self._place_corners, add="+")
        self.bind("<Destroy>", self._destroy_corners, add="+")

    def _place_corners(self, event=None):
        for right, corner in zip((False, True), self._corners):
            corner.place(in_=self, relx=int(right), relheight=1, width=ACTION_RADIUS + 1,
                         anchor="ne" if right else "nw")

    def _hide_corners(self, event=None):
        for corner in self._corners:
            corner.place_forget()

    def _destroy_corners(self, event):
        for corner in self._corners:
            if corner.winfo_exists():
                corner.destroy()
        self._corners.clear()

    def _queue_corners(self, event=None):
        for corner in self._corners:
            corner._queue_paint()

    def state(self, statespec=None):
        result = super().state(statespec)
        if statespec:
            self._queue_corners()
        return result


class _ActionCorner(IconCanvas):
    """用按钮全宽的圆角路径绘制一端，图层裁切后与中间的 ttk 底图衔接。"""

    def __init__(self, master, button, right):
        self.button, self.right = button, right
        self.style = ttk.Style(master)
        super().__init__(master, highlightthickness=0, takefocus=False, borderwidth=0)

    def _paint_contents(self, dx, dy, width, height):
        name, state = self.button.cget("style"), self.button.state()
        fill = self.tk.splitlist(self.style.lookup(name, "cornerfill", state))
        border = self.style.lookup(name, "cornerborder", state)
        if not fill or not border:
            return
        self._set_color(self._native_layer, "setBackgroundColor:", self.style.lookup(name, "cornerback"))
        layer = _objc_send(_objc().objc_getClass(b"CAGradientLayer"), "layer")
        full_width = self.button.winfo_width()
        offset = width - full_width if self.right else 0
        _objc_send(layer, "setFrame:", _NSRect(dx + offset, dy, full_width, height),
                   restype=None, argtypes=(_NSRect,))
        _objc_send(layer, "setCornerRadius:", float(ACTION_RADIUS), restype=None, argtypes=(ctypes.c_double,))
        _objc_send(layer, "setBorderWidth:", 1.0, restype=None, argtypes=(ctypes.c_double,))
        _objc_send(layer, "setMasksToBounds:", True, restype=None, argtypes=(ctypes.c_bool,))
        _objc_send(layer, "setContentsScale:", self._backing_scale, restype=None, argtypes=(ctypes.c_double,))
        self._set_color(layer, "setBorderColor:", border)
        if len(fill) == 1:
            self._set_color(layer, "setBackgroundColor:", fill[0])
        else:
            graphics = _graphics()
            colors = [graphics.CGColorCreateSRGB(*(value / 65535 for value in self.winfo_rgb(color)), 1.0)
                      for color in fill]
            try:
                values = (ctypes.c_void_p * len(colors))(*colors)
                array = _objc_send(_objc().objc_getClass(b"NSArray"), "arrayWithObjects:count:", values,
                                   len(values), argtypes=(ctypes.c_void_p, ctypes.c_ulong))
                _objc_send(layer, "setColors:", array, restype=None, argtypes=(ctypes.c_void_p,))
                _objc_send(layer, "setStartPoint:", _NSPoint(0, 1), restype=None, argtypes=(_NSPoint,))
                _objc_send(layer, "setEndPoint:", _NSPoint(0, 0), restype=None, argtypes=(_NSPoint,))
            finally:
                for color in colors:
                    graphics.CGColorRelease(color)
        _objc_send(self._native_layer, "addSublayer:", layer, restype=None, argtypes=(ctypes.c_void_p,))


class PasswordEntry(tk.Frame):
    """一体化密码输入框：小眼睛切换按钮内嵌于边框容器右侧，避免独立按钮产生的接缝。"""

    def __init__(self, parent, *, textvariable, width=1, background="#ffffff",
                 fill="#ffffff", border="#d9dae3", focus_border="#6556ee",
                 foreground="#201e2e", disabled_fill="#f4f3f8", disabled_border="#e3e0ed",
                 disabled_fg="#9a95ab", pill_fill="#f4f2fa", pill_border="#eae6f4",
                 pill_hover="#ebe7f6", icon_color="#5a517e", typeface=None, height=38):
        super().__init__(parent, background=background)
        self.columnconfigure(0, weight=1)
        self.visible = False
        self.enabled = True
        self.focused = False
        self.hover = False
        self.palette = {
            "fill": fill, "border": border, "focus_border": focus_border,
            "foreground": foreground, "disabled_fill": disabled_fill,
            "disabled_border": disabled_border, "disabled_fg": disabled_fg,
            "pill_fill": pill_fill, "pill_border": pill_border,
            "pill_hover": pill_hover, "icon_color": icon_color,
        }
        text_font = typeface or tkfont.nametofont("TkDefaultFont")
        pill_font = text_font.copy()
        pill_font.configure(size=-12)
        self.frame = RoundedPanel(
            self, background=background, fill=fill, border=border, padding=(6, 4), radius=9,
        )
        self.frame.configure(height=height)
        self.frame.pack_propagate(False)
        self.frame.grid(row=0, column=0, sticky="ew")
        inner = self.frame.content
        inner.columnconfigure(0, weight=1)
        inner.rowconfigure(0, weight=1)

        self.entry = tk.Entry(
            inner, textvariable=textvariable, width=width, show="•",
            bd=0, highlightthickness=0, relief="flat",
            background=fill, foreground=foreground,
            disabledbackground=disabled_fill, disabledforeground=disabled_fg,
            insertbackground=focus_border, font=text_font,
        )
        self.entry.grid(row=0, column=0, sticky="ew", padx=6)
        self.entry.bind("<FocusIn>", lambda event: self._set_focus(True))
        self.entry.bind("<FocusOut>", lambda event: self._set_focus(False))
        for widget in (inner, self.frame.surface):
            widget.bind("<Button-1>", lambda event: self.entry.focus_set() if self.enabled else None)

        # 使用内嵌圆角胶囊承接眼睛图标与文字，保留 Tab/空格/回车切换语义。
        self.toggle_panel = RoundedPanel(
            inner, background=fill, fill=pill_fill, border=pill_border,
            padding=(8, 3), radius=6,
        )
        self.toggle_panel.grid(row=0, column=1, sticky="e")
        self.toggle_panel.configure(cursor="hand2", takefocus=True)
        pill_body = self.toggle_panel.content
        self.eye_canvas = vector_icon(pill_body, 14, background=pill_fill, kind="eye", color=icon_color)
        self.eye_canvas.pack(side="left")
        self.toggle_label = tk.Label(
            pill_body, text="显示", background=pill_fill, foreground=icon_color,
            font=pill_font, cursor="hand2",
        )
        self.toggle_label.pack(side="left", padx=(4, 0))
        self.toggle_button = self.toggle_panel

        for widget in (self.toggle_panel, self.toggle_panel.surface, pill_body, self.eye_canvas, self.toggle_label):
            widget.bind("<Button-1>", self._on_toggle_click)
            widget.bind("<Enter>", lambda event: self._set_hover(True))
            widget.bind("<Leave>", lambda event: self._set_hover(False))
        self.toggle_panel.bind("<space>", self._on_toggle_click)
        self.toggle_panel.bind("<Return>", self._on_toggle_click)
        self.toggle_panel.bind("<FocusIn>", lambda event: self._paint_pill())
        self.toggle_panel.bind("<FocusOut>", lambda event: self._paint_pill())

    def _on_toggle_click(self, event=None):
        if self.enabled:
            self.toggle_password()
        return "break"

    def _set_focus(self, focused):
        self.focused = focused
        self._paint_shell()

    def _set_hover(self, hover):
        self.hover = hover
        self._paint_pill()

    def _paint_shell(self):
        p = self.palette
        if not self.enabled:
            fill, border = p["disabled_fill"], p["disabled_border"]
        else:
            fill = p["fill"]
            border = p["focus_border"] if self.focused else p["border"]
        self.frame.set_colors(fill, border)
        self.entry.configure(background=fill, disabledbackground=p["disabled_fill"])
        self.toggle_panel.surface.configure(background=fill)
        self.toggle_panel.configure(background=fill)
        self.toggle_panel.draw()
        self._paint_pill()

    def _paint_pill(self):
        p = self.palette
        if not self.enabled:
            fill, border, fg = "#eeecf5", "#e2deee", p["disabled_fg"]
        else:
            fill = p["pill_hover"] if self.hover else p["pill_fill"]
            border = p["focus_border"] if self.focus_get() is self.toggle_panel else p["pill_border"]
            fg = p["icon_color"]
        self.toggle_panel.set_colors(fill, border)
        self.eye_canvas.configure(background=fill)
        _paint_icon(self.eye_canvas, 14, "eye-off" if self.visible else "eye", fg)
        self.toggle_label.configure(background=fill, foreground=fg)

    def toggle_password(self):
        """每个密码框独立切换，重新打开设置时默认恢复遮挡。"""
        self.visible = not self.visible
        self.entry.configure(show="" if self.visible else "•")
        self.toggle_label.configure(text="隐藏" if self.visible else "显示")
        self._paint_pill()

    def state(self, statespec=None):
        """模拟 ttk state 协议；禁用时同步禁用小眼睛并恢复遮挡。"""
        if statespec is None:
            return ("disabled",) if not self.enabled else ()
        if "disabled" in statespec:
            self.enabled = False
        elif "!disabled" in statespec:
            self.enabled = True
        if not self.enabled and self.visible:
            self.toggle_password()
        self.entry.configure(state="normal" if self.enabled else "disabled")
        cursor = "hand2" if self.enabled else "arrow"
        for widget in (self.toggle_panel, self.toggle_label, self.eye_canvas):
            widget.configure(cursor=cursor)
        self.toggle_panel.configure(takefocus=self.enabled)
        self._paint_shell()
        return ()

    def focus_set(self):
        self.entry.focus_set()


class RoundedPanel(tk.Frame):
    """保留正常的 Tk 布局与键盘语义，仅在内容后方绘制圆角背景。"""

    def __init__(self, parent, *, background, fill, border, padding=16, radius=12,
                 shadow=0, shadow_color="#ded8f0", footer_fill=None):
        super().__init__(parent, background=background, borderwidth=0)
        self.fill = fill
        self.border = border
        self.radius = radius
        self.shadow = shadow
        self.shadow_color = shadow_color
        self.footer_fill = footer_fill
        self.surface = IconCanvas(self, background=background, highlightthickness=0, takefocus=False)
        self.surface.place(x=0, y=0, relwidth=1, relheight=1)
        self.content = tk.Frame(self, background=fill, borderwidth=0)
        self.surface.native_occlusion = self.content
        # padding 可以是一个数或 (横向, 纵向)；pack 的二元组表示两侧不同，这里要拆成标量。
        padx, pady = padding if isinstance(padding, (tuple, list)) else (padding, padding)
        self.content.pack(fill="both", expand=True, padx=padx, pady=pady)
        self.bind("<Configure>", self.draw)

    def draw(self, event=None):
        width, height = self.winfo_width(), self.winfo_height()
        spread = max(0, min(self.shadow, (min(width, height) - 2) // 2))
        self.surface.delete("all")
        # 由外到内逐层加深，仿出柔和投影；内层后画，靠近面板的一圈最深。
        for step in range(spread):
            ratio = 0.06 + 0.24 * step / max(1, spread - 1)
            color = blend_color(self.fill, self.shadow_color, ratio)
            points = rounded_points(width, height, step + 1, self.radius - step)
            self.surface.create_polygon(points, fill=color, outline=color)
        points = rounded_points(width, height, spread + 1, self.radius - spread)
        self.surface.create_polygon(points, fill=self.fill, outline=self.border)
        if self.footer_fill:
            # 内容区留出上下圆角，底部露出的背景与实际底栏同色。
            points = rounded_points(width, height, 1, self.radius, top=height - 2 * self.radius - 2)
            self.surface.create_polygon(points, fill=self.footer_fill, outline=self.border)

    def set_colors(self, fill, border):
        """颜色未变化时不重绘，避免状态刷新触发整块重绘。"""
        if fill == self.fill and border == self.border:
            return
        self.fill, self.border = fill, border
        self.content.configure(background=fill)
        self.draw()


class PopupPanel(tk.Toplevel):
    """透明圆角浮层，避免在不同颜色的卡片上露出矩形背景和模拟投影色带。"""

    def __init__(self, parent, *, fill, border, padding=12, radius=12):
        super().__init__(parent)
        self.withdraw()
        self.overrideredirect(True)
        self.transient(parent)
        self.title(f"ZFilePopup-{id(self)}")
        self.attributes("-topmost", parent.attributes("-topmost"))
        backdrop = fill
        if sys.platform == "darwin":
            self.attributes("-transparent", True)
        elif sys.platform == "win32":
            # Windows 以单色透明，圆角的半透明像素会先与底色混合。用接近面板的色键避免黑边。
            backdrop = "#fefdfc"
            self.attributes("-transparentcolor", backdrop)
        self.configure(background=backdrop)
        self.panel = RoundedPanel(self, background=backdrop, fill=fill, border=border,
                                  padding=padding, radius=radius)
        self.panel.pack(fill="both", expand=True)
        self.content = self.panel.content

    def show(self, x, y, width, height):
        """尺寸与屏幕坐标确定后再显示，避免浮层在默认位置短暂闪现。"""
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.deiconify()
        self.wait_visibility()
        if sys.platform == "darwin":
            try:
                self.update_idletasks()
                native = _window_with_title(self.title())
                if native:
                    # Tk 的离屏 Canvas 会丢失透明色，交给原生图层裁切整个白色面板。
                    _objc_send(native, "setOpaque:", False, restype=None, argtypes=(ctypes.c_bool,))
                    clear = _objc_send(_objc().objc_getClass(b"NSColor"), "clearColor")
                    _objc_send(native, "setBackgroundColor:", clear, restype=None, argtypes=(ctypes.c_void_p,))
                    content = _objc_send(native, "contentView")
                    _objc_send(content, "setWantsLayer:", True, restype=None, argtypes=(ctypes.c_bool,))
                    layer = _objc_send(content, "layer")
                    _objc_send(layer, "setCornerRadius:", float(self.panel.radius),
                               restype=None, argtypes=(ctypes.c_double,))
                    _objc_send(layer, "setMasksToBounds:", True, restype=None, argtypes=(ctypes.c_bool,))
            except (AttributeError, OSError, tk.TclError):
                # 外观增强不可用时保留白色面板，搜索和分支切换仍可使用。
                pass
        self.lift()


def empty_state_icon(parent, width=44, height=44, *, background, fill="#f4f2fa",
                     border="#eae6f5", glyph="#8e83bd"):
    """日志空状态图标：柔和圆角底板内居中显示对称同步箭头。"""
    badge = RoundedPanel(parent, background=background, fill=fill, border=border, padding=11, radius=12)
    vector_icon(badge.content, max(18, min(width, height) - 24), background=fill, kind="sync", color=glyph).pack()
    return badge


def button_style(style, master, name, *, fill, border, foreground, hover, canvas_background, font=None,
                 disabled=None, disabled_foreground="#9aa0b0", focus_border="#6a5cf5",
                 gradient=None, hover_gradient=None, image_height=26, radius=10):
    """为 ttk.Button 换上可伸缩背景，保留系统按钮的焦点和键盘操作。

    disabled 传入 (填充, 描边) 时用于深色侧栏，避免禁用态继续使用浅灰底。
    纵向渐变仅沿水平方向平铺，窗口变宽时不会出现重复色带。
    """
    colors = (
        (fill, border), disabled or ("#e6e4ef", "#dbd8e8"), (hover, border),
        (hover, border), (fill, focus_border),
    )
    image_height = max(image_height, radius * 2 + 1)
    active = hover_gradient or gradient
    images = [_rounded_image(master, face, edge, canvas_background, image_height, radius, shades)
              for (face, edge), shades in zip(colors, (gradient, None, active, active, gradient))]
    element = name.replace(".", "_") + ".surface"
    # 快速核对项目时仍是原生禁用态，短暂保留底色以免主操作区闪灰。
    checking = [("disabled", "alternate", images[0])] if name in (
        "Primary.TButton", "Pull.TButton", "Branch.TButton",
    ) else []
    style.element_create(
        element, "image", images[0], *checking, ("disabled", images[1]), ("pressed", images[2]),
        ("focus", images[4]), ("active", images[3]), border=(radius, (image_height - 1) // 2),
        padding=(8, 1) if name == "Side.TButton" else 8, sticky="nsew",
    )
    style.layout(name, [(element, {"sticky": "nsew", "children": [
        ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]}),
    ]})])
    # width=0 让按钮按图标和文字的自然宽度排版；主题默认按「平均字符宽度」给固定宽度。
    options = dict(foreground=foreground, padding=(10, 2), anchor="center", width=0)
    if font is not None:
        options["font"] = font
    style.configure(name, **options)
    checking_fg = [("disabled", "alternate", foreground)] if checking else []
    style.map(name, foreground=[*checking_fg, ("disabled", disabled_foreground), ("!disabled", foreground)])
    if name in ("Primary.TButton", "Pull.TButton"):
        # 原生圆角与 ttk 底图按同一优先级选色，禁用和焦点状态不会露出接缝。
        off_fill, off_border = colors[1]
        normal = " ".join(gradient) if gradient else fill
        over = " ".join(active) if active else hover
        style.configure(name, cornerfill=normal, cornerborder=border, cornerback=canvas_background)
        style.map(name, cornerfill=[("disabled", "alternate", normal), ("disabled", off_fill),
                                    ("pressed", over), ("focus", normal), ("active", over)],
                  cornerborder=[("disabled", "alternate", border), ("disabled", off_border),
                                ("pressed", border), ("focus", focus_border)])
    # PhotoImage 没有 Python 引用时会被 Tk 回收，调用方必须保存到窗口生命周期结束。
    return images


def entry_style(style, master, name, *, background, fill, border, foreground, focus_border="#6a5cf5",
                image_height=26, radius=10):
    """搜索框和配置字段共用圆角输入外观，并保留原生编辑与复制能力。"""
    images = [_rounded_image(master, fill, color, background, image_height, radius)
              for color in (border, focus_border)]
    element = name.replace(".", "_") + ".field"
    style.element_create(element, "image", images[0], ("focus", images[1]), border=radius, padding=8, sticky="nsew")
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


def attach_tooltip(widget, text_getter, *, typeface):
    """鼠标停留时展示完整文本；省略只影响显示，不影响保存值。"""
    state = {"after": None, "window": None}

    def hide(event=None):
        if state["after"] is not None:
            widget.after_cancel(state["after"])
            state["after"] = None
        if state["window"] is not None:
            state["window"].destroy()
            state["window"] = None

    def show():
        state["after"] = None
        text = text_getter()
        if not text or not widget.winfo_exists():
            return
        hide()
        window = tk.Toplevel(widget)
        window.overrideredirect(True)
        # 外层 1 像素浅色描边代替系统黑边，和圆角卡片风格一致。
        frame = tk.Frame(window, background="#d9d5e8")
        frame.pack()
        tk.Label(frame, text=text, background="#ffffff", foreground="#211f2e", font=typeface,
                 padx=10, pady=7, justify="left", wraplength=420).pack(padx=1, pady=1)
        window.update_idletasks()
        x = min(widget.winfo_rootx(), widget.winfo_screenwidth() - window.winfo_reqwidth() - 12)
        y = min(widget.winfo_rooty() + widget.winfo_height() + 4,
                widget.winfo_screenheight() - window.winfo_reqheight() - 20)
        window.geometry(f"+{max(0, x)}+{max(0, y)}")
        state["window"] = window

    widget.bind("<Enter>", lambda event: (hide(), state.update(after=widget.after(650, show))), add="+")
    for sequence in ("<Leave>", "<Button-1>", "<Unmap>", "<Destroy>"):
        widget.bind(sequence, hide, add="+")


def wrap_two_lines(text, typeface, width):
    """路径最多显示两行，超出部分省略；完整值仍由调用方保留。"""
    if not text or typeface.measure(text) <= width:
        return text
    left, right = 0, len(text)
    while left < right:
        middle = (left + right + 1) // 2
        if typeface.measure(text[:middle]) <= width:
            left = middle
        else:
            right = middle - 1
    first, rest = text[:left], text[left:]
    return first + "\n" + ellipsize(rest, typeface, width)


class ScrollThumb(IconCanvas):
    """自绘细滚动条：只在内容溢出时画出圆角滑块，避免原生控件的重绘残留。"""

    def __init__(self, master, *, background, thumb, active, command, width=8):
        super().__init__(master, width=width, height=1, background=background,
                         highlightthickness=0, takefocus=False)
        self.thumb_color = thumb
        self.active_color = active
        self.command = command
        self.first, self.last = 0.0, 1.0
        self.dragging = False
        self.drag_offset = 0.0
        self.hover = False
        self.bind("<Configure>", lambda event: self.redraw())
        self.bind("<Button-1>", self.press)
        self.bind("<B1-Motion>", self.drag)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<Enter>", lambda event: self.set_hover(True))
        self.bind("<Leave>", lambda event: self.set_hover(False))

    def set(self, first, last):
        self.first, self.last = float(first), float(last)
        self.redraw()

    def set_hover(self, hover):
        self.hover = hover
        self.redraw()

    def thumb_bounds(self):
        height = self.winfo_height()
        span = min(1.0, self.last) - max(0.0, self.first)
        if height <= 1 or span >= 1:
            return None
        top = max(0.0, self.first) * height
        length = max(28.0, span * height)
        bottom = min(height, top + length)
        return max(0.0, bottom - length), bottom

    def redraw(self):
        self.delete("all")
        bounds = self.thumb_bounds()
        if bounds is None:
            self.configure(cursor="arrow")
            return
        self.configure(cursor="arrow")
        top, bottom = bounds
        color = self.active_color if self.hover or self.dragging else self.thumb_color
        x = self.winfo_width() / 2
        self.create_line(x, top + 3, x, bottom - 3, width=6, capstyle="round", fill=color)

    def press(self, event):
        bounds = self.thumb_bounds()
        if bounds is None:
            return
        top, bottom = bounds
        self.dragging = True
        self.drag_offset = event.y - top if top <= event.y <= bottom else (bottom - top) / 2
        self.moveto(event.y)
        self.redraw()

    def drag(self, event):
        if self.dragging:
            self.moveto(event.y)

    def release(self, event):
        self.dragging = False
        self.redraw()

    def moveto(self, pointer_y):
        bounds = self.thumb_bounds()
        height = self.winfo_height()
        if bounds is None or height <= 1:
            return
        fraction = (pointer_y - self.drag_offset) / height
        fraction = min(max(fraction, 0.0), 1.0 - (self.last - self.first))
        self.command("moveto", fraction)


class ProjectList(ttk.Frame):
    """使用原生按钮展示项目，统一圆角选中态、键盘操作和长名称提示。"""

    def __init__(self, parent, *, background, color, typeface, on_select, on_remove=None,
                 selected_color=None, selected_typeface=None, selected_fill="#ffffff", hover_fill="#e9e8f6",
                 selected_hover_fill="#fbfaff", dot_color="#1fa04c", icon_kind="folder",
                 selected_icon_kind=None, halo="#ece8fb", icon_size=16, selected_icon_size=16,
                 icon_padx=11, selected_icon_padx=11, icon_gap=9, text_reserve=42, row_pady=3):
        super().__init__(parent, style="Side.TFrame")
        self.background = background
        self.icon_color = color
        self.selected_icon_color = selected_color or color
        self.row_fills = (selected_fill, hover_fill, selected_hover_fill)
        self.dot_color = dot_color
        self.icon_kind = icon_kind
        self.selected_icon_kind = selected_icon_kind
        self.halo = halo
        self.icon_size = icon_size
        self.selected_icon_size = selected_icon_size
        self.icon_padx = icon_padx
        self.selected_icon_padx = selected_icon_padx
        self.icon_gap = icon_gap
        self.text_reserve = text_reserve
        self.row_pady = row_pady
        self.typeface = typeface
        self.selected_typeface = selected_typeface or typeface
        self.on_select = on_select
        # 为 None 时项目行不提供移除入口。
        self.on_remove = on_remove
        self.rows = []
        self.buttons = []
        self.icons = []
        self.selected = ""
        # 上次渲染的条目与选中状态，用于只在选中项变化时局部替换行。
        self._entries = None
        self._statuses = None
        self._chosen = []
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
        self.scroll = ScrollThumb(self, background=background, thumb="#d8d2ea", active="#bdb3dd",
                                  command=self.canvas.yview)
        self.scroll.grid(row=0, column=1, sticky="ns", padx=(5, 0))
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.inner.bind("<Configure>", self.update_scroll_region)
        self.canvas.bind("<Configure>", self.resize)
        self.canvas.bind("<MouseWheel>", self.scroll_wheel)

    def set_rows(self, rows, selected, statuses=None):
        """rows 支持 (名称, 路径) 或 (名称, 路径, 图标类型)，完整值保留用于操作和提示。"""
        self.hide_tooltip()
        normalized = [
            (item[0], item[1], item[2] if len(item) > 2 else self.icon_kind)
            for item in rows
        ]
        names_and_paths = [item[:2] for item in normalized]
        if self._entries is not None and self.rows == names_and_paths and statuses == self._statuses:
            # 只重测字重或图标变化的行。后台发现目录类型改变时也保留键盘焦点。
            self.selected = selected
            for index, entry in enumerate(normalized):
                chosen = entry[1] == selected
                if chosen != self._chosen[index] or entry != self._entries[index]:
                    self._update_row(index, entry, chosen)
                    self._chosen[index] = chosen
            self._entries = normalized
            self.after_idle(self.ensure_selected_visible)
            return
        for button in self.buttons:
            button.destroy()
        self.selected = selected
        self._entries = normalized
        self._statuses = statuses
        self._chosen = [path == selected for _, path, _ in normalized]
        self.buttons, self.icons = [], []
        for index, entry in enumerate(normalized):
            button, icon = self._create_row(index, entry, self._chosen[index], statuses)
            self.buttons.append(button)
            self.icons.append(icon)
        self.rows = names_and_paths
        if self.canvas.winfo_width() > 1:
            self.fit_names()
        self.after_idle(self.fit_names)
        self.after_idle(self.ensure_selected_visible)

    def _create_row(self, index, entry, chosen, statuses):
        """创建并放置单个项目行，返回这个行的按钮与图标叠加对象。"""
        name, path, row_icon = entry
        selected_fill, hover_fill, selected_hover_fill = self.row_fills
        row_fill = selected_fill if chosen else self.background
        row_hover = selected_hover_fill if chosen else hover_fill
        button = ttk.Button(
            self.inner, text=name, width=1,
            style="SelectedProject.TButton" if chosen else "Project.TButton",
            command=lambda value=path: self.on_select(value),
        )
        button.grid(row=index, column=0, sticky="ew", pady=(0, self.row_pady))
        if chosen and self.selected_icon_kind:
            kind, size, padx = self.selected_icon_kind, self.selected_icon_size, self.selected_icon_padx
        else:
            kind, size, padx = row_icon, self.icon_size, self.icon_padx
        icon = ButtonIcon(
            button, kind, size=size,
            color=self.selected_icon_color if chosen else self.icon_color,
            font=self.selected_typeface if chosen else self.typeface, bg=row_fill, hover_bg=row_hover, padx=padx,
            gap=self.icon_gap - (size - self.icon_size), anchor="w", halo=self.halo,
            offset_y=0,
        )
        # 绿点只标记本次打开期间真实同步成功过的项目，不猜测历史状态。
        if statuses and statuses.get(path):
            tk.Label(
                button, text="●", foreground=self.dot_color, background=row_fill,
                font=(self.typeface.actual("family"), 8),
            ).place(relx=1.0, x=-11, rely=0.5, anchor="e")
        button.bind("<Enter>", lambda event, item=index: self.schedule_tooltip(item), add="+")
        button.bind("<Leave>", lambda event: self.hide_tooltip(), add="+")
        button.bind("<FocusIn>", lambda event, value=path: self.ensure_selected_visible(value), add="+")
        button.bind("<FocusOut>", lambda event: self.hide_tooltip(), add="+")
        button.bind("<MouseWheel>", self.scroll_wheel)
        for key in ("Up", "Down", "Home", "End"):
            button.bind(f"<{key}>", lambda event, item=index: self.navigate(event, item))
        if self.on_remove is not None:
            # macOS 右键（含 Control＋单击）报 Button-2，Windows 为 Button-3；直接走确认框。
            for sequence in ("<Button-2>", "<Button-3>", "<Delete>", "<BackSpace>"):
                button.bind(sequence, lambda event, value=path: self.request_remove(value))
                if sequence.startswith("<Button"):
                    icon.canvas.bind(sequence, lambda event, value=path: self.request_remove(value))
        button.state(("!disabled",) if self.enabled else ("disabled",))
        return button, icon

    def _update_row(self, index, entry, chosen):
        """原地更新选中状态变化的单行样式与图标，避免销毁重建整行造成闪烁。"""
        _, _, row_icon = entry
        selected_fill, hover_fill, selected_hover_fill = self.row_fills
        row_fill = selected_fill if chosen else self.background
        row_hover = selected_hover_fill if chosen else hover_fill
        if chosen and self.selected_icon_kind:
            kind, size, padx = self.selected_icon_kind, self.selected_icon_size, self.selected_icon_padx
        else:
            kind, size, padx = row_icon, self.icon_size, self.icon_padx
        button = self.buttons[index]
        button.configure(style="SelectedProject.TButton" if chosen else "Project.TButton")
        typeface = self.selected_typeface if chosen else self.typeface
        label = ellipsize(entry[0], typeface, max(20, self.canvas.winfo_width() - self.text_reserve))
        if button.cget("text") != label:
            button.configure(text=label)
        self.icons[index].update_style(
            kind=kind, size=size, padx=padx,
            color=self.selected_icon_color if chosen else self.icon_color,
            font=typeface,
            bg=row_fill, hover_bg=row_hover,
            gap=self.icon_gap - (size - self.icon_size),
        )

    def resize(self, event):
        self.canvas.itemconfigure(self.window, width=event.width)
        self.fit_names()
        self.after_idle(self.refresh_scrollbar)

    def update_scroll_region(self, event):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        # 首次布局时子按钮的位置晚于容器创建，需等布局完成后再定位当前项目。
        self.after_idle(self.ensure_selected_visible)
        self.after_idle(self.refresh_scrollbar)

    def refresh_scrollbar(self):
        """列表增删后主动同步一次，确保隐藏样式与内容高度一致。"""
        if self.canvas.winfo_exists():
            self.scroll.set(*self.canvas.yview())

    def fit_names(self):
        for (name, _), button, icon in zip(self.rows, self.buttons, self.icons):
            # 为左侧图标、右侧状态点、间距和焦点边框预留空间，不能只按文字宽度截取。
            available = max(20, self.canvas.winfo_width() - self.text_reserve)
            label = ellipsize(name, icon.font, available)
            if button.cget("text") != label:
                button.configure(text=label)
            icon.layout()

    def state(self, statespec=None):
        """容器禁用不会自动传给子按钮，同步期间逐个禁用项目操作。

        不把 disabled 写到 ttk::frame 自身：ttk 会把状态传给子滚动条，
        macOS 会改用原生禁用滚动条渲染，留下灰色竖条。禁用态未变化时跳过子按钮刷新。
        """
        if statespec is not None:
            enabled = "disabled" not in statespec
            if enabled == self.enabled:
                return ()
            self.enabled = enabled
            for button in self.buttons:
                button.state(("!disabled",) if enabled else ("disabled",))
        return ()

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

    def request_remove(self, path):
        """右键或删除键先确认目标仍在当前列表中再回调，由窗口弹确认框。"""
        if self.enabled and any(row_path == path for _, row_path in self.rows):
            self.hide_tooltip()
            self.on_remove(path)
        return "break"

    def navigate(self, event, index):
        """方向键和鼠标使用同一选择入口，继续保存上次选中的项目。"""
        if self.enabled:
            target = {"Up": max(0, index - 1), "Down": min(len(self.rows) - 1, index + 1),
                      "Home": 0, "End": len(self.rows) - 1}[event.keysym]
            self.on_select(self.rows[target][1])
            self.focus_set()
        return "break"

    def scroll_wheel(self, event):
        if self.inner.winfo_height() > self.canvas.winfo_height() and event.delta:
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


class ToggleSwitch(IconCanvas):
    """自绘圆角开关；值保存在调用方的 BooleanVar，点击与空格语义一致。"""

    def __init__(self, parent, *, variable, background, on_color="#6a5cf5",
                 off_color="#ded9ea", knob_color="#ffffff", width=42, height=24):
        super().__init__(parent, width=width, height=height, background=background,
                         highlightthickness=0, takefocus=True, cursor="hand2")
        self.variable = variable
        self.on_color, self.off_color, self.knob_color = on_color, off_color, knob_color
        self.width, self.height = width, height
        self.enabled = True
        self.hover = False
        self.bind("<Enter>", lambda event: self.set_hover(True))
        self.bind("<Leave>", lambda event: self.set_hover(False))
        self.bind("<Button-1>", self.invoke)
        self.bind("<space>", self.invoke)
        self.bind("<Return>", self.invoke)
        self.bind("<FocusIn>", lambda event: self.draw())
        self.bind("<FocusOut>", lambda event: self.draw())
        variable.trace_add("write", lambda *args: self.draw())
        self.draw()

    def set_hover(self, hover):
        """鼠标停留时加深开启态轨道，保留白色滑块与键盘焦点描边。"""
        self.hover = hover
        self.draw()

    def invoke(self, event=None):
        if self.enabled:
            self.variable.set(not self.variable.get())
            self.focus_set()
        return "break"

    def state(self, statespec=None):
        """模拟 ttk 的 state 协议，继承默认连接时随输入框一起禁用。"""
        if statespec is not None:
            if "disabled" in statespec:
                self.enabled = False
            elif "!disabled" in statespec:
                self.enabled = True
            self.configure(cursor="hand2" if self.enabled else "arrow", takefocus=self.enabled)
            self.draw()
        return ()

    def draw(self):
        if not self.winfo_exists():
            return
        self.delete("all")
        on = bool(self.variable.get())
        if self.enabled:
            active = blend_color(self.on_color, "#000000", 0.08) if self.hover else self.on_color
            track, knob = (active, self.knob_color) if on else (self.off_color, self.knob_color)
        else:
            track, knob = ("#c9c3e8" if on else "#ebe8f2"), "#f7f6fb"
        width, height = self.width, self.height
        radius = height / 2
        self.create_oval(0, 0, height, height, fill=track, outline=track)
        self.create_oval(width - height, 0, width, height, fill=track, outline=track)
        self.create_rectangle(radius, 0, width - radius, height, fill=track, outline="")
        size = height - 6
        x = width - 3 - size if on else 3
        self.create_oval(x, 3, x + size, 3 + size, fill=knob, outline="")
        if self.focus_get() is self:
            points = (
                radius, 1, width - radius, 1, width - 2, 1, width - 2, radius,
                width - 2, height - radius, width - 2, height - 2, width - radius, height - 2,
                radius, height - 2, 2, height - 2, 2, height - radius, 2, radius, 2, 1,
            )
            self.create_polygon(points, smooth=True, splinesteps=18, fill="", outline="#8b7ff7", width=1.4)


class CheckItem(tk.Frame):
    """方形勾选：方块与文字都可点击，空格键切换，用于破坏性选项。"""

    def __init__(self, parent, *, text, variable, background, typeface,
                 accent="#6a5cf5", foreground="#211f2e"):
        super().__init__(parent, background=background)
        self.variable = variable
        self.background, self.accent = background, accent
        self.foreground = foreground
        self.enabled = True
        self.canvas = IconCanvas(self, width=18, height=18, background=background,
                                highlightthickness=0, takefocus=True, cursor="hand2")
        self.canvas.pack(side="left")
        self.label = tk.Label(self, text=text, background=background, foreground=foreground,
                              font=typeface, cursor="hand2")
        self.label.pack(side="left", padx=(8, 0))
        for widget in (self, self.canvas, self.label):
            widget.bind("<Button-1>", self.invoke)
        self.canvas.bind("<space>", self.invoke)
        self.canvas.bind("<Return>", self.invoke)
        self.canvas.bind("<FocusIn>", lambda event: self.draw())
        self.canvas.bind("<FocusOut>", lambda event: self.draw())
        variable.trace_add("write", lambda *args: self.draw())
        self.draw()

    def invoke(self, event=None):
        if self.enabled:
            self.variable.set(not self.variable.get())
            self.canvas.focus_set()
        return "break"

    def state(self, statespec=None):
        if statespec is not None:
            if "disabled" in statespec:
                self.enabled = False
            elif "!disabled" in statespec:
                self.enabled = True
            self.canvas.configure(cursor="hand2" if self.enabled else "arrow", takefocus=self.enabled)
            self.label.configure(
                cursor="hand2" if self.enabled else "arrow",
                foreground=self.foreground if self.enabled else "#9a95ab",
            )
            self.draw()
        return ()

    def draw(self):
        if not self.canvas.winfo_exists():
            return
        self.canvas.delete("all")
        checked = bool(self.variable.get())
        if not self.enabled:
            fill, outline, mark = ("#e9e6f1", "#dcd7e8", "#b6b1c4") if checked else ("#f4f2f9", "#ddd9e8", "")
        elif checked:
            fill, outline, mark = self.accent, self.accent, "#ffffff"
        else:
            fill, outline, mark = "#fbfafe", "#c9c5d8", ""
        points = (5, 1, 13, 1, 17, 1, 17, 5, 17, 13, 17, 17, 13, 17, 5, 17,
                  1, 17, 1, 13, 1, 5, 1, 1)
        self.canvas.create_polygon(points, smooth=True, splinesteps=12, fill=fill, outline=outline, width=1.4)
        if mark:
            self.canvas.create_line(5, 9.4, 8, 12.4, 13.5, 5.6, fill=mark, width=2,
                                    capstyle="round", joinstyle="round")
        if self.canvas.focus_get() is self.canvas:
            self.canvas.create_polygon(points, smooth=True, splinesteps=12, fill="", outline="#5949e5", width=2)



def descends_from(widget, ancestor):
    """判断控件是否位于另一个控件之下，用于判断浮层内外的点击与焦点。"""
    while widget is not None:
        if widget is ancestor:
            return True
        widget = getattr(widget, "master", None)
    return False
