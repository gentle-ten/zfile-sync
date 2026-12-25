"""在 Apple 芯片 Mac 上构建可独立移动的 .app，不修改根目录开发启动器。"""

import argparse
import plistlib
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from build_macos_launcher import MINIMUM_SDK, run
from build_packages import MAC_FILES, PACKAGE_FILES, collect_files


ROOT = Path(__file__).resolve().parent
# uv 的独立版把 ssl、zlib、ctypes 等扩展编入 libpython，无需携带另一份解释器。
PYTHON = Path.home() / ".local/share/uv/python/cpython-3.12-macos-aarch64-none"
LIBRARY = "libpython3.12.dylib"
QT_MODULES = ("QtCore", "QtGui", "QtWidgets")
VENDOR_FILES = (
    "PySide6/__init__.py", "PySide6/_config.py", "PySide6/_git_pyside_version.py",
    "PySide6/PySide6_Essentials.json", "PySide6/libpyside6.abi3.6.10.dylib",
    "PySide6/Qt/plugins/platforms/libqcocoa.dylib", "PySide6/Qt/plugins/styles/libqmacstyle.dylib",
    "shiboken6/__init__.py", "shiboken6/_config.py", "shiboken6/_git_shiboken_module_version.py",
    "shiboken6/Shiboken.abi3.so", "shiboken6/libshiboken6.abi3.6.10.dylib",
    *(f"PySide6/{module}.abi3.so" for module in QT_MODULES),
)


def sign(path):
    """只签名新构建目录中的代码。修改 Mach-O 架构或动态库路径后需重新签名。"""
    run(["codesign", "--force", "--sign", "-", str(path)])
    run(["codesign", "--verify", "--strict", str(path)])


def copy_vendor(resources):
    """从项目的双架构 Qt 运行库中只取 arm64，原始 vendor 保持不变。"""
    names = list(VENDOR_FILES)
    frameworks = (*QT_MODULES, "QtDBus")
    for module in frameworks:
        version = f"PySide6/Qt/lib/{module}.framework/Versions/A"
        names.extend((f"{version}/{module}", f"{version}/Resources/Info.plist",
                      f"{version}/Resources/PrivacyInfo.xcprivacy"))
    for name in names:
        relative = Path("vendor/macos") / name
        source = ROOT / relative
        if source.is_symlink() or not source.is_file():
            raise ValueError(f"缺少 Mac 运行文件或文件为链接：{relative}")
        target = resources / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.suffix in (".py", ".json", ".plist", ".xcprivacy"):
            shutil.copyfile(source, target)
        else:
            run(["lipo", str(source), "-thin", "arm64", "-output", str(target)])
            if source.suffix in (".so", ".dylib"):
                sign(target)

    # Qt 框架需要连同 Info.plist 和资源目录一起签名，不能只签内部的 Mach-O。
    for module in frameworks:
        framework = resources / "vendor/macos/PySide6/Qt/lib" / f"{module}.framework"
        (framework / "Versions/Current").symlink_to("A")
        (framework / "Resources").symlink_to("Versions/Current/Resources")
        (framework / module).symlink_to(f"Versions/Current/{module}")
        sign(framework)


def embed_python(contents):
    """嵌入 libpython 并压缩标准库，排除构建机的 site-packages 和缓存。"""
    prefix = PYTHON.resolve()
    library = contents / "Frameworks" / LIBRARY
    library.parent.mkdir()
    shutil.copyfile(prefix / "lib" / LIBRARY, library)
    # uv 的动态库标识包含本机绝对路径，链接前改成相对应用的加载路径。
    run(["install_name_tool", "-id", f"@rpath/{LIBRARY}", str(library)])
    sign(library)
    stdlib = prefix / "lib/python3.12"
    resources = contents / "Resources"
    shutil.copyfile(stdlib / "LICENSE.txt", resources / "Python-LICENSE.txt")
    excluded = {"site-packages", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip"}
    with zipfile.ZipFile(resources / "python312.zip", "x", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(stdlib.rglob("*.py")):
            relative = path.relative_to(stdlib)
            if not excluded.intersection(relative.parts) and not path.is_symlink():
                archive.write(path, relative)

    binary = contents / "MacOS" / "ZFileGitSync"
    binary.parent.mkdir()
    run(["xcrun", "--sdk", "macosx", "clang", "-O2", "-Wall", "-Wextra", "-Werror",
         "-arch", "arm64", "-mmacosx-version-min=13.0", "-I", str(prefix / "include/python3.12"),
         str(ROOT / "mac_portable.c"), str(library), "-Wl,-rpath,@executable_path/../Frameworks",
         "-o", str(binary)])


def build_app(app):
    """从共用源码清单生成应用，签名前保留原项目的名称和图标。"""
    files = collect_files(ROOT)
    contents = app / "Contents"
    resources = contents / "Resources"
    resources.mkdir(parents=True)
    info = plistlib.loads(files[MAC_FILES[0]])
    # 独立的标识避免 Finder 将开发入口和发布版当作同一个应用。
    info["CFBundleIdentifier"] += ".portable"
    info["LSMinimumSystemVersion"] = "13.0"
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    (resources / info["CFBundleIconFile"]).write_bytes(files[MAC_FILES[2]])
    for name in ("sync_app.py", "assets/app-icon.png", *PACKAGE_FILES):
        target = resources / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files[name])
    embed_python(contents)
    copy_vendor(resources)
    sign(app)
    run(["codesign", "--verify", "--deep", "--strict", str(app)])


def main():
    """在同一文件系统内完成签名检查后再发布，不覆盖历史版本。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="新应用路径，默认在 dist 下按时间命名")
    args = parser.parse_args()
    try:
        if sys.platform != "darwin" or not (PYTHON / "lib" / LIBRARY).is_file():
            raise ValueError("请在 Apple 芯片 Mac 上用 uv python install 3.12 准备构建用 Python。")
        sdk = run(["xcrun", "--sdk", "macosx", "--show-sdk-version"])
        if int(sdk.split(".")[0]) < MINIMUM_SDK:
            raise ValueError(f"需要 macOS {MINIMUM_SDK} 或更新的 SDK。")
        output = args.output or ROOT / "dist" / f"ZFile 代码同步-macOS-arm64-{datetime.now():%Y%m%d-%H%M%S}.app"
        if output.suffix != ".app":
            raise ValueError("输出路径必须以 .app 结尾。")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".mac-build-") as temporary:
            app = Path(temporary) / output.name
            build_app(app)
            if output.exists() or output.is_symlink():
                raise ValueError(f"已存在同名应用，未覆盖：{output}")
            app.rename(output)
        print(f"只需复制这个应用到 Apple 芯片 Mac：{output}")
        return 0
    except (OSError, ValueError, RuntimeError, SyntaxError) as error:
        print(f"Mac 打包失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
