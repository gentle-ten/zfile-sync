#!/bin/bash

# Finder 启动时的工作目录不固定，始终使用此脚本旁边的源码。
cd -- "$(dirname -- "$0")" || exit 1

fail_build() {
    printf '\n%s\n' "$1" >&2
    if [[ -t 0 ]]; then
        read -r -p '按回车结束。'
    fi
    exit 1
}

# 一次双击只取一次时间，方便从历史版本中找到同一批的两个文件。
stamp="$(date +%Y%m%d-%H%M%S)" || fail_build '无法取得打包时间。'
mac_app="$PWD/dist/ZFile 代码同步-macOS-arm64-$stamp.app"
win_exe="$PWD/dist/ZFile 代码同步-Windows-x64-$stamp.exe"
for output in "$mac_app" "$win_exe"; do
    if [[ -e "$output" || -L "$output" ]]; then
        fail_build "已有同名文件，未覆盖。请稍后重试。$output"
    fi
done

printf '[1/2] 正在打包 Mac 独立应用…\n'
/usr/bin/python3 -B pack_macos.py --output "$mac_app" && [[ -x "$mac_app/Contents/MacOS/ZFileGitSync" ]] ||
    fail_build 'Mac 打包失败，未开始 Windows 打包。'

printf '\n[2/2] 正在打包 Windows 单文件版…\n'
/usr/bin/python3 -B pack_windows.py --output "$win_exe" && [[ -s "$win_exe" ]] ||
    fail_build "Windows 打包失败，已保留本次 Mac 应用。$mac_app"

printf '\n打包完成，两个版本均已保存到 dist。\n%s\n%s\n' "$mac_app" "$win_exe"
if [[ -t 1 ]]; then
    /usr/bin/open -R "$mac_app" "$win_exe" || printf '请在项目目录中手动打开 dist。\n'
fi
