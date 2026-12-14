#!/bin/bash

tool_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)" || exit 1
# 命令行备用入口；Finder 中的旧 .command 名称已改为直接打开应用的快捷方式。
exec /usr/bin/open "$tool_dir/ZFile 代码同步.app"
