"""校验当前共用运行文件夹，保留旧开发入口名称，不再生成分系统发布副本。"""

import os
import plistlib
import struct
import sys
from pathlib import Path


# 两个平台固定共用这一份源码；检查时不读取本机配置或系统凭据。
RUNTIME_FILES = (
    "sync_app.py", "desktop_widgets.py", "desktop_sync.py", "desktop_settings.py", "desktop_worker.py",
    "bundle_git.py", "sync_bundle.py", "folder_sync.py", "zfile.py", "upload.py", "import.py",
)
MAC_SOURCE_FILES = ("mac_launcher.c", "build_macos_launcher.py")
# 原生 Mach-O 魔数；启动器必须是编译出的程序，SDK 与架构由构建脚本负责。
MACHO_MAGIC = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
APP_NAME = "ZFile 代码同步.app"
MAC_FILES = (
    f"{APP_NAME}/Contents/Info.plist",
    f"{APP_NAME}/Contents/MacOS/ZFileGitSync",
    f"{APP_NAME}/Contents/Resources/app-icon.icns",
)
ASSET_FILES = ("assets/app-icon.png", "assets/app-icon-launch.png")
WINDOWS_FILES = ("ZFile 代码同步.exe", "Start Git Sync.cmd")


def validate_windows_launcher(data):
    """确认是真正的 64 位 Windows 图形程序，避免误打包脚本或控制台入口。"""
    if len(data) < 64 or data[:2] != b"MZ":
        raise ValueError("Windows 启动器不是有效 EXE，请重新生成。")
    offset = struct.unpack_from("<I", data, 60)[0]
    if offset + 112 > len(data) or data[offset:offset + 4] != b"PE\0\0":
        raise ValueError("Windows 启动器的 PE 文件头无效。")
    machine = struct.unpack_from("<H", data, offset + 4)[0]
    optional = offset + 24
    if (machine != 0x8664 or struct.unpack_from("<H", data, optional)[0] != 0x20b
            or struct.unpack_from("<H", data, optional + 68)[0] != 2):
        raise ValueError("Windows 启动器必须是 64 位 GUI 子系统 EXE。")


def collect_files(root):
    """检查共用源码、资源和两个系统的启动入口，不生成或覆盖运行副本。"""
    names = (*RUNTIME_FILES, *MAC_SOURCE_FILES, *ASSET_FILES, *MAC_FILES, *WINDOWS_FILES,
             "docs/使用说明.md")
    files = {}
    for name in names:
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"缺少普通文件或文件为符号链接：{name}")
        files[name] = path.read_bytes()
        if name.endswith(".py"):
            compile(files[name], str(path), "exec")
    info = plistlib.loads(files[MAC_FILES[0]])
    if info.get("CFBundleExecutable") != "ZFileGitSync" or info.get("CFBundleIconFile") != "app-icon.icns":
        raise ValueError("Mac 应用入口或图标配置不一致。")
    if not files[MAC_FILES[2]].startswith(b"icns"):
        raise ValueError("Mac 应用图标格式无效。")
    validate_windows_launcher(files[WINDOWS_FILES[0]])
    resources = root / APP_NAME / "Contents/Resources"
    if any((resources / name).exists() for name in RUNTIME_FILES):
        raise ValueError("Mac 应用内存在另一份运行源码。两个系统应共用根目录源码，请先核对文件。")
    if os.name != "nt" and not (root / MAC_FILES[1]).stat().st_mode & 0o111:
        raise ValueError("Mac 启动器缺少执行权限。")
    if not files[MAC_FILES[1]].startswith(MACHO_MAGIC):
        raise ValueError("Mac 启动器必须是原生 Mach-O 程序，请运行 build_macos_launcher.py 重建。")
    command = files[WINDOWS_FILES[1]]
    if b"\r\n" not in command or b"\n" in command.replace(b"\r\n", b""):
        raise ValueError("Windows 诊断脚本应使用 CRLF 换行。")
    return files


def main():
    """仅验证当前文件夹，用户整体复制到另一台电脑后即可选择相应入口。"""
    if sys.version_info < (3, 9):
        print("运行目录校验需要 Python 3.9 或更高版本。", file=sys.stderr)
        return 1
    root = Path(__file__).resolve().parent
    try:
        collect_files(root)
        print(f"共用运行文件夹校验通过：{root}")
        print("Mac 双击 ZFile 代码同步.app；Windows 整体复制文件夹后双击 ZFile 代码同步.exe。")
        return 0
    except (OSError, ValueError, SyntaxError) as error:
        print(f"运行目录校验失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
