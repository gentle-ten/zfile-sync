"""macOS 原生窗口外观：让内容延伸到标题栏，让交通灯浮在浅薰衣草侧栏上方。"""

import ctypes
import ctypes.util
import platform
import sys


# NSWindowStyleMaskFullSizeContentView：内容视图延伸进标题栏区域。
_FULLSIZE_CONTENT_MASK = 1 << 15
_objc_library = None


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


def adopt_fullsize_window(widget, *, hide_title=True):
    """macOS：把窗口内容视图延伸到标题栏，返回标题栏高度供侧栏顶部留白。

    其他平台或调用失败时返回 0，窗口保持标准标题栏，不影响功能。
    """
    if sys.platform != "darwin":
        return 0
    try:
        view = int(widget.winId())
        if not view:
            return 0
        native = _objc_send(view, "window")
        if not native:
            return 0
        style = _objc_send(native, "styleMask", restype=ctypes.c_ulong)
        frame = _objc_rect(native, "frame")
        layout = _objc_rect(native, "contentLayoutRect")
        offset = int(round(frame.height - layout.height)) or 28
        if style & _FULLSIZE_CONTENT_MASK:
            return offset
        _objc_send(native, "setStyleMask:", ctypes.c_ulong(style | _FULLSIZE_CONTENT_MASK),
                   argtypes=(ctypes.c_ulong,))
        _objc_send(native, "setTitlebarAppearsTransparent:", ctypes.c_bool(True),
                   argtypes=(ctypes.c_bool,))
        _objc_send(native, "setTitleVisibility:", ctypes.c_long(1 if hide_title else 0),
                   argtypes=(ctypes.c_long,))
        return offset
    except Exception:
        # 外观增强属于可选效果，任何异常都退回系统默认标题栏，不影响同步功能。
        return 0
