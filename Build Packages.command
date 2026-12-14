#!/bin/bash

project_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)" || exit 1
cd -- "$project_dir" || exit 1

if [[ ! -f build_packages.py ]]; then
    printf '%s\n' '未找到打包脚本，请保留完整项目文件夹。'
    exit 1
fi

# 保留旧入口名称，现仅校验共用运行目录，不再生成两份 ZIP。
bundled_python="${HOME}/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3.12"
for interpreter in "$bundled_python" python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if "$interpreter" -B -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
        "$interpreter" -B "$project_dir/build_packages.py"
        build_exit=$?
        if [[ -t 0 ]]; then
            read -r -p '检查结束，按回车关闭窗口。'
        fi
        exit "$build_exit"
    fi
done

printf '%s\n' '运行目录校验需要 Python 3.9 或更高版本。'
if [[ -t 0 ]]; then
    read -r -p '按回车关闭窗口。'
fi
exit 1
