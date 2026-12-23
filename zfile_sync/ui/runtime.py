"""界面运行库接入：把随程序文件夹分发的 PySide6 加入模块搜索路径。

界面运行库按平台放在 vendor/macos 与 vendor/windows，整体复制文件夹即可使用，
不依赖目标电脑预先安装 PySide6。缺失时给出可执行的提示，避免直接抛出导入栈。
"""

import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def vendor_directory():
    """按当前系统返回界面运行库目录；未支持的平台返回不存在的占位路径。"""
    name = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "")
    return PROJECT_ROOT / "vendor" / name


def ensure_runtime():
    """确保 vendor 在 sys.path 首位；重复调用不会改变顺序。"""
    directory = vendor_directory()
    if not directory.is_dir() or not (directory / "PySide6" / "__init__.py").is_file():
        raise RuntimeError(
            f"缺少界面运行库：{directory}。\n"
            "请保留完整的程序文件夹（包含 vendor 目录）后再打开。"
        )
    entry = str(directory)
    if entry in sys.path:
        sys.path.remove(entry)
    sys.path.insert(0, entry)
    return directory


def report_startup_error(message):
    """在窗口创建前提示启动错误：Windows 用系统消息框，macOS 用系统提醒，其余写标准错误。"""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "ZFile 代码同步", 0x10)
            return
        except (AttributeError, OSError):
            pass
    elif sys.platform == "darwin":
        try:
            subprocess.run(
                ["/usr/bin/osascript", "-e", "on run argv",
                 "-e", 'display alert "ZFile 代码同步无法启动" message (item 1 of argv) as critical',
                 "-e", "end run", message],
                check=False, capture_output=True,
            )
            return
        except OSError:
            pass
    print(message, file=sys.stderr)
