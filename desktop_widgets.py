"""桌面工作台的圆角容器和原生按钮外观，不依赖额外 GUI 组件。"""

import ctypes
import ctypes.util
import math
import platform
import sys
import tkinter as tk
from functools import lru_cache
from pathlib import Path
from tkinter import font as tkfont, ttk


# NSWindowStyleMaskFullSizeContentView：内容视图延伸进标题栏区域。
_FULLSIZE_CONTENT_MASK = 1 << 15
_objc_library = None
_graphics_library = None


class _NSRect(ctypes.Structure):
    _fields_ = (
        ("x", ctypes.c_double),
        ("y", ctypes.c_double),
        ("width", ctypes.c_double),
        ("height", ctypes.c_double),
    )


def _objc():
    """按需加载系统 Objective-C 运行时，只用标准库 ctypes，不引入 pyobjc。"""
    global _objc_library
    if _objc_library is None:
        library = ctypes.CDLL(ctypes.util.find_library("objc") or "/usr/lib/libobjc.A.dylib")
        library.objc_getClass.restype = ctypes.c_void_p
        library.objc_getClass.argtypes = (ctypes.c_char_p,)
        library.sel_registerName.restype = ctypes.c_void_p
        library.sel_registerName.argtypes = (ctypes.c_char_p,)
        _objc_library = library
    return _objc_library


def _objc_send(target, selector, *args, restype=ctypes.c_void_p, argtypes=()):
    library = _objc()
    message = library.objc_msgSend
    message.restype = restype
    message.argtypes = (ctypes.c_void_p, ctypes.c_void_p, *argtypes)
    return message(target, library.sel_registerName(selector.encode("ascii")), *args)


def _objc_rect(target, selector):
    """读取 NSRect 返回值；Intel Mac 上结构体返回必须走 stret 变体。"""
    library = _objc()
    name = library.sel_registerName(selector.encode("ascii"))
    if platform.machine() == "x86_64":
        stret = library.objc_msgSend_stret
        stret.restype = None
        stret.argtypes = (ctypes.POINTER(_NSRect), ctypes.c_void_p, ctypes.c_void_p)
        rect = _NSRect()
        stret(ctypes.byref(rect), target, name)
        return rect
    message = library.objc_msgSend
    message.restype = _NSRect
    message.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    return message(target, name)


def _window_with_title(title):
    """按标题在当前进程的 NSWindow 中定位窗口，避免依赖 Tk 的内部句柄。"""
    library = _objc()
    application = _objc_send(library.objc_getClass(b"NSApplication"), "sharedApplication")
    windows = _objc_send(application, "windows")
    count = _objc_send(windows, "count", restype=ctypes.c_ulong)
    for index in range(count):
        candidate = _objc_send(windows, "objectAtIndex:", ctypes.c_ulong(index),
                               argtypes=(ctypes.c_ulong,))
        handle = _objc_send(candidate, "title")
        if not handle:
            continue
        raw = _objc_send(handle, "UTF8String", restype=ctypes.c_char_p)
        if raw and raw.decode("utf-8", "ignore") == title:
            return candidate
    return None


def adopt_macos_window_chrome(window, hide_title=False, hide_buttons=False):
    """macOS：内容铺满窗口且标题栏透明，返回标题栏需要让出的高度。

    Tk 默认保留不透明标题带，侧栏无法像原生窗口那样延伸到交通灯附近；
    这里直接调整系统窗口样式，其他平台或失败时保持原样并返回 0。
    """
    if sys.platform != "darwin":
        return 0
    try:
        window.update_idletasks()
        native = _window_with_title(window.title())
        if not native:
            return 0
        if hide_buttons:
            # 设置弹窗用取消、Esc 或保存退出，不展示无实际用途的系统窗口按钮。
            for kind in range(3):
                button = _objc_send(native, "standardWindowButton:", kind, argtypes=(ctypes.c_ulong,))
                _objc_send(button, "setHidden:", True, restype=None, argtypes=(ctypes.c_bool,))
        style = _objc_send(native, "styleMask", restype=ctypes.c_ulong)
        if style & _FULLSIZE_CONTENT_MASK:
            return 0
        frame = _objc_rect(native, "frame")
        layout = _objc_rect(native, "contentLayoutRect")
        offset = int(round(frame.height - layout.height)) or 28
        _objc_send(native, "setStyleMask:", ctypes.c_ulong(style | _FULLSIZE_CONTENT_MASK),
                   argtypes=(ctypes.c_ulong,))
        _objc_send(native, "setTitlebarAppearsTransparent:", ctypes.c_bool(True),
                   argtypes=(ctypes.c_bool,))
        _objc_send(native, "setTitleVisibility:", ctypes.c_long(1 if hide_title else 0),
                   argtypes=(ctypes.c_long,))
        window.update_idletasks()
        return offset
    except Exception:
        # 外观增强属于可选效果，任何异常都退回系统默认标题栏，不影响同步功能。
        return 0


def _graphics():
    """只加载系统 Core Graphics，用原生路径绘制小图标，不引入图像依赖。"""
    global _graphics_library
    if _graphics_library is None:
        library = ctypes.CDLL(ctypes.util.find_library("CoreGraphics"))
        pointer, number = ctypes.c_void_p, ctypes.c_double
        functions = {
            "CGPathCreateMutable": (pointer, ()),
            "CGPathMoveToPoint": (None, (pointer, pointer, number, number)),
            "CGPathAddLineToPoint": (None, (pointer, pointer, number, number)),
            "CGPathAddQuadCurveToPoint": (None, (pointer, pointer, number, number, number, number)),
            "CGPathAddEllipseInRect": (None, (pointer, pointer, _NSRect)),
            "CGPathAddRect": (None, (pointer, pointer, _NSRect)),
            "CGPathAddArc": (None, (pointer, pointer, number, number, number, number, number, ctypes.c_bool)),
            "CGPathCloseSubpath": (None, (pointer,)),
            "CGPathRelease": (None, (pointer,)),
            "CGColorCreateSRGB": (pointer, (number, number, number, number)),
            "CGColorRelease": (None, (pointer,)),
        }
        for name, (result, args) in functions.items():
            function = getattr(library, name)
            function.restype, function.argtypes = result, args
        _graphics_library = library
    return _graphics_library


class IconCanvas(tk.Canvas):
    """保留 Canvas 的点击与焦点，Mac 用不接收鼠标事件的原生图层绘制清晰线条。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._native_layer = None
        self._paint_after = None
        self._native_enabled = sys.platform == "darwin"
        self._owner = self.winfo_toplevel()
        self._ancestors = set()
        ancestor = self.master
        while ancestor is not None:
            self._ancestors.add(ancestor)
            if ancestor is self._owner:
                break
            ancestor = ancestor.master
        self.bind("<Map>", self._queue_paint, add="+")
        self.bind("<Configure>", self._queue_paint, add="+")
        self.bind("<Unmap>", self._release_layer, add="+")
        self.bind("<Destroy>", self._destroy_layer, add="+")
        # 滚动列表移动的是祖先窗口，图层也必须更新裁切范围，不能浮在列表外。
        self._move_binding = self._owner.bind("<Configure>", self._ancestor_moved, add="+")

    def _ancestor_moved(self, event):
        if event.widget in self._ancestors:
            self._queue_paint()

    def _queue_paint(self, event=None):
        if self._native_enabled and self._paint_after is None:
            self._paint_after = self.after_idle(self._paint_native)

    def _create(self, *args, **kwargs):
        item = super()._create(*args, **kwargs)
        self._queue_paint()
        return item

    def delete(self, *args):
        super().delete(*args)
        self._queue_paint()

    def configure(self, cnf=None, **kwargs):
        result = super().configure(cnf, **kwargs)
        if cnf or kwargs:
            self._queue_paint()
        return result

    config = configure

    def tag_lower(self, *args):
        super().tag_lower(*args)
        self._queue_paint()

    def _release_layer(self, event=None):
        if self._paint_after is not None:
            self.after_cancel(self._paint_after)
            self._paint_after = None
        if self._native_layer:
            _objc_send(self._native_layer, "removeFromSuperlayer", restype=None)
            _objc_send(self._native_layer, "release", restype=None)
            self._native_layer = None

    def _destroy_layer(self, event):
        self._release_layer()
        self._owner.unbind("<Configure>", self._move_binding)

    def _set_color(self, layer, selector, color):
        """沿用 Tk 的 sRGB 颜色，避免渐变按钮中的图标出现异色背景。"""
        native = None
        if color:
            rgb = self.winfo_rgb(color)
            native = _graphics().CGColorCreateSRGB(*(value / 65535 for value in rgb), 1.0)
        _objc_send(layer, selector, native, restype=None, argtypes=(ctypes.c_void_p,))
        if native:
            _graphics().CGColorRelease(native)

    def _paint_native(self):
        self._paint_after = None
        if not self.winfo_ismapped():
            return
        try:
            native = _window_with_title(self._owner.title())
            if not native:
                return
            self._backing_scale = _objc_send(native, "backingScaleFactor", restype=ctypes.c_double)
            content = _objc_send(native, "contentView")
            _objc_send(content, "setWantsLayer:", True, restype=None, argtypes=(ctypes.c_bool,))
            if self._native_layer is None:
                self._native_layer = _objc_send(_objc_send(_objc().objc_getClass(b"CALayer"), "alloc"), "init")
                parent = _objc_send(content, "layer")
                _objc_send(parent, "addSublayer:", self._native_layer, restype=None, argtypes=(ctypes.c_void_p,))
                _objc_send(self._native_layer, "setMasksToBounds:", True, restype=None, argtypes=(ctypes.c_bool,))
            _objc_send(self._native_layer, "setContentsScale:", self._backing_scale,
                       restype=None, argtypes=(ctypes.c_double,))
            x, y, width, height = self.winfo_rootx(), self.winfo_rooty(), self.winfo_width(), self.winfo_height()
            inset = int(self.cget("highlightthickness")) + int(self.cget("borderwidth"))
            left, top, right, bottom = x + inset, y + inset, x + width - inset, y + height - inset
            for ancestor in self._ancestors:
                ax, ay = ancestor.winfo_rootx(), ancestor.winfo_rooty()
                left, top = max(left, ax), max(top, ay)
                right, bottom = min(right, ax + ancestor.winfo_width()), min(bottom, ay + ancestor.winfo_height())
            hidden = right <= left or bottom <= top
            _objc_send(self._native_layer, "setHidden:", hidden, restype=None, argtypes=(ctypes.c_bool,))
            if hidden:
                return
            frame = _NSRect(left - self._owner.winfo_rootx(),
                            self._owner.winfo_height() - bottom + self._owner.winfo_rooty(), right - left, bottom - top)
            # 关闭图层的隐式动画，悬停变色、滚动和窗口缩放时立即跟随 Tk。
            transaction = _objc().objc_getClass(b"CATransaction")
            _objc_send(transaction, "begin", restype=None)
            try:
                _objc_send(transaction, "setDisableActions:", True, restype=None, argtypes=(ctypes.c_bool,))
                _objc_send(self._native_layer, "setFrame:", frame, restype=None, argtypes=(_NSRect,))
                self._set_color(self._native_layer, "setBackgroundColor:", self.cget("background"))
                _objc_send(self._native_layer, "setSublayers:", None, restype=None, argtypes=(ctypes.c_void_p,))
                occlusion = getattr(self, "native_occlusion", None)
                if occlusion is not None:
                    # 卡片底图仅覆盖边缘，给 Tk 绘制的文字、输入框和其他内容留出完整区域。
                    graphics = _graphics()
                    mask_path = graphics.CGPathCreateMutable()
                    try:
                        graphics.CGPathAddRect(mask_path, None, _NSRect(0, 0, right - left, bottom - top))
                        hole = _NSRect(occlusion.winfo_rootx() - left,
                                       bottom - occlusion.winfo_rooty() - occlusion.winfo_height(),
                                       occlusion.winfo_width(), occlusion.winfo_height())
                        graphics.CGPathAddRect(mask_path, None, hole)
                        mask = _objc_send(_objc().objc_getClass(b"CAShapeLayer"), "layer")
                        _objc_send(mask, "setPath:", mask_path, restype=None, argtypes=(ctypes.c_void_p,))
                        rule = _objc_send(_objc().objc_getClass(b"NSString"), "stringWithUTF8String:",
                                          b"even-odd", argtypes=(ctypes.c_char_p,))
                        _objc_send(mask, "setFillRule:", rule, restype=None, argtypes=(ctypes.c_void_p,))
                        _objc_send(self._native_layer, "setMask:", mask, restype=None, argtypes=(ctypes.c_void_p,))
                    finally:
                        graphics.CGPathRelease(mask_path)
                for item in self.find_all():
                    self._paint_item(item, x - left, bottom - y - height, width, height)
            finally:
                _objc_send(transaction, "commit", restype=None)
        except (AttributeError, OSError, tk.TclError, ValueError):
            # 原生增强失败时继续显示 Canvas 原图，控件仍可操作。
            self._release_layer()
            self._native_enabled = False

    def _paint_item(self, item, dx, dy, width, height):
        graphics = _graphics()
        kind = self.type(item)
        coords = self.coords(item)
        ox, oy = self.canvasx(0), self.canvasy(0)
        # Tk 从左上角向下计数，原生图层从左下角向上计数，同时保留焦点边框的内缩。
        points = [(coords[i] - ox, height + oy - coords[i + 1]) for i in range(0, len(coords), 2)]
        path = graphics.CGPathCreateMutable()
        try:
            if kind in ("line", "polygon"):
                smooth = kind == "polygon" and self.itemcget(item, "smooth") not in ("", "0", "false")
                if smooth:
                    first = ((points[-1][0] + points[0][0]) / 2, (points[-1][1] + points[0][1]) / 2)
                    graphics.CGPathMoveToPoint(path, None, *first)
                    for index, point in enumerate(points):
                        following = points[(index + 1) % len(points)]
                        end = ((point[0] + following[0]) / 2, (point[1] + following[1]) / 2)
                        graphics.CGPathAddQuadCurveToPoint(path, None, *point, *end)
                else:
                    graphics.CGPathMoveToPoint(path, None, *points[0])
                    for point in points[1:]:
                        graphics.CGPathAddLineToPoint(path, None, *point)
                if kind == "polygon":
                    graphics.CGPathCloseSubpath(path)
            elif kind in ("oval", "rectangle"):
                (x0, y0), (x1, y1) = points
                rect = _NSRect(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
                draw = graphics.CGPathAddEllipseInRect if kind == "oval" else graphics.CGPathAddRect
                draw(path, None, rect)
            elif kind == "arc":
                (x0, y0), (x1, y1) = points
                start = math.radians(float(self.itemcget(item, "start")))
                extent = math.radians(float(self.itemcget(item, "extent")))
                graphics.CGPathAddArc(path, None, (x0 + x1) / 2, (y0 + y1) / 2,
                                      abs(x1 - x0) / 2, start, start + extent, extent < 0)
            else:
                raise ValueError("不支持的原生图标图元")
            shape = _objc_send(_objc().objc_getClass(b"CAShapeLayer"), "layer")
            _objc_send(shape, "setContentsScale:", self._backing_scale,
                       restype=None, argtypes=(ctypes.c_double,))
            _objc_send(shape, "setFrame:", _NSRect(dx, dy, width, height), restype=None, argtypes=(_NSRect,))
            _objc_send(shape, "setPath:", path, restype=None, argtypes=(ctypes.c_void_p,))
            fill = self.itemcget(item, "fill") if kind != "arc" else ""
            outline = fill if kind == "line" else self.itemcget(item, "outline")
            self._set_color(shape, "setFillColor:", "" if kind == "line" else fill)
            self._set_color(shape, "setStrokeColor:", outline)
            _objc_send(shape, "setLineWidth:", float(self.itemcget(item, "width")),
                       restype=None, argtypes=(ctypes.c_double,))
            rounded = _objc_send(_objc().objc_getClass(b"NSString"), "stringWithUTF8String:",
                                 b"round", argtypes=(ctypes.c_char_p,))
            for selector in ("setLineCap:", "setLineJoin:"):
                _objc_send(shape, selector, rounded, restype=None, argtypes=(ctypes.c_void_p,))
            dash = self.itemcget(item, "dash")
            if dash:
                values = [_objc_send(_objc().objc_getClass(b"NSNumber"), "numberWithDouble:", float(value),
                                     argtypes=(ctypes.c_double,)) for value in self.tk.splitlist(dash)]
                array = (ctypes.c_void_p * len(values))(*values)
                pattern = _objc_send(_objc().objc_getClass(b"NSArray"), "arrayWithObjects:count:",
                                      array, len(values), argtypes=(ctypes.c_void_p, ctypes.c_ulong))
                _objc_send(shape, "setLineDashPattern:", pattern, restype=None, argtypes=(ctypes.c_void_p,))
            _objc_send(self._native_layer, "addSublayer:", shape, restype=None, argtypes=(ctypes.c_void_p,))
        finally:
            graphics.CGPathRelease(path)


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


def blend_color(color, target, ratio):
    """按比例把颜色混向目标色；Canvas 没有 alpha，用近色分层模拟半透明。"""
    ratio = max(0.0, min(1.0, ratio))
    values = [
        int(color[index:index + 2], 16) * (1 - ratio) + int(target[index:index + 2], 16) * ratio
        for index in (1, 3, 5)
    ]
    return "#" + "".join(f"{round(value):02x}" for value in values)


def rounded_points(width, height, margin, radius, top=0):
    """按圆弧生成四角，避免不同 Tk 版本的平滑插值改变实际半径。"""
    radius = max(1.0, min(radius, (width - 2 * margin) / 2, (height - top - 2 * margin) / 2))
    left, right = margin + radius, width - margin - radius
    upper, lower = top + margin + radius, height - margin - radius
    points = []
    for cx, cy, start in ((right, upper, -90), (right, lower, 0), (left, lower, 90), (left, upper, 180)):
        for angle in range(start, start + 91, 10):
            rad = math.radians(angle)
            points.extend((cx + radius * math.cos(rad), cy + radius * math.sin(rad)))
    return points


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
            backdrop = "#010203"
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


@lru_cache(maxsize=1024)
def _corner_coverage(x, y, radius):
    """同半径的四个角和各个按钮状态共用采样结果，避免启动时逐张重复计算。"""
    inner = outer = 0
    for sy in range(8):
        for sx in range(8):
            distance = (radius - x - (sx + 0.5) / 8) ** 2 + (radius - y - (sy + 0.5) / 8) ** 2
            outer += distance <= radius ** 2
            inner += distance <= (radius - 1) ** 2
    return inner, outer - inner, 64 - outer


def _rounded_image(master, fill, border, background, height=26, radius=10, gradient=None):
    """只对圆角做 8×8 边缘采样，直边与内部直接填色。"""
    size = 26
    # 九宫格中间至少保留一个像素供主题平铺，否则输入框中间会透出系统灰底。
    height = max(height, radius * 2 + 1)
    palette = [tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))
               for color in (fill, border, background)]
    rows = []
    for y in range(height):
        if gradient:
            fill = blend_color(*gradient, y / (height - 1))
            palette[0] = tuple(int(fill[index:index + 2], 16) for index in (1, 3, 5))
        row = []
        for x in range(size):
            dx, dy = min(x, size - 1 - x), min(y, height - 1 - y)
            if dx >= radius or dy >= radius:
                row.append(border if dx == 0 or dy == 0 else fill)
                continue
            weights = _corner_coverage(dx, dy, radius)
            channels = [sum(value * weight for value, weight in zip(channel, weights)) for channel in zip(*palette)]
            row.append("#" + "".join(f"{round(value / 64):02x}" for value in channels))
        rows.append("{" + " ".join(row) + "}")
    photo = tk.PhotoImage(master=master, width=size, height=height)
    photo.put(" ".join(rows))
    return photo


def _gradient_tile(master, size, radius, start, end, background):
    """对角渐变的圆角方块；边缘按 8×8 采样抗锯齿，用作品牌图标底板。"""
    top = [int(start[index:index + 2], 16) for index in (1, 3, 5)]
    bottom = [int(end[index:index + 2], 16) for index in (1, 3, 5)]
    back = [int(background[index:index + 2], 16) for index in (1, 3, 5)]
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            ratio = (x + y) / max(1, 2 * (size - 1))
            color = [top[index] + (bottom[index] - top[index]) * ratio for index in range(3)]
            dx, dy = min(x, size - 1 - x), min(y, size - 1 - y)
            coverage = 1 if dx >= radius or dy >= radius else 1 - _corner_coverage(dx, dy, radius)[2] / 64
            row.append("#" + "".join(
                f"{round(color[index] * coverage + back[index] * (1 - coverage)):02x}" for index in range(3)
            ))
        rows.append("{" + " ".join(row) + "}")
    photo = tk.PhotoImage(master=master, width=size, height=size)
    photo.put(" ".join(rows))
    return photo


def brand_logo(parent, size, *, background, start="#887afb", end="#4943bb"):
    """Mac 用原生图像视图保留 Retina 像素，其他环境保留现有的矢量图标。"""
    canvas = tk.Canvas(parent, width=size, height=size, background=background,
                       highlightthickness=0, takefocus=False)
    tile = _gradient_tile(canvas, size, round(size * 0.24), start, end, background)
    canvas.create_image(0, 0, anchor="nw", image=tile)
    canvas.image = tile
    unit = size / 30
    for angle in (22, 202):
        canvas.create_arc(5 * unit, 5 * unit, 25 * unit, 25 * unit, start=angle, extent=152,
                          style="arc", outline="#ffffff", width=1.7 * unit)
    for points in ((20, 11, 25, 13, 25, 8), (5, 17, 10, 19, 5, 22)):
        canvas.create_polygon(*(v * unit for v in points), fill="#ffffff", outline="")
    for points in ((13, 13, 10, 15, 13, 17), (17, 13, 20, 15, 17, 17)):
        canvas.create_line(*(v * unit for v in points), fill="#dedbff", width=1.2 * unit, capstyle="round")
    if sys.platform == "darwin":
        native_view = None

        def release_view(event=None):
            nonlocal native_view
            if native_view:
                _objc_send(native_view, "removeFromSuperview", restype=None)
                _objc_send(native_view, "release", restype=None)
                native_view = None

        def place_view(event=None):
            nonlocal native_view
            window = canvas.winfo_toplevel()
            if not canvas.winfo_ismapped():
                return
            try:
                native = _window_with_title(window.title())
                if not native:
                    return
                content = _objc_send(native, "contentView")
                if native_view is None:
                    path = str(Path(__file__).resolve().parent / "assets" / "app-icon.png")
                    source = _objc_send(_objc().objc_getClass(b"NSString"), "stringWithUTF8String:",
                                        path.encode("utf-8"), argtypes=(ctypes.c_char_p,))
                    picture = _objc_send(_objc_send(_objc().objc_getClass(b"NSImage"), "alloc"),
                                         "initWithContentsOfFile:", source, argtypes=(ctypes.c_void_p,))
                    if not picture:
                        return
                    native_view = _objc_send(_objc_send(_objc().objc_getClass(b"NSImageView"), "alloc"), "init")
                    _objc_send(native_view, "setImage:", picture, argtypes=(ctypes.c_void_p,), restype=None)
                    _objc_send(picture, "release", restype=None)
                    if not native_view:
                        return
                    _objc_send(native_view, "setImageScaling:", 3, argtypes=(ctypes.c_long,), restype=None)
                    # Cocoa 使用左下角原点时，让下边距随窗口高度伸缩，图标保持贴近顶部。
                    flipped = _objc_send(content, "isFlipped", restype=ctypes.c_bool)
                    _objc_send(native_view, "setAutoresizingMask:", 32 if flipped else 8,
                               argtypes=(ctypes.c_ulong,), restype=None)
                    _objc_send(content, "addSubview:", native_view, argtypes=(ctypes.c_void_p,), restype=None)
                # PNG 自带透明外缘，补回边距后，实际紫色底板仍占原来的 size 像素。
                extent = round(size * 1.17)
                inset = (extent - size) / 2
                x = canvas.winfo_rootx() - window.winfo_rootx() - inset
                y = canvas.winfo_rooty() - window.winfo_rooty() - inset
                if not _objc_send(content, "isFlipped", restype=ctypes.c_bool):
                    y = window.winfo_height() - y - extent
                _objc_send(native_view, "setFrame:", _NSRect(x, y, extent, extent),
                           argtypes=(_NSRect,), restype=None)
                canvas.delete("all")
            except (AttributeError, OSError, tk.TclError):
                release_view()

        canvas.bind("<Map>", place_view, add="+")
        canvas.bind("<Configure>", place_view, add="+")
        canvas.bind("<Unmap>", release_view, add="+")
        canvas.bind("<Destroy>", release_view, add="+")
    return canvas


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
    style.element_create(
        element, "image", images[0], ("disabled", images[1]), ("pressed", images[2]),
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
    style.map(name, foreground=[("disabled", disabled_foreground), ("!disabled", foreground)])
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
        for button in self.buttons:
            button.destroy()
        normalized = [
            (item[0], item[1], item[2] if len(item) > 2 else self.icon_kind)
            for item in rows
        ]
        self.rows = [(name, path) for name, path, _ in normalized]
        self.buttons, self.icons, self.selected = [], [], selected
        for index, (name, path, row_icon) in enumerate(normalized):
            chosen = path == selected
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
            self.buttons.append(button)
            self.icons.append(icon)
        self.after_idle(self.fit_names)
        self.after_idle(self.ensure_selected_visible)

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
            button.configure(text=ellipsize(name, icon.font, available))
            icon.layout()

    def state(self, statespec=None):
        """容器禁用不会自动传给子按钮，同步期间逐个禁用项目操作。

        不把 disabled 写到 ttk::frame 自身：ttk 会把状态传给子滚动条，
        macOS 会改用原生禁用滚动条渲染，留下灰色竖条。
        """
        if statespec is not None:
            if "disabled" in statespec:
                self.enabled = False
            elif "!disabled" in statespec:
                self.enabled = True
            for button in self.buttons:
                button.state(statespec)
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


_STROKE = 2.0


_ICONS = {
    "folder": [
        ("poly", [(2.5, 19), (2.5, 6), (4, 4.8), (9.2, 4.8), (11.2, 7.2), (20, 7.2),
                  (21.5, 8.4), (21.5, 19), (20, 20.2), (4, 20.2)], True),
    ],
    "search": [("ring", 10.5, 10.5, 6.2), ("line", 15.2, 15.2, 20, 20)],
    "branch": [
        ("ring", 6, 5, 2.5), ("ring", 6, 19, 2.5), ("ring", 16, 5, 2.5),
        ("line", 6, 7.5, 6, 16.5), ("line", 16, 7.5, 16, 9), ("arc", 6, 9, 10, 0, 90),
    ],
    "info": [("ring", 12, 12, 9), ("dot", 12, 7.6, 1.25), ("line", 12, 11.2, 12, 16.5)],
    "terminal": [
        ("poly", [(4.5, 17.5), (10.5, 11.5), (4.5, 5.5)], False),
        ("line", 12, 18.5, 20, 18.5),
    ],
    "layers": [
        ("poly", [(12, 2.5), (20.5, 7), (12, 11.5), (3.5, 7)], True),
        ("poly", [(3.5, 12), (12, 16.5), (20.5, 12)], False),
        ("poly", [(3.5, 16), (12, 20.5), (20.5, 16)], False),
    ],
    "eye": [("arc", 12, 16, 11, 201, 339), ("arc", 12, 8, 11, 21, 159), ("ring", 12, 12, 3)],
    "eye-off": [
        ("arc", 12, 16, 11, 201, 339), ("arc", 12, 8, 11, 21, 159),
        ("ring", 12, 12, 3), ("line", 3, 21, 21, 3),
    ],
    "sliders": [
        ("line", 3, 5.8, 13.4, 5.8), ("ring", 15.7, 5.8, 2.3), ("line", 18, 5.8, 21, 5.8),
        ("line", 3, 12, 6.2, 12), ("ring", 8.5, 12, 2.3), ("line", 10.8, 12, 21, 12),
        ("line", 3, 18.2, 11.7, 18.2), ("ring", 14, 18.2, 2.3), ("line", 16.3, 18.2, 21, 18.2),
    ],
    "pencil": [
        ("poly", [(4.5, 19.5), (6.2, 14.8), (16.2, 4.8), (19.2, 7.8), (9.2, 17.8), (4.5, 19.5)], True),
        ("line", 14.6, 6.4, 17.6, 9.4),
    ],
    "external": [
        ("poly", [(9.5, 4.5), (4.5, 4.5), (4.5, 19.5), (19.5, 19.5), (19.5, 14.5)], False),
        ("line", 11.5, 12.5, 19.5, 4.5),
        ("poly", [(14.5, 4.5), (19.5, 4.5), (19.5, 9.5)], False),
    ],
    "code": [
        ("poly", [(8.5, 7.5), (3.8, 12), (8.5, 16.5)], False),
        ("line", 13.2, 6.4, 10.6, 17.6),
        ("poly", [(15.5, 7.5), (20.2, 12), (15.5, 16.5)], False),
    ],
    "arrow-up": [("line", 12, 19, 12, 5.5), ("poly", [(6.6, 10.9), (12, 5.5), (17.4, 10.9)], False)],
    "arrow-down": [("line", 12, 5, 12, 18.5), ("poly", [(6.6, 13.1), (12, 18.5), (17.4, 13.1)], False)],
    "chevron-down": [("poly", [(5.8, 8.2), (12, 15.8), (18.2, 8.2)], False)],
    "plus": [("line", 12, 5, 12, 19), ("line", 5, 12, 19, 12)],
    "copy": [
        ("poly", [(8.5, 8.5), (8.5, 4.5), (19.5, 4.5), (19.5, 15.5), (15.5, 15.5)], False),
        ("poly", [(4.5, 8.5), (15.5, 8.5), (15.5, 19.5), (4.5, 19.5)], True),
    ],
    "trash": [
        ("line", 5, 6.5, 19, 6.5),
        ("poly", [(9.6, 6.5), (9.6, 4), (14.4, 4), (14.4, 6.5)], False),
        ("poly", [(6.5, 6.5), (7.3, 20.2), (16.7, 20.2), (17.5, 6.5)], False),
        ("line", 10.2, 10, 10.2, 16.5),
        ("line", 13.8, 10, 13.8, 16.5),
    ],
    "list": [
        ("line", 9, 6, 20, 6), ("line", 9, 12, 20, 12), ("line", 9, 18, 20, 18),
        ("dot", 4.5, 6, 1.4), ("dot", 4.5, 12, 1.4), ("dot", 4.5, 18, 1.4),
    ],
    "gear": [
        ("ring", 12, 12, 4.6),
        ("line", 12, 2.8, 12, 5.4), ("line", 12, 18.6, 12, 21.2),
        ("line", 2.8, 12, 5.4, 12), ("line", 18.6, 12, 21.2, 12),
        ("line", 5.5, 5.5, 7.3, 7.3), ("line", 16.7, 16.7, 18.5, 18.5),
        ("line", 5.5, 18.5, 7.3, 16.7), ("line", 16.7, 7.3, 18.5, 5.5),
    ],
    "refresh": [
        ("arc", 12, 12, 9, 0, 317), ("line", 18.74, 5.74, 21, 8),
        ("poly", [(21, 3), (21, 8), (16, 8)], False),
    ],
    "sync": [
        ("arc", 12, 12, 9, 0, -137.1), ("line", 5.26, 5.74, 3, 8), ("poly", [(3, 3), (3, 8), (8, 8)], False),
        ("arc", 12, 12, 9, 180, 42.9), ("line", 18.74, 18.26, 21, 16), ("poly", [(16, 16), (21, 16), (21, 21)], False),
    ],
    "swap": [
        ("line", 4, 12, 20, 12),
        ("poly", [(8, 8), (4, 12), (8, 16)], False),
        ("poly", [(16, 8), (20, 12), (16, 16)], False),
    ],
    "cloud-outline": [
        ("arc", 17, 14, 5, 90, -100),
        ("arc", 11, 10, 6, -5, -195),
        ("arc", 6.5, 14.5, 4.5, 255, 90),
        ("line", 6.5, 19, 17, 19),
    ],
    "cloud-up": [
        ("arc", 17.5, 13.5, 4.2, 55, -80),
        ("arc", 10.2, 10.2, 6.5, -18, -205),
        ("arc", 7.2, 14.6, 3.8, 195, 112),
        ("line", 12, 12.8, 12, 21), ("poly", [(8.4, 16.4), (12, 12.8), (15.6, 16.4)], False),
    ],
    "cloud-down": [
        ("arc", 17.5, 13.5, 4.2, 55, -80),
        ("arc", 10.2, 10.2, 6.5, -18, -205),
        ("arc", 7.2, 14.6, 3.8, 195, 112),
        ("line", 12, 12.8, 12, 21), ("poly", [(8.4, 17.4), (12, 21), (15.6, 17.4)], False),
    ],
    "lock": [
        ("poly", [(5, 11), (19, 11), (20, 12), (20, 19), (19, 20), (5, 20), (4, 19), (4, 12)], True),
        ("arc", 12, 9, 4, 180, 360), ("line", 8, 9, 8, 11), ("line", 16, 9, 16, 11),
    ],
    "check": [
        ("poly", [(5, 12.5), (10, 17.5), (19.5, 7)], False),
    ],
    "chevron-right": [("poly", [(9, 6), (15, 12), (9, 18)], False)],
    "arrow-right": [("line", 5, 12, 19, 12), ("poly", [(13, 6), (19, 12), (13, 18)], False)],
    "arrow-up-right": [("line", 7, 17, 17, 7), ("poly", [(9, 7), (17, 7), (17, 15)], False)],
    "user-cog": [
        ("ring", 9, 7, 4),
        ("poly", [(2, 21), (2, 19), (3.2, 16.8), (5, 15.3), (7, 15), (10, 15), (11.8, 15.6), (13, 17)], False),
        ("ring", 18, 18, 2),
        ("line", 20.9, 18, 22.2, 18), ("line", 19.45, 20.5, 20.1, 21.6), ("line", 16.55, 20.5, 15.9, 21.6),
        ("line", 15.1, 18, 13.8, 18), ("line", 16.55, 15.5, 15.9, 14.4), ("line", 19.45, 15.5, 20.1, 14.4),
    ],
    "folder-filled": [
        ("fill", [(1.8, 9.7), (1.8, 5.5), (2.8, 3.7), (4.2, 2.9), (8.2, 2.9), (10.4, 5.5),
                  (21.4, 5.5), (22.2, 6.5), (22.2, 9.7)], 0.18),
        ("fill", [(1.8, 11.1), (22.2, 11.1), (22.2, 18.5), (21.4, 19.5), (20.4, 20.3),
                  (3.6, 20.3), (2.6, 19.5), (1.8, 18.5)], 0),
    ],
}


def _draw_path(canvas, ops, s, color, offset=(0, 0)):
    """把描边路径画到 Canvas：圆头圆角、像素宽度随尺寸缩放，Retina 下按物理像素抗锯齿。"""
    width = max(1.0, _STROKE * s)
    ox, oy = offset
    for op in ops:
        kind = op[0]
        if kind == "line":
            _, x0, y0, x1, y1 = op
            canvas.create_line(x0 * s + ox, y0 * s + oy, x1 * s + ox, y1 * s + oy, fill=color, width=width,
                               capstyle="round", joinstyle="round")
        elif kind == "poly":
            _, points, closed = op
            flat = [value * s + (ox if index % 2 == 0 else oy)
                    for index, value in enumerate(value for point in points for value in point)]
            if closed:
                flat += [points[0][0] * s + ox, points[0][1] * s + oy]
            canvas.create_line(*flat, fill=color, width=width, capstyle="round", joinstyle="round")
        elif kind == "fill":
            _, points, tint = op
            flat = [value * s + (ox if index % 2 == 0 else oy)
                    for index, value in enumerate(value for point in points for value in point)]
            fill = blend_color(color, "#ffffff", tint) if tint else color
            canvas.create_polygon(*flat, fill=fill, outline=fill)
        elif kind == "ring":
            _, cx, cy, r = op
            canvas.create_oval((cx - r) * s + ox, (cy - r) * s + oy, (cx + r) * s + ox, (cy + r) * s + oy,
                               outline=color, width=width)
        elif kind == "dot":
            _, cx, cy, r = op
            canvas.create_oval((cx - r) * s + ox, (cy - r) * s + oy, (cx + r) * s + ox, (cy + r) * s + oy,
                               fill=color, outline="")
        else:
            _, cx, cy, r, a0, a1 = op
            # Tk 的弧度方向与图标坐标相反，使用原生圆弧避免短折线在小图标上出现锯齿。
            canvas.create_arc((cx - r) * s + ox, (cy - r) * s + oy, (cx + r) * s + ox, (cy + r) * s + oy,
                              start=-a0, extent=a0 - a1, outline=color, width=width, style="arc")


def _draw_cloud(canvas, s, color, direction):
    dy = -3 if direction else 0
    for cx, cy, r in ((6.3, 14.4 + dy, 4.8), (12, 9.3 + dy, 6.4), (17.7, 14.4 + dy, 4.8)):
        canvas.create_oval((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s,
                           fill=color, outline="")
    canvas.create_rectangle(6.3 * s, (14.4 + dy) * s, 17.7 * s, (19.0 + dy) * s, fill=color, outline="")
    if direction == "up":
        canvas.create_rectangle(10.8 * s, 18 * s, 13.2 * s, 21.5 * s, fill=color, outline="")
        canvas.create_polygon(12 * s, 15.5 * s, 9.3 * s, 18.5 * s, 14.7 * s, 18.5 * s, fill=color, outline="")
    elif direction == "down":
        canvas.create_rectangle(10.8 * s, 15 * s, 13.2 * s, 18.5 * s, fill=color, outline="")
        canvas.create_polygon(12 * s, 21.5 * s, 9.3 * s, 18.5 * s, 14.7 * s, 18.5 * s, fill=color, outline="")


def _gear_outline(teeth=8, outer=10.7, root=8.0):
    """生成齿轮外轮廓多边形：8 个圆角齿，中心留出内环，24×24 坐标系。"""
    points = []
    step = 360 / teeth
    for index in range(teeth):
        center = index * step
        for angle, radius in ((center - 16, root), (center - 10, outer), (center + 10, outer), (center + 16, root)):
            rad = math.radians(angle - 90)
            points.append((12 + radius * math.cos(rad), 12 + radius * math.sin(rad)))
    return points


def _paint_icon(canvas, size, kind, color, direction=None, halo=None):
    canvas.delete("all")
    if kind == "cloud":
        _draw_cloud(canvas, size / 24, color, direction)
    elif kind == "gear":
        scale = size / 24
        outline = _gear_outline()
        flat = [value * scale for point in outline for value in point]
        flat += [outline[0][0] * scale, outline[0][1] * scale]
        width = max(1.0, _STROKE * 0.95 * scale)
        canvas.create_line(*flat, fill=color, width=width, capstyle="round", joinstyle="round")
        canvas.create_oval(8.2 * scale, 8.2 * scale, 15.8 * scale, 15.8 * scale,
                           outline=color, width=width)
    elif kind == "dot":
        # 选中项目的圆点外圈带一层浅色光晕。
        scale = size / 24
        canvas.create_oval(1.5 * scale, 1.5 * scale, 22.5 * scale, 22.5 * scale,
                           fill=halo or "#ece8fb", outline="")
        canvas.create_oval(6 * scale, 6 * scale, 18 * scale, 18 * scale, fill=color, outline="")
    else:
        _draw_path(canvas, _ICONS[kind], size / 24, color)


def vector_icon(parent, size, *, background, kind, color, edge=None, direction=None, halo=None):
    """共用矢量路径，Mac 按实际显示分辨率绘制，点击与焦点继续由 Tk 处理。"""
    canvas = IconCanvas(parent, width=size, height=size, background=background,
                       highlightthickness=0, takefocus=False)
    _paint_icon(canvas, size, kind, color, direction, halo)
    return canvas


class ButtonIcon:
    """透明占位图让 ttk 正常排版「图标+文字」，再在占位处叠矢量图标，左对齐和居中都准确。"""

    def __init__(self, button, kind, *, size, color, font, bg, hover_bg,
                 gap=7, direction=None, padx=10, anchor="center", halo=None, offset_y=0):
        self.button, self.kind, self.size = button, kind, size
        self.offset_y = offset_y
        self.color, self.font, self.gap, self.direction = color, font, gap, direction
        self.bg, self.hover_bg, self.padx, self.anchor = bg, hover_bg, padx, anchor
        self.halo = halo
        self.left = padx
        # 全透明占位图只占宽度参与布局，高度不超过文字行高，避免放大图标撑高按钮。
        spacer_height = max(1, min(size, font.metrics("linespace")))
        self.spacer = tk.PhotoImage(master=button, width=size + gap, height=spacer_height)
        button.configure(image=self.spacer, compound="left")
        self.canvas = IconCanvas(button, width=size, height=size, background=bg,
                                highlightthickness=0, takefocus=False)
        self.canvas.bind("<Button-1>", lambda event: button.invoke())
        button.bind("<Configure>", lambda event: self.layout(), add="+")
        button.bind("<Enter>", lambda event: self.paint_background(True), add="+")
        button.bind("<Leave>", lambda event: self.paint_background(False), add="+")
        _paint_icon(self.canvas, size, kind, color, direction, halo)
        self.layout()

    def paint_background(self, hover):
        """图标底色跟随按钮当前状态；渐变按钮按图标所在位置取色，不留色块。"""
        color = self.hover_bg if hover else self.bg
        self.canvas.delete("background")
        if isinstance(color, tuple):
            height = max(self.size, self.button.winfo_height())
            top = (height - self.size) // 2 + self.offset_y
            for row in range(self.size):
                shade = blend_color(*color, (top + row) / (height - 1))
                self.canvas.create_rectangle(0, row, self.size, row + 1, fill=shade, outline="", tags="background")
            self.canvas.tag_lower("background")
        else:
            self.canvas.configure(background=color)

    def layout(self):
        width, height = self.button.winfo_width(), self.button.winfo_height()
        if width <= 1:
            return
        if self.anchor == "w":
            # 左对齐按钮：占位图紧贴左内边距。
            left = self.padx
        else:
            # 居中按钮：占位图和文字作为一组一起居中；ttk 在图标与文字之间固定留 4 像素。
            text_width = self.font.measure(self.button.cget("text"))
            content = width - 2 * self.padx
            left = self.padx + max(0, (content - (self.size + self.gap + text_width + 4)) // 2)
        self.left = left
        self.canvas.place(x=left, y=max(0, (height - self.size) // 2 + self.offset_y))
        self.paint_background(False)

    def set_color(self, color):
        self.color = color
        _paint_icon(self.canvas, self.size, self.kind, color, self.direction, self.halo)
        self.paint_background(False)

    def set_background(self, bg, hover_bg=None):
        """禁用或恢复按钮时同步图标底色，避免灰底上残留彩色方块。"""
        self.bg = bg
        self.hover_bg = hover_bg or bg
        self.paint_background(False)

    def set_icon(self, kind):
        self.kind = kind
        _paint_icon(self.canvas, self.size, kind, self.color, self.direction, self.halo)
        self.paint_background(False)
