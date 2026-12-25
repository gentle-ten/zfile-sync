"""按需把桌面程序、Windows 界面库和官方内置 Python 打成单文件 EXE。"""

import argparse
import hashlib
import io
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from build_packages import PACKAGE_FILES, collect_files, validate_windows_launcher


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "dist" / "ZFile 代码同步-Windows-x64.exe"
CACHE = ROOT / "build" / "windows"
PYTHON_ZIP = "python-3.14.11-embed-amd64.zip"
# 仅接收 python.org 的 python-3.14.11-embed-amd64.zip，校验后才解压。
PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
# Homebrew makensis 3.13 的 arm64_tahoe 构建，只用于在 Mac 上生成 EXE。
NSIS_SHA256 = "e7c507dc02c50a630db44948fc68ff4dea7c2bae64592d96d134952c2624ddc1"

# vendor 不进 Git，按文件名取用，避免把本地缓存或临时文件装入发布包。
MSVC = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")
VENDOR = {
    "PySide6": (
        "__init__.py", "_config.py", "_git_pyside_version.py", "PySide6_Essentials.json",
        "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "pyside6.abi3.dll",
        "Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "msvcp140_1.dll", "msvcp140_2.dll",
        "plugins/platforms/qwindows.dll", "plugins/styles/qmodernwindowsstyle.dll",
        "resources/icudtl.dat", *MSVC,
    ),
    "shiboken6": (
        "__init__.py", "_config.py", "_git_shiboken_module_version.py",
        "Shiboken.pyd", "shiboken6.abi3.dll", *MSVC,
    ),
}

# 每次运行单独解包。等待窗口退出后 NSIS 才能清理临时目录，避免提前移除工作进程入口。
LAUNCHER = r'''
Unicode true
Name "ZFile 代码同步"
OutFile "portable.exe"
Icon "app.ico"
RequestExecutionLevel user
SilentInstall silent
SetCompressor /SOLID lzma
Section
    InitPluginsDir
    SetOutPath "$PLUGINSDIR\app"
    File /r "payload\*"
    ClearErrors
    ExecWait '"$OUTDIR\pythonw.exe" -B -X utf8 "$OUTDIR\sync_app.py"' $0
    IfErrors failed
    StrCmp $0 0 done
failed:
    MessageBox MB_ICONSTOP "ZFile 代码同步启动失败或意外退出。请确认使用 64 位 Windows，且临时目录允许运行程序。"
    SetErrorLevel 1
done:
    SetOutPath "$TEMP"
SectionEnd
'''


def cached_download(name, url, digest, *, headers=()):
    """只缓存校验通过的构建包，每次使用前复核，已有文件异常时保留现场。"""
    path = CACHE / name
    if path.is_symlink():
        raise ValueError(f"构建缓存不能是符号链接：{path}")
    if path.exists():
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"缓存校验失败，请检查或移走该文件后重试：{path}")
        return data
    print(f"正在下载构建包：{name}", flush=True)
    command = ["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "2", "--connect-timeout", "15",
               "--max-time", "180"]
    for header in headers:
        command.extend(["-H", header])
    data = subprocess.check_output([*command, url])
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"下载校验失败，未使用该文件：{name}")
    CACHE.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as target:
        target.write(data)
    return data


def compile_exe(directory):
    """优先使用现有 NSIS。Apple Silicon 上缺少编译器时，只在临时目录展开。"""
    compiler = shutil.which("makensis")
    env = os.environ.copy()
    if not compiler:
        if (sys.platform != "darwin" or platform.machine() != "arm64"
                or int(platform.mac_ver()[0].split(".")[0]) < 26):
            raise ValueError("请在构建机安装 NSIS 3 并将 makensis 加入 PATH。")
        # 使用 Homebrew 访问公共镜像的匿名请求头，不读取本机登录信息。
        data = cached_download(
            "makensis-3.13-arm64_tahoe.tar.gz",
            f"https://ghcr.io/v2/homebrew/core/makensis/blobs/sha256:{NSIS_SHA256}",
            NSIS_SHA256, headers=("Authorization: Bearer QQ==",),
        )
        subprocess.run(["/usr/bin/tar", "-xzf", "-"], input=data, cwd=directory, check=True)
        nsis = directory / "makensis" / "3.13"
        compiler = str(nsis / "bin" / "makensis")
        env["NSISDIR"] = str(nsis / "share" / "nsis")
    print("正在生成 Windows x64 单文件程序…", flush=True)
    subprocess.run([compiler, "-V2", "portable.nsi"], cwd=directory, env=env, check=True)


def prepare_payload(directory, python_zip):
    """解释器与项目同级，默认 ._pth 中的点号让隔离运行的 worker 也能导入 zfile_sync。"""
    files = collect_files(ROOT)
    if python_zip is None:
        data = cached_download(PYTHON_ZIP, f"https://www.python.org/ftp/python/3.14.11/{PYTHON_ZIP}", PYTHON_SHA256)
    else:
        data = python_zip.read_bytes()
        if hashlib.sha256(data).hexdigest() != PYTHON_SHA256:
            raise ValueError(f"Python 包校验失败，请使用官方 {PYTHON_ZIP}。")
    payload = directory / "payload"
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        validate_windows_launcher(archive.read("pythonw.exe"))
        archive.extractall(payload)
    for name in ("sync_app.py", "assets/app-icon.png", *PACKAGE_FILES):
        target = payload / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files[name])
    for package, names in VENDOR.items():
        for name in names:
            relative = Path("vendor/windows") / package / name
            source = ROOT / relative
            if source.is_symlink() or not source.is_file():
                raise ValueError(f"缺少 Windows 运行文件或文件为链接：{relative}")
            target = payload / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)

    # ICO 单图目录占 22 字节，宽高字段为 0 表示 256 像素。
    png = files["assets/app-icon-launch.png"]
    header = struct.pack("<HHHBBBBHHII", 0, 1, 1, 0, 0, 0, 0, 1, 32, len(png), 22)
    (directory / "app.ico").write_bytes(header + png)
    (directory / "portable.nsi").write_text(LAUNCHER, encoding="utf-8-sig")


def main():
    """在临时目录完成构建，发布时独占创建目标，保留已有发布文件。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("python_zip", nargs="?", type=Path, help="可选，指定官方 Python 包，默认自动下载并缓存")
    parser.add_argument("--output", type=Path, help="新 EXE 路径，默认在 dist 下按时间命名")
    args = parser.parse_args()
    output = args.output or OUTPUT.with_stem(f"{OUTPUT.stem}-{datetime.now():%Y%m%d-%H%M%S}")
    try:
        if output.exists() or output.is_symlink():
            raise ValueError("输出文件已存在，请用 --output 指定新文件名。")
        with tempfile.TemporaryDirectory(prefix="zfile-portable-") as temporary:
            directory = Path(temporary)
            prepare_payload(directory, args.python_zip)
            compile_exe(directory)
            result = directory / "portable.exe"
            output.parent.mkdir(parents=True, exist_ok=True)
            with result.open("rb") as source, output.open("xb") as target:
                shutil.copyfileobj(source, target)
        print(f"只需复制这个文件到 Windows x64 电脑：{output}")
        return 0
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as error:
        print(f"打包失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
