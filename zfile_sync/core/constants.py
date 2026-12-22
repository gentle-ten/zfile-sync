"""跨层共用的默认连接与项目类型常量。"""

import os


DEFAULT_SITE = "http://zfile.example.com:2020"
DEFAULT_STORAGE = "yun"
DEFAULT_FOLDER = "/your-folder"
DEFAULT_SIDE = "windows" if os.name == "nt" else "mac"

# 项目类型：Git 仓库只传已提交历史，普通文件夹打包现有文件。
KIND_GIT = "git"
KIND_FOLDER = "folder"
PROJECT_KINDS = (KIND_GIT, KIND_FOLDER)
