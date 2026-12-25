"""工程根目录、随文件夹分发的资源位置与本机配置路径。"""

import os
import sys
from pathlib import Path


# 本文件位于 <工程根>/zfile_sync/core/paths.py，向上两级即工程根。
# 工具文件夹可以整体移动或复制，资源与子进程启动都按实际位置重新解析。
PROJECT_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = PROJECT_ROOT / "assets"


def config_path():
    if sys.platform == "darwin":
        directory = Path.home() / "Library" / "Application Support" / "Git Bundle Sync"
    elif sys.platform == "win32":
        roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        directory = roaming / "Git Bundle Sync"
    else:
        xdg = Path(os.environ.get("XDG_CONFIG_HOME", ""))
        directory = (xdg if xdg.is_absolute() else Path.home() / ".config") / "git-bundle-sync"
    return directory / "settings.json"


def mac_credentials_dir():
    """凭据和写入中的临时文件共用私有目录，独立于程序和项目设置。"""
    return config_path().parent / "private"


def device_id_path():
    """设备标识随本机用户保留，Windows 避开可能跨电脑漫游的 APPDATA。"""
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return local / "Git Bundle Sync" / "device-id"
    return config_path().with_name("device-id")
