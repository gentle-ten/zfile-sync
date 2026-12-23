"""矢量图标路径、品牌标志与按钮图标叠加，全部用路径生成，不引入图片依赖。"""

import ctypes
import math
import tkinter as tk

from zfile_sync.ui.canvas import IconCanvas
from zfile_sync.ui.graphics import _gradient_tile, blend_color
from zfile_sync.ui.native import _NSRect, _NSPoint, _graphics, _objc, _objc_send


class _BrandCanvas(IconCanvas):
    """Mac 上以原生渐变和路径绘制品牌标志，缩放时不放大位图。"""

    def __init__(self, parent, size, background, start, end):
        self.brand_colors = (start, end)
        self.brand_radius = round(size * 0.24)
        super().__init__(parent, width=size, height=size, background=background,
                         highlightthickness=0, takefocus=False)

    def _paint_item(self, item, dx, dy, width, height):
        if self.type(item) != "image":
            return super()._paint_item(item, dx, dy, width, height)
        # Tk 的位图仅用于非 Mac 回退；原生图层直接生成同样的渐变底板。
        gradient = _objc_send(_objc().objc_getClass(b"CAGradientLayer"), "layer")
        _objc_send(gradient, "setFrame:", _NSRect(dx, dy, width, height),
                   restype=None, argtypes=(_NSRect,))
        _objc_send(gradient, "setCornerRadius:", float(self.brand_radius),
                   restype=None, argtypes=(ctypes.c_double,))
        _objc_send(gradient, "setMasksToBounds:", True, restype=None, argtypes=(ctypes.c_bool,))
        _objc_send(gradient, "setStartPoint:", _NSPoint(0, 1), restype=None, argtypes=(_NSPoint,))
        _objc_send(gradient, "setEndPoint:", _NSPoint(1, 0), restype=None, argtypes=(_NSPoint,))
        graphics = _graphics()
        colors = []
        try:
            for color in self.brand_colors:
                colors.append(graphics.CGColorCreateSRGB(*(v / 65535 for v in self.winfo_rgb(color)), 1.0))
            values = (ctypes.c_void_p * len(colors))(*colors)
            array = _objc_send(_objc().objc_getClass(b"NSArray"), "arrayWithObjects:count:", values,
                               len(colors), argtypes=(ctypes.POINTER(ctypes.c_void_p), ctypes.c_ulong))
            _objc_send(gradient, "setColors:", array, restype=None, argtypes=(ctypes.c_void_p,))
        finally:
            for color in colors:
                graphics.CGColorRelease(color)
        _objc_send(self._native_layer, "addSublayer:", gradient, restype=None, argtypes=(ctypes.c_void_p,))


def brand_logo(parent, size, *, background, start="#887afb", end="#4943bb"):
    """共用图形路径，使用原生图层或抗锯齿位图绘制。"""
    canvas = _BrandCanvas(parent, size, background, start, end)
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
    return canvas


_STROKE = 2.0

# 两个操作共用一条云形轮廓。云底中央留空，避免箭头与外缘交叠。
_TRANSFER_CLOUD = [
    (6.2, 18.1), (4.4, 17.2), (3.2, 15.7), (2.8, 13.8), (3.2, 11.9),
    (4.4, 10.4), (6.1, 9.5), (6.9, 7.5), (8.4, 5.9), (10.3, 5.0),
    (12.5, 4.8), (14.6, 5.4), (16.4, 6.7), (17.6, 8.6), (18.1, 10.0),
    (19.8, 10.6), (21.0, 11.9), (21.5, 13.6), (21.3, 15.3), (20.2, 16.9), (18.6, 17.9),
]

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
        ("poly", _TRANSFER_CLOUD, False),
        ("line", 12, 12.8, 12, 21), ("poly", [(8.4, 16.4), (12, 12.8), (15.6, 16.4)], False),
    ],
    "cloud-down": [
        ("poly", _TRANSFER_CLOUD, False),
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
                 gap=7, direction=None, padx=10, anchor="center", halo=None, offset_y=0, min_text_width=0):
        self.button, self.kind, self.size = button, kind, size
        self.offset_y = offset_y
        self.min_text_width = min_text_width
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
        button.bind("<Leave>", lambda event: self.paint_background(False, force=True), add="+")
        _paint_icon(self.canvas, size, kind, color, direction, halo)
        self.layout()

    def paint_background(self, hover, *, force=False):
        """图标底色跟随按钮当前状态；渐变按钮按图标所在位置取色，不留色块。

        在行上切换选中态或刷新列表时鼠标可能仍停在按钮内，不会再收到 Enter 事件，
        因此非强制离开时以按钮实际的 active 状态为准，避免图标与行底色错开。
        """
        if not hover and not force:
            hover = self._button_active()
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

    def _button_active(self):
        try:
            return bool(self.button.instate(["active"]))
        except (AttributeError, tk.TclError):
            return False

    def layout(self):
        width, height = self.button.winfo_width(), self.button.winfo_height()
        if width <= 1:
            return
        if self.anchor == "w":
            # 左对齐按钮：占位图紧贴左内边距。
            left = self.padx
        else:
            # 居中按钮：占位图和文字作为一组一起居中；ttk 在图标与文字之间固定留 4 像素。
            # 操作按钮按两种项目中较宽的文案定位，避免切换时图标横跳。
            text_width = max(self.min_text_width, self.font.measure(self.button.cget("text")))
            content = width - 2 * self.padx
            left = self.padx + max(0, (content - (self.size + self.gap + text_width + 4)) // 2)
        self.left = left
        self.canvas.place(x=left, y=max(0, (height - self.size) // 2 + self.offset_y))
        self.paint_background(False)

    def set_color(self, color):
        if color == self.color:
            return
        self.color = color
        _paint_icon(self.canvas, self.size, self.kind, color, self.direction, self.halo)
        self.paint_background(False)
        self.canvas.refresh_native()

    def set_background(self, bg, hover_bg=None):
        """禁用或恢复按钮时同步图标底色，避免灰底上残留彩色方块；底色未变化时不重绘。"""
        hover_bg = hover_bg or bg
        if bg == self.bg and hover_bg == self.hover_bg:
            return
        self.bg = bg
        self.hover_bg = hover_bg
        self.paint_background(False)
        self.canvas.refresh_native()

    def set_icon(self, kind):
        self.kind = kind
        _paint_icon(self.canvas, self.size, kind, self.color, self.direction, self.halo)
        self.paint_background(False)
        self.canvas.refresh_native()

    def update_style(self, *, kind=None, size=None, color=None, font=None, bg=None, hover_bg=None,
                     padx=None, gap=None, anchor=None, halo=None):
        """原地更新图标样式与尺寸，供列表选中项切换，避免销毁重建整行导致闪烁。"""
        if kind is not None:
            self.kind = kind
        if size is not None:
            self.size = size
        if color is not None:
            self.color = color
        if font is not None:
            self.font = font
        if bg is not None:
            self.bg = bg
        if hover_bg is not None:
            self.hover_bg = hover_bg
        if padx is not None:
            self.padx = padx
        if gap is not None:
            self.gap = gap
        if anchor is not None:
            self.anchor = anchor
        if halo is not None:
            self.halo = halo
        spacer_width = self.size + self.gap
        spacer_height = max(1, min(self.size, self.font.metrics("linespace")))
        if (int(self.spacer.cget("width")), int(self.spacer.cget("height"))) != (spacer_width, spacer_height):
            self.spacer = tk.PhotoImage(master=self.button, width=spacer_width, height=spacer_height)
            self.button.configure(image=self.spacer)
        if int(self.canvas.cget("width")) != self.size or int(self.canvas.cget("height")) != self.size:
            self.canvas.configure(width=self.size, height=self.size)
        _paint_icon(self.canvas, self.size, self.kind, self.color, self.direction, self.halo)
        self.layout()
        # 选中态切换时立即重绘图标路径，避免图标颜色滞后于行状态。
        self.canvas.refresh_native()
