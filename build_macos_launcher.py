"""用当前 macOS SDK 重建原生启动器；仅在修改 mac_launcher.c 后运行。"""

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "mac_launcher.c"
BINARY = ROOT / "ZFile 代码同步.app" / "Contents" / "MacOS" / "ZFileGitSync"
ARCHITECTURES = ("arm64", "x86_64")
# 低于 macOS 26 的 SDK 不会启用 macOS 27 的新窗口外观。
MINIMUM_SDK = 26
MINIMUM_MACOS = "10.15"


def run(command):
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip())
    return result.stdout


def sdk_versions(binary):
    output = run(["xcrun", "vtool", "-show-build", str(binary)])
    versions = []
    for line in output.splitlines():
        fields = line.split()
        if fields[:1] == ["sdk"] and len(fields) > 1:
            versions.append(tuple(int(part) for part in fields[1].split(".")[:2]))
    return versions


def main():
    """编译并替换 .app 内的启动器，校验 SDK、架构和签名。"""
    if sys.platform != "darwin":
        print("只能在 macOS 上重建启动器。", file=sys.stderr)
        return 1
    try:
        sdk = run(["xcrun", "--sdk", "macosx", "--show-sdk-version"]).strip()
        if int(sdk.split(".")[0]) < MINIMUM_SDK:
            print(f"需要 macOS {MINIMUM_SDK} 或更新的 SDK，当前为 {sdk}。", file=sys.stderr)
            return 1
        temporary = BINARY.with_name("ZFileGitSync.new")
        command = [
            "xcrun", "--sdk", "macosx", "clang", "-O2", "-Wall", "-Wextra",
            f"-mmacosx-version-min={MINIMUM_MACOS}",
        ]
        for architecture in ARCHITECTURES:
            command.extend(("-arch", architecture))
        command.extend((str(SOURCE), "-o", str(temporary)))
        run(command)
        # 复制进应用包后补一次临时签名，确保 Apple 芯片可直接执行。
        run(["codesign", "--force", "--sign", "-", str(temporary)])
        versions = sdk_versions(temporary)
        if not versions or min(versions) < (MINIMUM_SDK, 0):
            raise RuntimeError("启动器没有使用 macOS 26 或更新的 SDK 链接。")
        architectures = run(["lipo", "-info", str(temporary)])
        for architecture in ARCHITECTURES:
            if architecture not in architectures:
                raise RuntimeError(f"启动器缺少 {architecture} 架构。")
        temporary.replace(BINARY)
        BINARY.chmod(0o755)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"重建 Mac 启动器失败：{error}", file=sys.stderr)
        return 1
    print(f"已重建 Mac 启动器：{BINARY}")
    print(f"SDK {sdk}，最低系统 {MINIMUM_MACOS}，架构 {' + '.join(ARCHITECTURES)}。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
