"""桌面窗口启动入口；窗口实现位于 zfile_sync.ui.app。

两个原生启动器和诊断脚本都按根目录的 sync_app.py 定位程序，因此保留这个薄入口，
实际代码集中在包内，Mac 与 Windows 共用同一份源码。
"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
# 入口可能由其他工作目录或嵌入的解释器启动，先确保工程根目录在模块搜索路径中。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from zfile_sync.ui.runtime import ensure_runtime, report_startup_error

try:
    ensure_runtime()
except RuntimeError as error:
    report_startup_error(str(error))
    sys.exit(1)

try:
    from zfile_sync.ui.app import main
except ImportError as error:
    report_startup_error(f"无法加载界面运行库，请保留完整的程序文件夹（包含 vendor 目录）后重试。\n{error}")
    sys.exit(1)


if __name__ == "__main__":
    sys.exit(main())
