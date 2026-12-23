"""命令行入口共用的参数解析、连接来源与执行流程。"""

import argparse
import os
import sys
from getpass import getpass
from http.client import HTTPException
from pathlib import Path

from zfile_sync.core.errors import SyncError
from zfile_sync.core.projects import default_project_name, validate_project
from zfile_sync.infra.git import branch_ref
from zfile_sync.infra.zfile_client import ZFile
from zfile_sync.services.repository import find_repository
from zfile_sync.transfer.bundle import transfer


def client_from_environment():
    """命令行连接来源：读取环境变量，缺少密码时只在交互终端提示输入。"""
    client = ZFile(
        os.environ.get("ZFILE_URL", ""),
        os.environ.get("ZFILE_STORAGE_KEY", ""),
        os.environ.get("ZFILE_FOLDER", ""),
        token=os.environ.get("ZFILE_TOKEN", ""),
        folder_password=os.environ.get("ZFILE_FOLDER_PASSWORD", ""),
    )
    if client.token:
        return client
    username = os.environ.get("ZFILE_USER")
    if not username:
        raise SyncError("请配置 ZFILE_USER，或在本机提供有效的 ZFILE_TOKEN。")
    password = os.environ.get("ZFILE_PASSWORD")
    if password is None:
        if not sys.stdin.isatty():
            raise SyncError("非交互运行请从本机提供 ZFILE_PASSWORD 或 ZFILE_TOKEN。")
        password = getpass("ZFile 密码：")
    client.login(username, password)
    return client


def main(action):
    parser = argparse.ArgumentParser(description="通过 ZFile 上传或导入单分支 Git bundle。")
    parser.add_argument("--branch", help="Git 分支，默认使用当前检出的分支")
    parser.add_argument("--side", choices=("mac", "windows"), default="windows" if os.name == "nt" else "mac")
    parser.add_argument("--project", default=os.environ.get("BUNDLE_SYNC_PROJECT"), help="两端一致的项目名称")
    args = parser.parse_args()
    try:
        # 显式传入工作目录，让探测、打包和导入都隔离外部 GIT_DIR 等环境变量。
        root = find_repository(Path.cwd())
        ref = branch_ref(args.branch, repository=root)
        project = args.project or default_project_name(root)
        validate_project(project)
        transfer(action, client_from_environment(), project, ref, args.side, repository=root)
        return 0
    except (SyncError, HTTPException, OSError, ValueError) as error:
        print(f"同步失败。{error}", file=sys.stderr)
        return 1
