"""校验当前共用运行文件夹，保留旧开发入口名称，不再生成分系统发布副本。"""

import os
import plistlib
import struct
import sys
from pathlib import Path


# 两个平台固定共用这一份源码；检查时不读取本机配置或系统凭据。
# 根目录只保留启动入口，实现集中在 zfile_sync 包内，按层划分。
ENTRY_FILES = ("sync_app.py", "upload.py", "import.py")
PACKAGE_FILES = (
    "zfile_sync/__init__.py",
    "zfile_sync/cli.py",
    "zfile_sync/core/__init__.py",
    "zfile_sync/core/checksum.py",
    "zfile_sync/core/connections.py",
    "zfile_sync/core/constants.py",
    "zfile_sync/core/errors.py",
    "zfile_sync/core/models.py",
    "zfile_sync/core/paths.py",
    "zfile_sync/core/projects.py",
    "zfile_sync/core/settings_rules.py",
    "zfile_sync/infra/__init__.py",
    "zfile_sync/infra/credentials.py",
    "zfile_sync/infra/git.py",
    "zfile_sync/infra/zfile_client.py",
    "zfile_sync/services/__init__.py",
    "zfile_sync/services/protocol.py",
    "zfile_sync/services/repository.py",
    "zfile_sync/services/settings_store.py",
    "zfile_sync/services/sync_service.py",
    "zfile_sync/services/worker.py",
    "zfile_sync/services/worker_process.py",
    "zfile_sync/transfer/__init__.py",
    "zfile_sync/transfer/bundle.py",
    "zfile_sync/transfer/common.py",
    "zfile_sync/transfer/folder.py",
    "zfile_sync/ui/__init__.py",
    "zfile_sync/ui/app.py",
    "zfile_sync/ui/branch_menu.py",
    "zfile_sync/ui/icons.py",
    "zfile_sync/ui/native.py",
    "zfile_sync/ui/runtime.py",
    "zfile_sync/ui/settings_dialog.py",
    "zfile_sync/ui/theme.py",
    "zfile_sync/ui/widgets.py",
)
RUNTIME_FILES = ENTRY_FILES + PACKAGE_FILES
# 分层前的平铺模块不应再出现，避免同一份实现存在两处。
LEGACY_FILES = (
    "desktop_widgets.py", "desktop_sync.py", "desktop_settings.py", "desktop_worker.py",
    "bundle_git.py", "sync_bundle.py", "folder_sync.py", "zfile.py",
)
MAC_SOURCE_FILES = ("mac_launcher.c", "build_macos_launcher.py", "mac_portable.c", "pack_macos.py")
# 原生 Mach-O 魔数；启动器必须是编译出的程序，SDK 与架构由构建脚本负责。
MACHO_MAGIC = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")
APP_NAME = "ZFile 代码同步.app"
MAC_FILES = (
    f"{APP_NAME}/Contents/Info.plist",
    f"{APP_NAME}/Contents/MacOS/ZFileGitSync",
    f"{APP_NAME}/Contents/Resources/app-icon.icns",
)
ASSET_FILES = ("assets/app-icon.png", "assets/app-icon-launch.png")
# 界面运行库按平台随文件夹分发（PySide6 6.10.1 精简版），这里只检查入口与核心模块存在。
VENDOR_FILES = (
    "vendor/macos/PySide6/__init__.py",
    "vendor/macos/PySide6/QtCore.abi3.so",
    "vendor/macos/PySide6/QtGui.abi3.so",
    "vendor/macos/PySide6/QtWidgets.abi3.so",
    "vendor/macos/shiboken6/__init__.py",
    "vendor/windows/PySide6/__init__.py",
    "vendor/windows/PySide6/QtCore.pyd",
    "vendor/windows/PySide6/QtGui.pyd",
    "vendor/windows/PySide6/QtWidgets.pyd",
    "vendor/windows/shiboken6/__init__.py",
)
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
    for name in LEGACY_FILES:
        if (root / name).exists():
            raise ValueError(f"存在分层前的平铺模块，请只保留包内实现：{name}")
    package_files = {path.relative_to(root).as_posix() for path in (root / "zfile_sync").rglob("*.py")}
    if package_files != set(PACKAGE_FILES):
        missing = sorted(set(PACKAGE_FILES) - package_files)
        unlisted = sorted(package_files - set(PACKAGE_FILES))
        raise ValueError(f"包内源码与显式清单不一致：缺少 {missing}；未登记 {unlisted}")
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
    for name in VENDOR_FILES:
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"缺少界面运行库文件（请保留完整 vendor 目录）：{name}")
    resources = root / APP_NAME / "Contents/Resources"
    if (any((resources / name).exists() for name in RUNTIME_FILES)
            or (resources / "zfile_sync").exists() or (resources / "vendor").exists()):
        raise ValueError("Mac 应用内存在另一份运行源码或运行库。两个系统应共用根目录文件，请先核对文件。")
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
        print("本次只校验源码版。在 Mac 上双击「一键打包.command」可生成两个系统的独立应用。")
        return 0
    except (OSError, ValueError, SyntaxError) as error:
        print(f"运行目录校验失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
