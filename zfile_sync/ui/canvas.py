"""使用原生图层或透明抗锯齿位图绘制的 Canvas。"""

import base64
import ctypes
import math
import sys
import tkinter as tk

from zfile_sync.ui.native import _NSRect, _graphics, _objc, _objc_send, _window_with_title
from zfile_sync.ui.raster import ellipse, render_png, smooth_polygon, stroke


class IconCanvas(tk.Canvas):
    """保留 Canvas 的点击与焦点，图元由原生图层或抗锯齿位图显示。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._native_layer = None
        self._paint_after = None
        self._raster_item = None
        self._raster_image = None
        self._raster_data = None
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
        if self._native_enabled:
            # 每个顶层窗口只绑定一次。旧版 Tkinter 按 ID 解绑也会移除其他 Configure 回调。
            if not hasattr(self._owner, "_native_canvases"):
                canvases = self._owner._native_canvases = set()

                def ancestor_moved(event):
                    # 滚动时移动的是祖先容器，图层要同步更新裁切范围。
                    for canvas in canvases:
                        if event.widget in canvas._ancestors:
                            canvas._queue_paint()

                self._owner.bind("<Configure>", ancestor_moved, add="+")
            self._owner._native_canvases.add(self)

    def _queue_paint(self, event=None):
        if self._paint_after is None:
            self._paint_after = self.after_idle(self._paint)

    def _create(self, item_type, args, kwargs):
        # 曲线在源图元上只保留坐标与样式，避免它的硬边从抗锯齿图层下露出。
        if item_type != "image" and "background" not in kwargs.get("tags", ()):
            kwargs["state"] = "hidden"
        item = super()._create(item_type, args, kwargs)
        self._queue_paint()
        return item

    def delete(self, *args):
        if args == ("all",):
            # 保留上一张位图直到新帧就绪，拖动滚动条或悬停时不会清空一帧。
            args = tuple(item for item in self.find_all() if item != self._raster_item)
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

    def refresh_native(self):
        """立即更新原生图层。位图与 Tk 控件一起在空闲时绘制，合并同一轮样式变化。"""
        if not self._native_enabled or not self.winfo_ismapped():
            return
        if self._paint_after is not None:
            self.after_cancel(self._paint_after)
            self._paint_after = None
        self._paint()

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
        if hasattr(self._owner, "_native_canvases"):
            self._owner._native_canvases.discard(self)

    def _set_color(self, layer, selector, color):
        """沿用 Tk 的 sRGB 颜色，避免渐变按钮中的图标出现异色背景。"""
        native = None
        if color:
            rgb = self.winfo_rgb(color)
            native = _graphics().CGColorCreateSRGB(*(value / 65535 for value in rgb), 1.0)
        _objc_send(layer, selector, native, restype=None, argtypes=(ctypes.c_void_p,))
        if native:
            _graphics().CGColorRelease(native)

    def _paint(self):
        self._paint_after = None
        if not self.winfo_ismapped():
            return
        if not self._native_enabled:
            self._paint_raster()
            return
        try:
            native = _window_with_title(self._owner.title())
            if not native:
                self._paint_raster()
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
                # 图层只叠加矢量图标，不自己铺底色：底色由 Tk 控件与所在行同一帧绘制，
                # 否则图标底色会先于行背景变化，切换项目时残留白色方块。
                self._set_color(self._native_layer, "setBackgroundColor:", "")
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
                self._paint_contents(x - left, bottom - y - height, width, height)
                if self._raster_item is not None:
                    self.itemconfigure(self._raster_item, state="hidden")
            finally:
                _objc_send(transaction, "commit", restype=None)
        except (AttributeError, OSError, tk.TclError, ValueError):
            # 原生增强失败时切换到同样有抗锯齿的透明位图。
            self._release_layer()
            self._native_enabled = False
            self._paint_raster()

    def _paint_contents(self, dx, dy, width, height):
        for item in self.find_all():
            if item == self._raster_item or "background" in self.gettags(item):
                continue
            self._paint_item(item, dx, dy, width, height)
            if self.type(item) == "image":
                self.itemconfigure(item, state="hidden")

    def _paint_raster(self):
        """把透明位图叠在 Tk 背景上，悬停和渐变底色继续由按钮负责。"""
        inset = self.winfo_pixels(self.cget("highlightthickness")) + self.winfo_pixels(self.cget("borderwidth"))
        width, height = self.winfo_width() - 2 * inset, self.winfo_height() - 2 * inset
        if min(width, height) <= 0:
            return
        ox, oy = self.canvasx(inset), self.canvasy(inset)
        shapes = []
        for item in self.find_all():
            if item == self._raster_item or "background" in self.gettags(item):
                continue
            if self.type(item) == "image":
                self.itemconfigure(item, state="normal")
            else:
                shapes.extend(self._raster_shapes(item, ox, oy))
        if not shapes:
            if self._raster_item is not None:
                self.itemconfigure(self._raster_item, state="hidden")
            return
        data = render_png(width, height, tuple(shapes))
        if data != self._raster_data:
            self._raster_image = tk.PhotoImage(master=self, data=base64.b64encode(data), format="png")
            self._raster_data = data
        if self._raster_item is None:
            self._raster_item = super()._create("image", (ox, oy),
                                                {"anchor": "nw", "image": self._raster_image})
        else:
            self.coords(self._raster_item, ox, oy)
            self.itemconfigure(self._raster_item, image=self._raster_image, state="normal")
        self.tag_raise(self._raster_item)

    def _raster_shapes(self, item, ox, oy):
        """把项目中用到的 Canvas 图元转换为填充轮廓。"""
        kind = self.type(item)
        coords = self.coords(item)
        points = [(x - ox, y - oy) for x, y in zip(coords[::2], coords[1::2])]
        if kind in ("oval", "rectangle", "arc"):
            (x0, y0), (x1, y1) = points
            if kind == "rectangle":
                points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            elif kind == "arc":
                start, extent = (float(self.itemcget(item, option)) for option in ("start", "extent"))
                points = ellipse(x0, y0, x1, y1, start, extent)
            else:
                points = ellipse(x0, y0, x1, y1)[:-1]
        elif kind == "polygon" and self.itemcget(item, "smooth") not in ("", "0", "false"):
            points = smooth_polygon(points)
        fill = self.itemcget(item, "fill")
        outline = fill if kind == "line" else self.itemcget(item, "outline")
        if fill and kind not in ("line", "arc"):
            yield tuple(points), tuple(value // 257 for value in self.winfo_rgb(fill))
        if outline:
            rgb = tuple(value // 257 for value in self.winfo_rgb(outline))
            width = float(self.itemcget(item, "width"))
            dash = tuple(map(float, self.tk.splitlist(self.itemcget(item, "dash"))))
            round_caps = kind != "line" or self.itemcget(item, "capstyle") == "round"
            for path in stroke(points, width or 1, dash, caps=round_caps, closed=kind not in ("arc", "line")):
                yield tuple(path), rgb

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

