"""矢量图标与品牌标志：沿用既有路径数据，由 QPainter 按设备像素直接绘制。"""

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import QWidget


def blend_color(color, target, ratio):
    """按比例把颜色混向目标色，用于图标浅色填充和悬停变化。"""
    ratio = max(0.0, min(1.0, ratio))
    values = [
        int(color[index:index + 2], 16) * (1 - ratio) + int(target[index:index + 2], 16) * ratio
        for index in (1, 3, 5)
    ]
    return "#" + "".join(f"{round(value):02x}" for value in values)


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


def _make_pen(color, width):
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _stroke_ops(painter, ops, color, width):
    """按 24×24 坐标系绘制描边路径，调用方已缩放到目标尺寸。"""
    pen = _make_pen(color, width)
    for op in ops:
        kind = op[0]
        if kind == "line":
            _, x0, y0, x1, y1 = op
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))
        elif kind == "poly":
            _, points, closed = op
            path = QPainterPath(QPointF(*points[0]))
            for point in points[1:]:
                path.lineTo(QPointF(*point))
            if closed:
                path.closeSubpath()
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        elif kind == "fill":
            _, points, tint = op
            fill = QColor(blend_color(color, "#ffffff", tint) if tint else color)
            path = QPainterPath(QPointF(*points[0]))
            for point in points[1:]:
                path.lineTo(QPointF(*point))
            path.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawPath(path)
        elif kind == "ring":
            _, cx, cy, r = op
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), r, r)
        elif kind == "dot":
            _, cx, cy, r = op
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(cx, cy), r, r)
        else:
            _, cx, cy, r, a0, a1 = op
            # 图标角度按屏幕顺时针测量；Qt 以逆时针为正，因此取反起始角与扫过角。
            rect = QRectF(cx - r, cy - r, 2 * r, 2 * r)
            path = QPainterPath()
            path.arcMoveTo(rect, -a0)
            path.arcTo(rect, -a0, a0 - a1)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)


def _draw_cloud(painter, color, direction):
    dy = -3 if direction else 0
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    for cx, cy, r in ((6.3, 14.4 + dy, 4.8), (12, 9.3 + dy, 6.4), (17.7, 14.4 + dy, 4.8)):
        painter.drawEllipse(QPointF(cx, cy), r, r)
    painter.drawRect(QRectF(6.3, 14.4 + dy, 11.4, 4.6))
    if direction == "up":
        painter.drawRect(QRectF(10.8, 18, 2.4, 3.5))
        painter.drawPolygon([QPointF(12, 15.5), QPointF(9.3, 18.5), QPointF(14.7, 18.5)])
    elif direction == "down":
        painter.drawRect(QRectF(10.8, 15, 2.4, 3.5))
        painter.drawPolygon([QPointF(12, 21.5), QPointF(9.3, 18.5), QPointF(14.7, 18.5)])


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


def draw_icon(painter, size, kind, color, direction=None, halo=None):
    """在指定矩形内绘制图标；调用方已开启抗锯齿。"""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if kind == "circle":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(0, 0, size, size))
        painter.restore()
        return
    scale = size / 24
    painter.scale(scale, scale)
    if kind == "cloud":
        _draw_cloud(painter, color, direction)
    elif kind == "gear":
        outline = _gear_outline()
        path = QPainterPath(QPointF(*outline[0]))
        for point in outline[1:]:
            path.lineTo(QPointF(*point))
        path.closeSubpath()
        pen = _make_pen(color, max(0.9, _STROKE * 0.95))
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.drawEllipse(QPointF(12, 12), 3.8, 3.8)
    elif kind == "dot":
        # 选中项目的圆点外圈带一层浅色光晕。
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(halo or "#ece8fb"))
        painter.drawEllipse(QPointF(12, 12), 10.5, 10.5)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(12, 12), 6, 6)
    else:
        _stroke_ops(painter, _ICONS[kind], color, _STROKE)
    painter.restore()


def icon_pixmap(size, kind, color, *, direction=None, halo=None, dpr=2.0):
    """生成指定设备像素比的图标位图，保证 Retina 与系统缩放都清晰。"""
    pixels = max(1, round(size * dpr))
    pixmap = QPixmap(pixels, pixels)
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    draw_icon(painter, size, kind, color, direction, halo)
    painter.end()
    return pixmap


@lru_cache(maxsize=256)
def vector_icon(kind, size, color, *, active_color=None, disabled_color=None,
                direction=None, halo=None):
    """缓存 QIcon，按普通、悬停与禁用状态提供对应颜色。"""
    icon = QIcon()
    normal = icon_pixmap(size, kind, color, direction=direction, halo=halo)
    icon.addPixmap(normal, QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(icon_pixmap(size, kind, active_color or color, direction=direction, halo=halo),
                   QIcon.Mode.Active, QIcon.State.Off)
    icon.addPixmap(icon_pixmap(size, kind, active_color or color, direction=direction, halo=halo),
                   QIcon.Mode.Selected, QIcon.State.Off)
    icon.addPixmap(icon_pixmap(size, kind, disabled_color or color, direction=direction, halo=halo),
                   QIcon.Mode.Disabled, QIcon.State.Off)
    return icon


class IconWidget(QWidget):
    """独立显示的小图标，支持点击、焦点描边和悬停变色。"""

    clicked = Signal()

    def __init__(self, size, kind, color, *, background=None, direction=None, halo=None,
                 parent=None, hover_color=None, focusable=False, focus_color="#6556ee",
                 cursor=None):
        super().__init__(parent)
        self._size = int(round(size))
        self.setFixedSize(self._size, self._size)
        self.kind, self.color, self.background = kind, color, background
        self.direction, self.halo = direction, halo
        self.hover_color = hover_color
        self.focus_color = focus_color
        self._hovered = False
        if cursor is not None:
            self.setCursor(cursor)
        if hover_color is not None:
            self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if focusable:
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_kind(self, kind, color=None):
        self.kind = kind
        if color is not None:
            self.color = color
        self.update()

    def set_color(self, color):
        if color != self.color:
            self.color = color
            self.update()

    def set_background(self, background):
        if background != self.background:
            self.background = background
            self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self.focusPolicy() != Qt.FocusPolicy.NoFocus:
                self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if self.focusPolicy() != Qt.FocusPolicy.NoFocus and event.key() in (
            Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space,
        ):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.background:
            painter.fillRect(self.rect(), QColor(self.background))
        color = self.hover_color if self._hovered and self.hover_color else self.color
        draw_icon(painter, self._size, self.kind, color, self.direction, self.halo)
        if self.focusPolicy() != Qt.FocusPolicy.NoFocus and self.hasFocus():
            painter.setPen(QPen(QColor(self.focus_color), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(0.7, 0.7, self.width() - 1.4, self.height() - 1.4), 4, 4)
        painter.end()


class BrandLogo(QWidget):
    """品牌标志：渐变圆角底板、双向同步箭头与代码括号，全部矢量绘制。"""

    def __init__(self, size=29, *, background="#f4f1fb", start="#887afb", end="#4943bb", parent=None):
        super().__init__(parent)
        self._size = size
        self.background = background
        self.brand_colors = (start, end)
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.background:
            painter.fillRect(self.rect(), QColor(self.background))
        painter.setPen(Qt.PenStyle.NoPen)
        gradient = QLinearGradient(0, 0, self._size, self._size)
        gradient.setColorAt(0.0, QColor(self.brand_colors[0]))
        gradient.setColorAt(1.0, QColor(self.brand_colors[1]))
        painter.setBrush(gradient)
        radius = self._size * 0.24
        painter.drawRoundedRect(QRectF(0, 0, self._size, self._size), radius, radius)

        unit = self._size / 30
        painter.translate(self._size / 2, self._size / 2)
        painter.scale(unit, unit)
        painter.translate(-15, -15)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for start in (22, 202):
            rect = QRectF(5, 5, 20, 20)
            path = QPainterPath()
            path.arcMoveTo(rect, start)
            path.arcTo(rect, start, 152)
            painter.setPen(_make_pen("#ffffff", 1.7))
            painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffffff"))
        for points in ((20, 11, 25, 13, 25, 8), (5, 17, 10, 19, 5, 22)):
            painter.drawPolygon([QPointF(points[0], points[1]), QPointF(points[2], points[3]),
                                 QPointF(points[4], points[5])])
        painter.setPen(_make_pen("#dedbff", 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for points in ((13, 13, 10, 15, 13, 17), (17, 13, 20, 15, 17, 17)):
            painter.drawPolyline([QPointF(points[0], points[1]), QPointF(points[2], points[3]),
                                  QPointF(points[4], points[5])])
        painter.end()
