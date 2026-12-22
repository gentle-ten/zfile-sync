"""macOS 原生窗口外观与 Core Graphics 图层绘制，只用标准库 ctypes。"""

import ctypes
import ctypes.util
import platform
import sys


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


class _NSPoint(ctypes.Structure):
    _fields_ = (("x", ctypes.c_double), ("y", ctypes.c_double))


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
