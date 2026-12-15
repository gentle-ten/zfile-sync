"""仅在原生启动器改动时，用 Zig 交叉编译无命令窗口的 Windows EXE。"""

import argparse
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def icon_resources(png):
    """将启动前图标的 256 像素 PNG 包装为 Windows 图标资源，不改变图像内容。"""
    if len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack_from(">II", png, 16) != (256, 256):
        raise ValueError("Windows 图标需要 256×256 的 PNG（assets/app-icon-launch.png）。")

    def resource(kind, identity, data):
        # .res 的类型与名称使用整数标识；每条记录按四字节对齐。
        header = struct.pack("<IIHHHHIHHII", len(data), 32, 0xffff, kind, 0xffff, identity,
                             0, 0x1030, 0x0409, 0, 0)
        return header + data + b"\0" * (-len(data) % 4)

    group = struct.pack("<HHHBBBBHHIH", 0, 1, 1, 0, 0, 0, 0, 1, 32, len(png), 1)
    return resource(0, 0, b"") + resource(3, 1, png) + resource(14, 1, group)


def main():
    """先在临时目录编译并检查 PE 类型，再替换项目中的生成入口。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default=shutil.which("zig"), help="Zig 编译器路径，仅重建 EXE 时需要")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    target = root / "ZFile 代码同步.exe"
    try:
        if not args.zig:
            raise ValueError("未找到 Zig。请通过 --zig 指定编译器；日常更新共用源码无需重建 EXE。")
        compiler = Path(args.zig).resolve()
        windows_headers = compiler.parent / "lib/libc/include/any-windows-any"
        if not windows_headers.is_dir():
            raise ValueError("请指定官方 Zig 完整解压目录中的编译器，当前目录缺少 Windows 头文件。")
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError("EXE 输出目标必须是项目内的普通文件。")
        with TemporaryDirectory(prefix="zfile-windows-launch-") as temporary:
            temporary = Path(temporary)
            resources = temporary / "app-icon.res"
            resources.write_bytes(icon_resources((root / "assets/app-icon-launch.png").read_bytes()))
            executable = temporary / "ZFile Git Sync.exe"
            env = os.environ.copy()
            # 编译缓存同样留在本次临时目录，避免修改系统或向用户目录安装开发工具。
            env.update(ZIG_GLOBAL_CACHE_DIR=str(temporary / "cache"), ZIG_LOCAL_CACHE_DIR=str(temporary / "local"))
            subprocess.run([
                str(compiler), "cc", "-target", "x86_64-windows-gnu", "-std=c11",
                "-Os", "-s", "-Wall", "-Wextra", "-Werror", "-Wno-unused-command-line-argument",
                "-nostdlib", "-ffreestanding", "-fno-stack-protector", "-fno-builtin",
                "-isystem", str(windows_headers),
                "-Wl,--subsystem,windows", "-Wl,--entry,launcher_entry",
                str(root / "windows_launcher.c"), str(resources), "-lkernel32", "-luser32", "-ladvapi32",
                "-o", str(executable),
            ], check=True, cwd=root, env=env)
            # 复用发布前的 PE 检查，防止把控制台 EXE 或其他系统的文件当作静默入口。
            from build_packages import validate_windows_launcher
            validate_windows_launcher(executable.read_bytes())
            os.replace(executable, target)
        print(f"已生成并校验：{target}")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Windows 启动器编译失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
