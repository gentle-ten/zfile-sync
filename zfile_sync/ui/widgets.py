"""Qt 界面基础控件：矢量按钮、圆角面板、输入框、开关、列表与日志视图。

外观全部由 QPainter 按设备像素绘制或由样式表定义，圆角、渐变与文字随系统缩放保持清晰。
"""

from PySide6.QtCore import (
    QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetricsF, QLinearGradient, QPainter,
    QPainterPath, QPalette, QPen, QTextBlockFormat, QTextCharFormat, QTextCursor,
    QTextOption,
)
from PySide6.QtWidgets import (
    QAbstractButton, QFrame, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
    QTextEdit, QToolTip, QVBoxLayout, QHBoxLayout, QWidget,
)

from zfile_sync.ui import theme
from zfile_sync.ui.icons import BrandLogo, IconWidget, blend_color, draw_icon
from zfile_sync.ui.theme import (
    ACCENT, ERROR, INK, MUTED, PANEL, SUCCESS, TINT,
)


def ellipsize(text, font, width):
    """按字体实际宽度截短显示文本；完整值由调用方继续保留。"""
    if not text:
        return ""
    return QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, max(1.0, float(width)))


class Fonts:
    """集中定义界面字号与字重，像素字号在两端保持同一视觉比例。"""

    def __init__(self):
        base = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
        fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)

        def make(size, bold=False, mono=False):
            face = QFont(fixed if mono else base)
            face.setPixelSize(size)
            face.setWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
            return face

        self.body_font = make(13)
        self.title_font = make(23, True)
        self.brand_font = make(15, True)
        self.brand_sub_font = make(11)
        self.section_font = make(14, True)
        self.dialog_title_font = make(15, True)
        self.log_font = make(14, True)
        self.action_font = make(14, True)
        self.status_font = make(12, True)
        self.tool_font = make(12, True)
        self.pill_font = make(12, True, True)
        self.badge_font = make(11, True)
        self.list_font = make(12, True)
        self.list_item_font = make(14)
        self.list_active_font = make(14, True)
        self.crumb_font = make(13)
        self.small_font = make(12)
        self.fine_font = make(12)
        self.label_font = make(12)
        self.field_label_font = make(13, True)
        self.url_font = make(11, mono=True)
        self.url_leaf_font = make(11, True, True)
        self.footer_font = make(13, True)
        self.menu_caption_font = make(12, True)
        self.nav_font = make(13, True)
        self.nav_active_font = make(14, True)
        self.mono_font = make(11, mono=True)


def plain_label(text, font, color, parent=None, *, wrap=False, align=None, selectable=False):
    """普通文本标签：默认背景透明，便于放在任意圆角面板中。"""
    label = QLabel(text, parent)
    label.setFont(font)
    label.setStyleSheet(f"color: {color}; background: transparent;")
    if align is not None:
        label.setAlignment(align)
    if wrap:
        label.setWordWrap(True)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class ElidedLabel(QWidget):
    """按实际可用宽度省略显示的标签，完整文本继续由调用方保存。"""

    def __init__(self, text="", font=None, color=INK, parent=None, *, min_width=0, max_width=None,
                 align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter):
        super().__init__(parent)
        self._text = text
        if font is None:
            font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
            font.setPixelSize(13)
        self._font = font
        self._color = color
        self._min_width = min_width
        self._max_width = max_width
        self._align = align
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        height = QFontMetricsF(self._font).height()
        self.setFixedHeight(int(height + 2))

    def text(self):
        return self._text

    def setText(self, text):
        text = text or ""
        if text != self._text:
            self._text = text
            self.updateGeometry()
            self.update()

    def setColor(self, color):
        if color != self._color:
            self._color = color
            self.update()

    def setFontSizeColor(self, font, color):
        self._font, self._color = font, color
        self.setFixedHeight(int(QFontMetricsF(font).height() + 2))
        self.updateGeometry()
        self.update()

    def setMaxWidth(self, width):
        if width != self._max_width:
            self._max_width = width
            self.updateGeometry()
            self.update()

    def setTextWidthLimit(self, width):
        """兼容旧调用中按可用宽度设置上限的写法。"""
        self.setMaxWidth(width)

    def sizeHint(self):
        metrics = QFontMetricsF(self._font)
        width = metrics.horizontalAdvance(self._text) + 2
        if self._max_width is not None:
            width = min(width, self._max_width)
        return QSize(int(max(self._min_width, width)), int(metrics.height() + 2))

    def minimumSizeHint(self):
        metrics = QFontMetricsF(self._font)
        return QSize(int(self._min_width), int(metrics.height() + 2))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setFont(self._font)
        painter.setPen(QColor(self._color))
        limit = self.width()
        if self._max_width is not None:
            limit = min(limit, self._max_width)
        text = QFontMetricsF(self._font).elidedText(
            self._text, Qt.TextElideMode.ElideRight, max(1.0, float(limit)),
        )
        rect = QRectF(0, 0, limit, self.height())
        painter.drawText(rect, int(self._align) | int(Qt.TextFlag.TextSingleLine), text)
        painter.end()


class HLine(QWidget):
    """1 像素分隔线。"""

    def __init__(self, color, parent=None, thickness=1):
        super().__init__(parent)
        self._color = color
        self.setFixedHeight(thickness)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._color))
        painter.end()


class VLine(QWidget):
    """竖直细线。"""

    def __init__(self, color, parent=None, width=1, height=12):
        super().__init__(parent)
        self._color = color
        self.setFixedSize(width, height)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._color))
        painter.end()


class RoundedPanel(QFrame):
    """在内容后方绘制圆角背景与描边，自身可直接承载布局。"""

    def __init__(self, parent=None, *, background="#ffffff", fill="#ffffff", border="#e6e7ee",
                 padding=16, radius=12, footer_fill=None):
        super().__init__(parent)
        self.background = background
        self.fill = fill
        self.border = border
        self.radius = radius
        self.footer_fill = footer_fill
        self._footer = None
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def attach_footer(self, footer):
        """底部条使用独立底色，由面板按圆角裁切绘制。"""
        self._footer = footer
        self.update()

    def set_colors(self, fill, border):
        if fill == self.fill and border == self.border:
            return
        self.fill, self.border = fill, border
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        if self.background:
            painter.fillRect(rect, QColor(self.background))
        radius = min(float(self.radius), rect.width() / 2, rect.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, radius - 0.5), max(0.0, radius - 0.5))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.fill))
        painter.drawPath(path)
        if self.footer_fill and self._footer is not None:
            footer_top = self._footer.geometry().top()
            painter.save()
            painter.setClipPath(path)
            painter.fillRect(QRectF(0, footer_top, rect.width(), rect.height() - footer_top),
                             QColor(self.footer_fill))
            painter.restore()
        painter.setPen(QPen(QColor(self.border), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()


def make_style(*, fill, border, text, hover, font, radius=10, height=36, padding=(20, 0),
               align="center", disabled_fill=None, disabled_border=None, disabled_text="#9a95ab",
               focus_border=ACCENT, icon=None, icon_size=14, icon_color=None, icon_hover_color=None,
               icon_disabled_color=None, icon_gap=6, min_text_width=0, pressed=None,
               hover_border=None, elide=False, max_text_width=0, icon_offset_y=0, check_color=None,
               trailing_icon=None):
    """生成按钮外观定义：颜色可以是单色或 (上, 下) 竖向渐变。"""
    if isinstance(padding, (tuple, list)):
        pad_left, pad_right = padding
    else:
        pad_left = pad_right = padding
    return {
        "fill": fill, "border": border, "text": text, "hover": hover,
        "hover_border": hover_border or border, "pressed": pressed or hover,
        "disabled_fill": disabled_fill or fill, "disabled_border": disabled_border or border,
        "disabled_text": disabled_text, "focus_border": focus_border, "radius": radius,
        "height": height, "pad_left": pad_left, "pad_right": pad_right, "align": align,
        "font": font, "icon": icon, "icon_size": icon_size,
        "icon_color": icon_color or text, "icon_hover_color": icon_hover_color or icon_color or text,
        "icon_disabled_color": icon_disabled_color or disabled_text, "icon_gap": icon_gap,
        "min_text_width": min_text_width, "elide": elide, "max_text_width": max_text_width,
        "icon_offset_y": icon_offset_y, "check_color": check_color, "trailing_icon": trailing_icon,
    }


def button_styles(fonts):
    """集中定义界面按钮的配色、圆角与尺寸，保持原有浅色工具风格。"""
    return {
        "TButton": make_style(
            fill=theme.PANEL, border=theme.BUTTON_BORDER, text=theme.TEXT, hover="#f5f6f9",
            font=fonts.tool_font, radius=9, height=36, padding=(20, 0),
            disabled_fill="#eeecf5", disabled_border="#e9e5f0", disabled_text="#a6a1b4",
        ),
        "Save": make_style(
            fill=theme.GRADIENT, border="#5747de", text="#ffffff", hover=theme.GRADIENT_HOVER,
            font=fonts.tool_font, radius=9, height=36, padding=(22, 0),
            disabled_fill="#dcd9ea", disabled_border="#dcd9ea", disabled_text="#9a95ab",
            focus_border="#302581",
        ),
        "Ghost": make_style(
            fill=theme.PANEL, border=theme.BUTTON_BORDER, text=theme.TEXT, hover="#f5f6f9",
            font=fonts.tool_font, radius=8, height=32, padding=(10, 10),
            disabled_fill="#f1f2f6", disabled_border="#e4e5ec", disabled_text="#a6a1b4",
        ),
        "Tool": make_style(
            fill=theme.PANEL, border=theme.BUTTON_BORDER, text=theme.TEXT, hover="#f5f6f9",
            font=fonts.tool_font, radius=8, height=32, padding=(10, 10),
            disabled_fill="#f1f2f6", disabled_border="#e4e5ec", disabled_text="#a6a1b4",
        ),
        "Primary": make_style(
            fill=theme.GRADIENT, border="#4938cb", text="#ffffff", hover=theme.GRADIENT_HOVER,
            font=fonts.action_font, radius=10, height=46, padding=(14, 0),
            disabled_fill="#dcd9ea", disabled_border="#dcd9ea", disabled_text="#9a95ab",
        ),
        "Pull": make_style(
            fill=theme.PANEL, border="#bfc1d0", text=theme.INK, hover="#f5f6f9",
            font=fonts.action_font, radius=10, height=46, padding=(14, 0),
            disabled_fill="#f1f2f6", disabled_border="#e4e5ec", disabled_text="#9a95ab",
        ),
        "Quiet": make_style(
            fill="#fafafc", border="#ececf2", text=theme.MUTED, hover="#f2f2f7",
            font=fonts.fine_font, radius=7, height=28, padding=(8, 8),
            disabled_fill="#fafafc", disabled_border="#ececf2", disabled_text="#a4a7b5",
        ),
        "Link": make_style(
            fill=theme.PANEL_FOOTER, border=theme.PANEL_FOOTER, text=theme.ACCENT_ACTIVE, hover=theme.TINT,
            font=fonts.tool_font, radius=6, height=26, padding=(4, 4), align="left",
        ),
        "NameAction": make_style(
            fill=theme.PANEL_FOOTER, border=theme.PANEL_FOOTER, text=theme.ACCENT_ACTIVE, hover=theme.TINT,
            font=fonts.tool_font, radius=6, height=26, padding=(6, 6),
        ),
        "Side": make_style(
            fill=theme.SIDEBAR, border=theme.SIDEBAR, text=theme.TEXT, hover=theme.SIDEBAR,
            font=fonts.footer_font, radius=8, height=26, padding=(0, 0), align="left",
            disabled_fill=theme.SIDEBAR, disabled_border=theme.SIDEBAR, disabled_text=theme.SIDEBAR_MUTED,
        ),
        "Nav": make_style(
            fill=theme.NAV_ACTIVE, border="#dad2f4", text="#5646db", hover="#dfd7f5",
            font=fonts.nav_active_font, radius=9, height=38, padding=(1, 0), align="left",
            disabled_fill=theme.NAV_ACTIVE, disabled_border=theme.NAV_ACTIVE, disabled_text=theme.SIDEBAR_MUTED,
        ),
        "Add": make_style(
            fill=theme.PANEL, border="#ddd9ea", text="#4f4a62", hover="#f6f5fa",
            font=fonts.body_font, radius=7, height=26, padding=(6, 6),
            disabled_fill=theme.PANEL, disabled_border="#ddd9ea", disabled_text=theme.SIDEBAR_MUTED,
        ),
        "Project": make_style(
            fill=theme.SIDEBAR, border=theme.SIDEBAR, text="#4a485a", hover=theme.SIDEBAR_HOVER,
            font=fonts.list_item_font, radius=10, height=40, padding=(11, 8), align="left",
            disabled_fill=theme.SIDEBAR, disabled_border=theme.SIDEBAR, disabled_text=theme.SIDEBAR_MUTED,
            elide=True,
        ),
        "SelectedProject": make_style(
            fill=theme.PANEL, border="#e1dcf0", text=theme.INK, hover=theme.PANEL,
            font=fonts.list_active_font, radius=10, height=40, padding=(11, 8), align="left",
            disabled_fill=theme.PANEL, disabled_border="#e1dcf0", disabled_text=theme.SIDEBAR_MUTED,
            focus_border="#d4cde8", elide=True,
        ),
        "Branch": make_style(
            fill=theme.PANEL, border=theme.BUTTON_BORDER, text="#2b2938", hover="#f5f6f9",
            font=fonts.nav_font, radius=8, height=32, padding=(10, 28), align="left",
            disabled_fill="#f1f2f6", disabled_border="#e4e5ec", disabled_text="#a6a1b4",
        ),
        "Field": make_style(
            fill="#f4f2fa", border="#eae6f4", text="#5a517e", hover="#ebe7f6",
            font=fonts.label_font, radius=8, height=26, padding=(10, 10),
            disabled_fill="#f4f2fa", disabled_border="#eae6f4", disabled_text="#b3aec2",
        ),
        "FieldLink": make_style(
            fill=theme.FIELD_FILL, border=theme.FIELD_FILL, text=theme.MUTED, hover=theme.TINT,
            font=fonts.body_font, radius=8, height=28, padding=(4, 4),
            disabled_fill=theme.FIELD_FILL, disabled_border=theme.FIELD_FILL, disabled_text="#c4bfd0",
        ),
        "Stop": make_style(
            fill="#fdecec", border="#f0c6c6", text=theme.ERROR, hover="#f9dcdc",
            font=fonts.tool_font, radius=9, height=34, padding=(12, 12),
            disabled_fill="#fdecec", disabled_border="#f0c6c6", disabled_text="#c9a2a2",
            focus_border="#e08e8e",
        ),
        "BranchRow": make_style(
            fill=theme.PANEL, border=theme.PANEL, text=theme.INK, hover=theme.TINT, pressed=theme.TINT,
            font=fonts.body_font, radius=8, height=34, padding=(10, 32), align="left",
        ),
    }


def style_with(style, **changes):
    """在基础样式上覆盖少量属性，生成特定按钮使用的副本。"""
    merged = dict(style)
    merged.update(changes)
    return merged


class AppButton(QPushButton):
    """自绘圆角按钮：渐变、悬停、焦点、禁用态与矢量图标都随设备像素清晰绘制。"""

    def __init__(self, text, style, parent=None):
        super().__init__(text, parent)
        self.style = dict(style)
        self._hover = False
        self._keep_enabled_look = False
        self._dot_color = None
        self.setFlat(True)
        # 自绘按钮不参与对话框的默认回车触发，避免输入框中按回车误触取消或移除。
        self.setAutoDefault(False)
        self.setDefault(False)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFont(self.style["font"])
        self.setFixedHeight(self.style["height"])
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("background: transparent; border: none;")

    def set_style(self, style, text=None):
        self.style = dict(style)
        if text is not None:
            self.setText(text)
        self.setFont(self.style["font"])
        self.setFixedHeight(self.style["height"])
        self.updateGeometry()
        self.update()

    def set_keep_enabled_look(self, keep):
        """检查项目期间保留正常配色但仍不可点击，避免按钮瞬间闪灰。"""
        if keep != self._keep_enabled_look:
            self._keep_enabled_look = keep
            self.update()

    def set_dot_color(self, color):
        self._dot_color = color
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def sizeHint(self):
        metrics = QFontMetricsF(self.style["font"])
        text_width = metrics.horizontalAdvance(self.text())
        if self.style.get("max_text_width"):
            text_width = min(text_width, self.style["max_text_width"])
        text_width = max(text_width, self.style["min_text_width"])
        icon_width = self.style["icon_size"] + self.style["icon_gap"] if self.style["icon"] else 0
        width = self.style["pad_left"] + self.style["pad_right"] + icon_width + text_width + 4
        return QSize(int(width + 0.999), self.style["height"])

    def minimumSizeHint(self):
        if self.style.get("elide"):
            return QSize(self.style["pad_left"] + self.style["pad_right"] + 24, self.style["height"])
        return self.sizeHint()

    def _paint_fill(self, painter, rect, color):
        if isinstance(color, (tuple, list)):
            gradient = QLinearGradient(0, rect.top(), 0, rect.bottom())
            gradient.setColorAt(0.0, QColor(color[0]))
            gradient.setColorAt(1.0, QColor(color[1]))
            painter.setBrush(gradient)
        else:
            painter.setBrush(QColor(color))

    def paintEvent(self, event):
        style = self.style
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        enabled = self.isEnabled()
        visually_disabled = not enabled and not self._keep_enabled_look
        active_hover = enabled and (self._hover or self.underMouse())
        if visually_disabled:
            fill, border, text_color = style["disabled_fill"], style["disabled_border"], style["disabled_text"]
            icon_color = style["icon_disabled_color"]
        elif self.isDown():
            fill, border, text_color = style["pressed"], style["hover_border"], style["text"]
            icon_color = style["icon_hover_color"]
        elif active_hover:
            fill, border, text_color = style["hover"], style["hover_border"], style["text"]
            icon_color = style["icon_hover_color"]
        else:
            fill, border, text_color = style["fill"], style["border"], style["text"]
            icon_color = style["icon_color"]
        rect = QRectF(self.rect())
        radius = min(float(style["radius"]), rect.width() / 2, rect.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, radius - 0.5), max(0.0, radius - 0.5))
        painter.setPen(Qt.PenStyle.NoPen)
        self._paint_fill(painter, rect, fill)
        painter.drawPath(path)
        border_color = style["focus_border"] if self.hasFocus() and enabled else border
        painter.setPen(QPen(QColor(border_color), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        font = style["font"]
        metrics = QFontMetricsF(font)
        text = self.text()
        icon_width = style["icon_size"] + style["icon_gap"] if style["icon"] else 0
        if style["align"] == "left":
            available = rect.width() - style["pad_left"] - style["pad_right"] - icon_width
            if style["max_text_width"]:
                available = min(available, style["max_text_width"])
            if style["elide"]:
                text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(1.0, available))
            visible_width = metrics.horizontalAdvance(text)
            start_x = style["pad_left"]
        else:
            text_width = max(metrics.horizontalAdvance(text), style["min_text_width"])
            group = icon_width + text_width
            start_x = max(style["pad_left"], (rect.width() - group) / 2)
            visible_width = text_width
        if style["icon"]:
            icon_y = (rect.height() - style["icon_size"]) / 2 + style["icon_offset_y"]
            painter.save()
            painter.translate(start_x, icon_y)
            draw_icon(painter, style["icon_size"], style["icon"], icon_color)
            painter.restore()
        painter.setFont(font)
        painter.setPen(QColor(text_color))
        baseline = (rect.height() - (metrics.ascent() + metrics.descent())) / 2 + metrics.ascent()
        # 文本占位与最大宽度保持一致，避免切换长短文案时图标左右跳动。
        painter.drawText(QPointF(start_x + icon_width, baseline), text)
        if self._dot_color:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self._dot_color))
            dot = 7.0
            painter.drawEllipse(QPointF(rect.width() - 14, rect.height() / 2), dot / 2, dot / 2)
        if style.get("check_color"):
            painter.save()
            painter.translate(rect.width() - 12 - 14, (rect.height() - 14) / 2)
            draw_icon(painter, 14, "check", style["check_color"])
            painter.restore()
        trailing = style.get("trailing_icon")
        if trailing:
            kind, size, color = trailing
            painter.save()
            painter.translate(rect.width() - 10 - size, (rect.height() - size) / 2)
            draw_icon(painter, size, kind, color)
            painter.restore()
        painter.end()


def edit_style(*, fill="#ffffff", border="#d9dae3", focus_border=ACCENT, radius=9,
               pad_left=10, pad_right=10, height=38, foreground=INK, mono=False, transparent=False):
    """生成 QLineEdit 样式表，保留系统输入、光标与选中文本行为。"""
    background = "transparent" if transparent else fill
    frame = "border: none;" if transparent else (
        f"border: 1px solid {border}; border-radius: {radius}px;"
    )
    focus = "" if transparent else f"QLineEdit:focus {{ border: 1px solid {focus_border}; }}"
    disabled_fill = "transparent" if transparent else "#f4f3f8"
    return (
        "QLineEdit {"
        f" background-color: {background}; {frame}"
        f" padding: 0px {pad_right}px 0px {pad_left}px; color: {foreground};"
        " selection-background-color: #dcd5fb; selection-color: #1d1b29;"
        "}"
        f"{focus}"
        "QLineEdit:disabled {"
        f" background-color: {disabled_fill}; color: #9a95ab;"
        + ("" if transparent else " border: 1px solid #e3e0ed;")
        + "}"
    )


def configure_edit(edit, *, font, height=38, **kwargs):
    edit.setFont(font)
    edit.setFixedHeight(height)
    edit.setStyleSheet(edit_style(height=height, **kwargs))
    palette = edit.palette()
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#77718a"))
    edit.setPalette(palette)
    return edit


def scrollbar_style(thumb="#cbc7d4", active="#a9a4b6", width=8):
    radius = max(2, width // 2)
    return (
        "QScrollBar:vertical { background: transparent; width: %dpx; margin: 0px; }"
        "QScrollBar::handle:vertical { background: %s; border-radius: %dpx; min-height: 28px; }"
        "QScrollBar::handle:vertical:hover, QScrollBar::handle:vertical:pressed { background: %s; }"
        "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; width: 0px; }"
        "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
    ) % (width, thumb, radius, active)


class ScrollArea(QScrollArea):
    """透明圆角滚动容器：仅内容溢出时显示细滑块。"""

    def __init__(self, parent=None, *, thumb="#cbc7d4", active="#a9a4b6", width=8):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setStyleSheet("QScrollArea { background: transparent; border: none; }" + scrollbar_style(thumb, active, width))
        self.viewport().setStyleSheet("background: transparent;")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.verticalScrollBar().setFocusPolicy(Qt.FocusPolicy.NoFocus)


class BrandTile(QWidget):
    """圆角底板内嵌矢量图标，作为侧栏与路径卡片的小图标容器。"""

    def __init__(self, size, kind, icon_size, *, fill, icon_color, radius=9, parent=None):
        super().__init__(parent)
        self._size = size
        self.kind, self.icon_size = kind, icon_size
        self.fill, self.icon_color, self.radius = fill, icon_color, radius
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.fill))
        radius = min(float(self.radius), self._size / 2)
        painter.drawRoundedRect(QRectF(0, 0, self._size, self._size), radius, radius)
        offset = (self._size - self.icon_size) / 2
        painter.translate(offset, offset)
        draw_icon(painter, self.icon_size, self.kind, self.icon_color)
        painter.end()


class LinkBadge(QWidget):
    """配置卡中间的连接示意：虚线、圆形徽章与双向箭头。"""

    def __init__(self, parent=None, *, background=PANEL):
        super().__init__(parent)
        self.background = background
        self.setFixedWidth(72)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width, height = self.width(), self.height()
        center_x, center_y = width / 2, height / 2
        radius = 16.0
        pen = QPen(QColor("#d7d1eb"), 1.4, Qt.PenStyle.DashLine)
        pen.setDashPattern([3.0 / 1.4, 4.0 / 1.4])
        painter.setPen(pen)
        painter.drawLine(QPointF(0, center_y), QPointF(width, center_y))
        for step, color in enumerate(("#f5f3fc", "#eeebf9")):
            grow = 2 - step
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(center_x, center_y + 1), radius + grow, radius + grow)
        painter.setPen(QPen(QColor("#ded8f2"), 1.2))
        painter.setBrush(QColor(PANEL))
        painter.drawEllipse(QPointF(center_x, center_y), radius, radius)
        painter.save()
        painter.translate(center_x - 7, center_y - 7)
        draw_icon(painter, 14, "swap", ACCENT)
        painter.restore()
        painter.end()


class SearchEdit(QWidget):
    """带前置搜索图标的圆角输入框；占位提示不写入输入文本。"""

    def __init__(self, parent=None, *, placeholder, fill=PANEL, border="#e0dceb", radius=9,
                 height=34, font=None, hint_color="#77718a", pad_left=9):
        super().__init__(parent)
        self.setFixedHeight(height)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.icon = IconWidget(14, "search", hint_color, parent=self)
        self.icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.edit = QLineEdit(self)
        self.edit.setFont(font)
        self.edit.setPlaceholderText(placeholder)
        self.edit.setStyleSheet(
            "QLineEdit { background: transparent; border: none; color: #1d1b29;"
            " selection-background-color: #dcd5fb; selection-color: #1d1b29; }"
            "QLineEdit:disabled { color: #9a95ab; }"
        )
        palette = self.edit.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(hint_color))
        self.edit.setPalette(palette)
        layout.addSpacing(pad_left)
        layout.addWidget(self.icon)
        layout.addSpacing(6)
        layout.addWidget(self.edit, 1)
        layout.addSpacing(8)
        self._fill, self._border, self._focus, self._radius = fill, border, ACCENT, radius
        self.setFocusProxy(self.edit)
        self.edit.installEventFilter(self)
        self._apply_style()

    def eventFilter(self, watched, event):
        if watched is self.edit and event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self._apply_style()
        return super().eventFilter(watched, event)

    def _apply_style(self):
        focused = self.edit.hasFocus() and self.edit.isEnabled()
        border = self._focus if focused else self._border
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        disabled = not self.edit.isEnabled()
        fill = "#f4f3f8" if disabled else "#ffffff"
        focused = self.edit.hasFocus() and not disabled
        border = self._focus if focused else ("#e3e0ed" if disabled else self._border)
        rect = QRectF(self.rect())
        radius = min(float(self._radius), rect.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, radius - 0.5), max(0.0, radius - 0.5))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(fill))
        painter.drawPath(path)
        painter.setPen(QPen(QColor(border), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()

    def text(self):
        return self.edit.text()

    def clear(self):
        self.edit.clear()

    def focus(self):
        self.edit.setFocus()


class PasswordEntry(QWidget):
    """一体化密码输入框：右侧小眼睛只切换显示遮挡，禁用时恢复遮挡。"""

    def __init__(self, parent=None, *, font, height=40, fill="#ffffff", border="#d9dae3",
                 focus_border=ACCENT, foreground=INK, disabled_fill="#f4f3f8",
                 disabled_border="#e3e0ed", disabled_fg="#9a95ab", pill_fill="#f4f2fa",
                 pill_border="#eae6f4", pill_hover="#ebe7f6", icon_color="#5a517e"):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.palette_colors = {
            "fill": fill, "border": border, "focus_border": focus_border,
            "disabled_fill": disabled_fill, "disabled_border": disabled_border,
        }
        self.visible = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 6, 4)
        layout.setSpacing(6)
        self.line_edit = QLineEdit(self)
        self.line_edit.setFont(font)
        self.line_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.line_edit.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; padding: 0px; color: {foreground};"
            " selection-background-color: #dcd5fb; selection-color: #1d1b29; }"
            "QLineEdit:disabled { background: transparent; color: #9a95ab; }"
        )
        self.line_edit.installEventFilter(self)
        layout.addWidget(self.line_edit, 1)
        toggle_font = QFont(font)
        toggle_font.setPixelSize(12)
        self.toggle_button = AppButton("显示", make_style(
            fill=pill_fill, border=pill_border, text=icon_color, hover=pill_hover,
            font=toggle_font, radius=6, height=26, padding=(8, 0),
            disabled_fill="#eeecf5", disabled_border="#e2deee", disabled_text=disabled_fg,
            focus_border=focus_border, icon="eye", icon_size=14, icon_color=icon_color,
            icon_hover_color=icon_color, icon_disabled_color=disabled_fg, icon_gap=4,
        ), self)
        self.toggle_button.setFixedHeight(26)
        self.toggle_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.toggle_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_button.clicked.connect(self.toggle_password)
        self.toggle_button.installEventFilter(self)
        layout.addWidget(self.toggle_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setFocusProxy(self.line_edit)
        self.textChanged = self.line_edit.textChanged

    def eventFilter(self, watched, event):
        if watched in (self.line_edit, self.toggle_button) and event.type() in (
            QEvent.Type.FocusIn, QEvent.Type.FocusOut,
        ):
            self.update()
            if watched is self.toggle_button:
                style = dict(self.toggle_button.style)
                focused = self.toggle_button.hasFocus() and self.toggle_button.isEnabled()
                style["border"] = style["focus_border"] if focused else "#eae6f4"
                self.toggle_button.style = style
                self.toggle_button.update()
        return super().eventFilter(watched, event)

    def text(self):
        return self.line_edit.text()

    def setText(self, text):
        self.line_edit.setText(text)

    def clear(self):
        self.line_edit.clear()

    def focus(self):
        self.line_edit.setFocus()

    def toggle_password(self):
        """每个密码框独立切换，重新打开设置时默认恢复遮挡。"""
        if not self.isEnabled():
            return
        self.visible = not self.visible
        self.line_edit.setEchoMode(QLineEdit.EchoMode.Normal if self.visible else QLineEdit.EchoMode.Password)
        self._sync_toggle()

    def _sync_toggle(self):
        style = dict(self.toggle_button.style)
        style["icon"] = "eye-off" if self.visible else "eye"
        style["text"] = "隐藏" if self.visible else "显示"
        self.toggle_button.set_style(style, style["text"])
        desired = QSize(self.toggle_button.sizeHint().width(), 26)
        if self.toggle_button.size() != desired:
            self.toggle_button.setFixedSize(desired)
            self.updateGeometry()

    def setEnabled(self, enabled):
        super().setEnabled(enabled)
        if not enabled and self.visible:
            self.visible = False
            self.line_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._sync_toggle()
        self.toggle_button.setCursor(
            Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor
        )
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        disabled = not self.isEnabled()
        focused = self.line_edit.hasFocus() and not disabled
        colors = self.palette_colors
        fill = colors["disabled_fill"] if disabled else colors["fill"]
        border = colors["disabled_border"] if disabled else (
            colors["focus_border"] if focused else colors["border"]
        )
        rect = QRectF(self.rect())
        radius = min(9.0, rect.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, radius - 0.5), max(0.0, radius - 0.5))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(fill))
        painter.drawPath(path)
        painter.setPen(QPen(QColor(border), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()


class ToggleSwitch(QAbstractButton):
    """圆角开关：轨道与白色滑块随状态、悬停与禁用切换焦点描边。"""

    def __init__(self, parent=None, *, checked=False, on_color="#6a5cf5", off_color="#ded9ea",
                 knob_color="#ffffff", width=40, height=22):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(width, height)
        self.on_color, self.off_color, self.knob_color = on_color, off_color, knob_color
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._hover = False
        self.toggled.connect(lambda *_: self.update())

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width, height = self.width(), self.height()
        on = self.isChecked()
        if self.isEnabled():
            active = blend_color(self.on_color, "#000000", 0.08) if self._hover else self.on_color
            track, knob = (active, self.knob_color) if on else (self.off_color, self.knob_color)
        else:
            track, knob = ("#c9c3e8" if on else "#ebe8f2"), "#f7f6fb"
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(track))
        painter.drawRoundedRect(QRectF(0, 0, width, height), height / 2, height / 2)
        size = height - 6
        x = width - 3 - size if on else 3
        painter.setBrush(QColor(knob))
        painter.drawEllipse(QRectF(x, 3, size, size))
        if self.hasFocus():
            painter.setPen(QPen(QColor("#8b7ff7"), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(0.7, 0.7, width - 1.4, height - 1.4), (height - 1.4) / 2, (height - 1.4) / 2)
        painter.end()


class CheckItem(QAbstractButton):
    """方形勾选：方块与文字都可点击，空格或回车切换，用于破坏性选项。"""

    def __init__(self, text, *, checked=False, font, background=PANEL, accent="#6a5cf5",
                 foreground="#505364", parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setCheckable(True)
        self.setChecked(checked)
        self._font, self.background, self.accent, self.foreground = font, background, accent, foreground
        self.setFont(font)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(22)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.toggled.connect(lambda *_: self.update())

    def sizeHint(self):
        metrics = QFontMetricsF(self._font)
        return QSize(int(18 + 8 + metrics.horizontalAdvance(self.text()) + 4), 22)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        checked = self.isChecked()
        enabled = self.isEnabled()
        if not enabled:
            fill, outline, mark = ("#e9e6f1", "#dcd7e8", "#b6b1c4") if checked else ("#f4f2f9", "#ddd9e8", "")
        elif checked:
            fill, outline, mark = self.accent, self.accent, "#ffffff"
        else:
            fill, outline, mark = "#fbfafe", "#c9c5d8", ""
        rect = QRectF(0, 2, 18, 18)
        painter.setPen(QPen(QColor(outline), 1.4))
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(rect.adjusted(0.7, 0.7, -0.7, -0.7), 4.2, 4.2)
        if mark:
            pen = QPen(QColor(mark), 2.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            path = QPainterPath(QPointF(5, 11.4))
            path.lineTo(8, 14.4)
            path.lineTo(13.5, 7.6)
            painter.drawPath(path)
        if self.hasFocus():
            painter.setPen(QPen(QColor("#5949e5"), 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect, 4.8, 4.8)
        painter.setFont(self._font)
        painter.setPen(QColor(self.foreground if enabled else "#9a95ab"))
        metrics = QFontMetricsF(self._font)
        baseline = (self.height() - (metrics.ascent() + metrics.descent())) / 2 + metrics.ascent()
        painter.drawText(QPointF(26, baseline), self.text())
        painter.end()


def bind_tooltip(widget, getter):
    """悬停时动态取得完整说明；控件文本被截短时仍可查看完整值。"""

    class _TooltipFilter(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.ToolTip:
                if watched.isEnabled():
                    text = getter()
                    if text:
                        QToolTip.showText(event.globalPos(), text, watched)
                        return True
                QToolTip.hideText()
                return True
            return False

    helper = _TooltipFilter(widget)
    widget.installEventFilter(helper)
    widget._tooltip_helper = helper
    return helper


class RichLogView(QTextEdit):
    """只读日志视图：按角色着色、分支名高亮，并保持贴底跟随。"""

    def __init__(self, parent=None, *, body_font, mono_font):
        super().__init__(parent)
        self.body_font, self.mono_font = body_font, mono_font
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFont(body_font)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setTabChangesFocus(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet(
            "QTextEdit { background: #ffffff; color: #1d1b29; border: 1px solid transparent;"
            " border-radius: 6px; padding: 2px 3px; selection-background-color: #dcd5fb;"
            " selection-color: #1d1b29; }"
            "QTextEdit:focus { border: 1px solid #6556ee; }"
            + scrollbar_style()
        )
        self._follow = True
        self.verticalScrollBar().setSingleStep(24)
        self.verticalScrollBar().sliderPressed.connect(self._pause_follow)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self._time_format = self._make_time_format()
        self._body_format = self._make_body_format()

    def _make_time_format(self):
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(MUTED))
        fmt.setFont(self.mono_font)
        return fmt

    def _make_body_format(self):
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(INK))
        fmt.setFont(self.body_font)
        return fmt

    def set_entries(self, entries):
        """重写全部日志；写入新记录后恢复跟随底部。"""
        self._follow = True
        self.clear()
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        error_format = QTextCharFormat(self._body_format)
        error_format.setForeground(QColor(ERROR))
        chip_format = QTextCharFormat(self._body_format)
        chip_format.setForeground(QColor(ACCENT))
        chip_format.setBackground(QColor(TINT))
        for index, (timestamp, message, is_error, branch) in enumerate(entries):
            if index:
                cursor.insertBlock()
            block_format = QTextBlockFormat()
            block_format.setTopMargin(2)
            block_format.setBottomMargin(6)
            cursor.setBlockFormat(block_format)
            cursor.insertText(f"{timestamp}   ", self._time_format)
            body_format = error_format if is_error else self._body_format
            if branch and branch in message:
                before, _, after = message.partition(branch)
                if before:
                    cursor.insertText(before, body_format)
                cursor.insertText(branch, chip_format)
                if after:
                    cursor.insertText(after, body_format)
            else:
                cursor.insertText(message, body_format)
        cursor.endEditBlock()
        self.verticalScrollBar().setValue(0)
        QTimer.singleShot(0, self.follow_end)

    def _pause_follow(self, *args):
        self._follow = False

    def _on_scroll(self, value):
        if value < self.verticalScrollBar().maximum():
            self._follow = False

    def follow_end(self):
        """布局稳定后贴底，确保最后一条记录完整可见。"""
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.ensureCursorVisible()

    def wheelEvent(self, event):
        self._pause_follow()
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        self._pause_follow()
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._follow:
            QTimer.singleShot(0, self.follow_end)


class PopupPanel(QWidget):
    """透明圆角浮层窗口，用于分支下拉列表；系统合成下边缘保持清晰。"""

    def __init__(self, parent=None, *, fill=PANEL, border="#e4ddf2", padding=12, radius=12):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.fill, self.border, self.radius = fill, border, radius
        self._closed_callback = None
        self._suppress_closed = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(padding, padding, padding, padding)
        layout.setSpacing(0)

    def set_closed_callback(self, callback):
        self._closed_callback = callback

    def close_silently(self):
        self._suppress_closed = True
        self.close()

    def hideEvent(self, event):
        super().hideEvent(event)
        if not self._suppress_closed and self._closed_callback is not None:
            self._closed_callback()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        radius = min(float(self.radius), rect.width() / 2, rect.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, radius - 0.5), max(0.0, radius - 0.5))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.fill))
        painter.drawPath(path)
        painter.setPen(QPen(QColor(self.border), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()


class EmptyState(QWidget):
    """空日志插画与说明：小窗口中自动收起插画和辅助说明。"""

    def __init__(self, parent=None, *, fonts, message, sub_message):
        super().__init__(parent)
        self._height = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge = BrandTile(44, "sync", 20, fill="#f4f2fa", icon_color="#8e83bd", radius=12, parent=self)
        layout.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(12)
        self.title = plain_label(message, fonts.tool_font, "#4f5263", self,
                                 align=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.title, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(4)
        self.sub = plain_label(sub_message, fonts.small_font, MUTED, self,
                               align=Qt.AlignmentFlag.AlignHCenter)
        self.sub.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.sub, 0, Qt.AlignmentFlag.AlignHCenter)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        height = event.size().height()
        if height != self._height:
            self._height = height
            self.badge.setVisible(height >= 104)
            self.sub.setVisible(height >= 48)
            layout = self.layout()
            if layout is not None:
                layout.activate()

    def set_sub_text(self, text):
        self.sub.setText(text)

    def set_sub(self, text):
        if self.sub.text() != text:
            self.sub.setText(text)
            layout = self.layout()
            if layout is not None:
                layout.activate()


class ProjectList(QWidget):
    """侧栏项目列表：单选行、悬停提示、键盘切换与右键移除。"""

    def __init__(self, parent=None, *, fonts, styles, on_select, on_remove=None):
        super().__init__(parent)
        self.fonts, self.styles = fonts, styles
        self.on_select = on_select
        self.on_remove = on_remove
        self.enabled = True
        self.rows = []
        self.buttons = []
        self.selected = ""
        self._structure = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.scroll = ScrollArea(self, thumb="#d8d2ea", active="#bdb3dd", width=8)
        self.content = QWidget()
        self.rows_layout = QVBoxLayout(self.content)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(4)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.content)
        layout.addWidget(self.scroll)
        self.empty_label = plain_label("", fonts.small_font, theme.SIDEBAR_MUTED, self, wrap=True)
        self.empty_label.setVisible(False)
        self.normal_style = style_with(
            styles["Project"], icon="folder", icon_size=15, icon_color="#8f8aa2",
            icon_hover_color="#8f8aa2", icon_disabled_color="#b4b0c0", icon_gap=7,
            pad_left=11, pad_right=8, elide=True,
        )
        self.selected_style = style_with(
            styles["SelectedProject"], icon="folder", icon_size=15, icon_color=theme.ACCENT,
            icon_hover_color=theme.ACCENT, icon_disabled_color="#b4b0c0", icon_gap=7,
            pad_left=11, pad_right=8, elide=True,
        )

    def set_rows(self, rows, selected, statuses=None):
        """rows 支持 (名称, 路径) 或 (名称, 路径, 图标类型)，完整值保留用于操作和提示。"""
        normalized = [
            (item[0], item[1], item[2] if len(item) > 2 else "folder")
            for item in rows
        ]
        if normalized:
            self.set_empty("")
        structure = [(name, path, icon) for name, path, icon in normalized]
        if self._structure == structure:
            previous = self.selected
            self.selected = selected
            for index, (name, path, icon) in enumerate(normalized):
                if (path == selected) != (path == previous):
                    self._apply_row_style(index)
            self._update_dots(statuses)
            self.fit_names()
            QTimer.singleShot(0, self.ensure_selected_visible)
            return
        self._clear_rows()
        self.selected = selected
        self._structure = structure
        self.rows = [(name, path) for name, path, _ in normalized]
        for index, (name, path, icon) in enumerate(normalized):
            style = dict(self.selected_style if path == selected else self.normal_style)
            style["icon"] = icon
            button = AppButton(name, style, self.content)
            button.setToolTip(f"{name}\n{path}")
            button.setEnabled(self.enabled)
            button.clicked.connect(lambda _checked=False, value=path: self.on_select(value))
            button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            button.customContextMenuRequested.connect(lambda pos, value=path: self.request_remove(value))
            button.installEventFilter(self)
            self.rows_layout.insertWidget(index, button)
            self.buttons.append(button)
        self._update_dots(statuses)
        self.fit_names()
        QTimer.singleShot(0, self.fit_names)
        QTimer.singleShot(0, self.ensure_selected_visible)

    def _clear_rows(self):
        for button in self.buttons:
            button.setParent(None)
            button.deleteLater()
        self.buttons = []
        self.rows = []
        self._structure = None

    def _update_dots(self, statuses):
        for (_, path), button in zip(self.rows, self.buttons):
            button.set_dot_color("#1fa04c" if statuses and statuses.get(path) else None)

    def _apply_row_style(self, index):
        name, path = self.rows[index]
        _, _, icon = self._structure[index]
        selected = path == self.selected
        style = dict(self.selected_style if selected else self.normal_style)
        style["icon"] = icon
        self.buttons[index].set_style(style)
        self.fit_names()

    def fit_names(self):
        width = max(20, self.scroll.viewport().width() - 48)
        for index, (name, _) in enumerate(self.rows):
            if index >= len(self.buttons):
                break
            button = self.buttons[index]
            font = button.style["font"]
            label = ellipsize(name, font, width)
            if button.text() != label:
                button.setText(label)

    def set_enabled(self, enabled):
        if enabled == self.enabled:
            return
        self.enabled = enabled
        for button in self.buttons:
            button.setEnabled(enabled)

    def focus_selected(self):
        index = next((i for i, (_, path) in enumerate(self.rows) if path == self.selected), None)
        if index is None:
            index = 0 if self.buttons else None
        if index is not None:
            self.buttons[index].setFocus(Qt.FocusReason.TabFocusReason)
            self.ensure_selected_visible()

    def focus_row(self, path=None):
        target = path or self.selected
        for button, (_, row_path) in zip(self.buttons, self.rows):
            if row_path == target:
                button.setFocus(Qt.FocusReason.TabFocusReason)
                return

    def ensure_selected_visible(self, path=None):
        target = path or self.selected
        for button, (_, row_path) in zip(self.buttons, self.rows):
            if row_path == target:
                self.scroll.ensureWidgetVisible(button, 0, 8)
                return

    def request_remove(self, path):
        if self.enabled and any(row_path == path for _, row_path in self.rows):
            self.on_remove(path)
        return True

    def set_empty(self, message):
        if not message:
            self.empty_label.setVisible(False)
            return
        self.empty_label.setText(message)
        self.empty_label.setVisible(True)
        self.empty_label.setFixedWidth(max(100, self.width() - 16))
        self.empty_label.adjustSize()
        self.empty_label.move(8, 10)
        self.empty_label.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_names()
        if self.empty_label.isVisible():
            self.empty_label.setFixedWidth(max(100, self.width() - 16))
            self.empty_label.adjustSize()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and watched in self.buttons:
            if not self.enabled:
                return False
            index = self.buttons.index(watched)
            key = event.key()
            target = {
                Qt.Key.Key_Up: max(0, index - 1),
                Qt.Key.Key_Down: min(len(self.rows) - 1, index + 1),
                Qt.Key.Key_Home: 0,
                Qt.Key.Key_End: len(self.rows) - 1,
            }.get(key)
            if target is not None:
                path = self.rows[target][1]
                self.on_select(path)
                self.focus_row(path)
                return True
            if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                return self.request_remove(self.rows[index][1])
        elif event.type() == QEvent.Type.FocusIn and watched in self.buttons:
            index = self.buttons.index(watched)
            self.scroll.ensureWidgetVisible(watched, 0, 8)
        return super().eventFilter(watched, event)
