"""生成 Windows 单文件 EXE，首次启动解包，同一用户后续复用相同内容的运行文件。"""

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

# 命中缓存时直接跳到启动段，跳过 System 插件和整段 LZMA 数据的提取。
LAUNCHER = r'''
Unicode true
Name "ZFile 代码同步"
OutFile "portable.exe"
Icon "app.ico"
RequestExecutionLevel user
SilentInstall silent
SetCompressor /SOLID lzma
Var RuntimeRoot
Var CacheDir
Var Slot

; 只检查长度，不在每次启动时读完所有 DLL。缺失、截断或不可读都视为未命中。
!macro CheckFile name size
    FileOpen $0 "$CacheDir\${name}" r
    IfErrors invalid
    FileSeek $0 0 END $1
    FileClose $0
    IfErrors invalid
    StrCmp $1 ${size} 0 invalid
!macroend

Function CheckFiles
    ClearErrors
@CHECKS@
    Return
invalid:
    SetErrors
FunctionEnd

; 按顺序跳过中断或损坏的目录，不覆盖可能还在使用的文件。
; 找到可复用目录时清除错误，否则返回下一个空位置。
Function FindCache
    StrCpy $Slot 0
probe:
    StrCpy $CacheDir "$RuntimeRoot\@VERSION@-$Slot"
    IfFileExists "$CacheDir" 0 missing
    IfFileExists "$CacheDir\.ready" 0 next_slot
    Call CheckFiles
    IfErrors next_slot
    Return
next_slot:
    IntOp $Slot $Slot + 1
    Goto probe
missing:
    SetErrors
FunctionEnd

Section
    StrCmp "$LOCALAPPDATA" "" cache_failed
    StrCpy $RuntimeRoot "$LOCALAPPDATA\ZFileSync\Runtime"
    Call FindCache
    IfErrors 0 launch

    ; 仅首次解包需要等待。同版本并发启动时，取得锁后再次检查前一个进程的结果。
    System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\ZFileSync-@VERSION@") p .r9'
    StrCmp $9 0 cache_failed
    System::Call 'kernel32::WaitForSingleObject(p r9, i 60000) i .r8'
    ; WAIT_ABANDONED (128) 表示前一个进程意外退出，当前进程已接管互斥锁。
    StrCmp $8 0 locked
    StrCmp $8 128 locked
    System::Call 'kernel32::CloseHandle(p r9)'
    MessageBox MB_ICONSTOP "等待运行文件准备完成失败，请稍后重新打开 EXE。"
    SetErrorLevel 1
    Goto done
locked:
    Call FindCache
    IfErrors 0 unlock
    ClearErrors
    CreateDirectory "$RuntimeRoot"
    IfErrors unpack_failed
    ; 只向本进程新建的目录写文件，防止跨 Windows 会话同时覆盖同一份缓存。
    System::Call 'kernel32::CreateDirectoryW(w "$CacheDir", p 0) i .r8'
    StrCmp $8 0 unpack_failed
    SetOutPath "$CacheDir"
    IfErrors unpack_failed
    File /r "payload\*"
    IfErrors unpack_failed
    Call CheckFiles
    IfErrors unpack_failed
    ; 最后才发布完成标记。意外退出后，下一次启动会跳过未完成的目录。
    FileOpen $0 "$CacheDir\.ready" w
    IfErrors unpack_failed
    FileClose $0
unlock:
    Call ReleaseLock
launch:
    ClearErrors
    SetOutPath "$CacheDir"
    IfErrors cache_failed
    ExecWait '"$OUTDIR\pythonw.exe" -B -X utf8 "$OUTDIR\sync_app.py"' $0
    IfErrors failed
    StrCmp $0 0 done
failed:
    MessageBox MB_ICONSTOP "ZFile 代码同步启动失败或意外退出。请确认使用 64 位 Windows，且允许从以下目录运行程序：$\r$\n$CacheDir"
    SetErrorLevel 1
    Goto done
unpack_failed:
    Call ReleaseLock
cache_failed:
    MessageBox MB_ICONSTOP "无法准备运行文件。请检查本地磁盘空间和用户目录权限，稍后重新打开 EXE。"
    SetErrorLevel 1
done:
SectionEnd

; 显示错误或等待窗口退出前释放锁，不阻塞同版本的其他启动请求。
Function ReleaseLock
    System::Call 'kernel32::ReleaseMutex(p r9)'
    System::Call 'kernel32::CloseHandle(p r9)'
FunctionEnd
'''


def render_launcher(payload):
    """用有序相对路径和文件摘要标识运行内容，忽略 EXE 文件名、打包时间和构建机路径。"""
    version = hashlib.sha256()
    checks = []
    for path in sorted(payload.rglob("*")):
        if not path.is_file():
            continue
        name = path.relative_to(payload).as_posix()
        data = path.read_bytes()
        version.update(name.encode("utf-8") + b"\0" + hashlib.sha256(data).digest())
        windows_name = name.replace("/", "\\")
        checks.append(f'    !insertmacro CheckFile "{windows_name}" {len(data)}')
    return LAUNCHER.replace("@VERSION@", version.hexdigest()[:32]).replace("@CHECKS@", "\n".join(checks))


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
    (directory / "portable.nsi").write_text(render_launcher(payload), encoding="utf-8-sig")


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
