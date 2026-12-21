"""把桌面窗口选择的目录与连接配置传给同步流程。"""

import hashlib
import os
from http.client import HTTPException
from pathlib import Path

from bundle_git import SyncError, current_ref, run_git
from folder_sync import receive as receive_folder
from folder_sync import transfer as transfer_folder
from folder_sync import upload as upload_folder
from sync_bundle import KIND_FOLDER, KIND_GIT, receive, transfer, upload, validate_project
from zfile import LoginRequired, ZFile

DEFAULT_SITE = "http://zfile.example.com:2020"
DEFAULT_STORAGE = "yun"
DEFAULT_FOLDER = "/your-folder"
DEFAULT_SIDE = "windows" if os.name == "nt" else "mac"


def find_repository(directory):
    """允许从仓库子目录添加项目，并统一保存解析后的工作区根路径。"""
    if not Path(directory).is_dir():
        raise SyncError("请先选择一个本地文件夹。")
    result = run_git("rev-parse", "--show-toplevel", check=False, repository=directory)
    if result.returncode:
        raise SyncError("所选文件夹不在 Git 工作区内，请选择已有的项目仓库。")
    return Path(result.stdout.rstrip("\r\n")).resolve()


def inspect_folder(directory):
    """普通文件夹项目不依赖 Git，只需要一个可访问的本地目录。"""
    path = Path(directory)
    if not path.is_dir():
        raise SyncError("所选文件夹已不存在，请重新核对项目目录。")
    return path.resolve()


def inspect_repository(directory):
    """返回所选文件夹所在 Git 工作区的根路径和当前分支。"""
    repository = find_repository(directory)
    ref = current_ref(repository)
    if not ref.startswith("refs/heads/"):
        raise SyncError("当前未检出分支。请先在 Git 中切换到要同步的分支。")
    result = run_git("show-ref", "--verify", "--hash", ref, check=False, repository=repository)
    if result.returncode:
        raise SyncError("当前分支还没有提交。请先提交代码，或选择已有提交的项目。")
    return repository, ref.removeprefix("refs/heads/")


def default_project_name(repository):
    """保留已有的同步名称，目录名含空格或中文时使用两端可复现的名称。"""
    name = Path(repository).name
    try:
        validate_project(name)
    except SyncError:
        return "project-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
    return name


def _open_client(site, storage, folder, *, username, password, folder_password, token, progress, token_changed):
    """按连接设置建立 ZFile 客户端；令牌失效时由凭据层重新登录。"""
    client = ZFile(
        site.strip(), storage.strip(), folder.strip(), folder_password=folder_password, progress=progress,
        token=token if username.strip() else "",
    )
    if username.strip():
        def authenticate():
            # 先移除失效缓存，登录失败时也不让下一次任务继续读到旧令牌。
            if token_changed is not None:
                token_changed("")
            if not password:
                raise SyncError("需要重新登录，但没有已保存的登录密码。请在相应的 ZFile 连接设置中补充。")
            client.login(username.strip(), password)
            if token_changed is not None:
                token_changed(client.token)
            return client.token

        client.refresh_login = authenticate
        if client.token:
            progress("正在复用已保存的 ZFile 登录状态…")
        else:
            progress("正在验证 ZFile 账号…")
            authenticate()
    else:
        # 公共共享目录不读取或使用其他账号的登录状态。
        progress("正在连接 ZFile 共享目录…")
    return client


def run_sync(
    action, repository, *, kind=KIND_GIT, branch, site, storage, folder, username, password, project, progress,
    folder_password="", token="", token_changed=None,
):
    """复核项目后复用本机令牌；只有服务端拒绝登录状态才重新获取。

    token_changed 由工作进程写入本机凭据库，不将令牌送回窗口事件或配置文件。
    """
    ref = ""
    if kind == KIND_FOLDER:
        repository = inspect_folder(repository)
    elif kind == KIND_GIT:
        selected_root = Path(repository).resolve()
        repository, active_branch = inspect_repository(selected_root)
        if repository != selected_root:
            raise SyncError("保存的仓库位置已经变更。请重新添加正确的 Git 仓库。")
        if active_branch != branch:
            raise SyncError(f"当前分支已变为 {active_branch}。请重新选择该项目后同步。")
        ref = f"refs/heads/{active_branch}"
    else:
        raise SyncError("项目类型无效，请重新添加项目。")
    project = project.strip() or default_project_name(repository)
    validate_project(project)
    operation = {"upload": upload, "pull": receive}[action]
    try:
        client = _open_client(
            site, storage, folder, username=username, password=password, folder_password=folder_password,
            token=token, progress=progress, token_changed=token_changed,
        )
        if kind == KIND_FOLDER:
            transfer_folder(
                {"upload": upload_folder, "pull": receive_folder}[action], client, project, DEFAULT_SIDE,
                directory=repository, progress=progress,
            )
        else:
            transfer(operation, client, project, ref, DEFAULT_SIDE, repository=repository, progress=progress)
    except LoginRequired:
        # 新登录后仍被拒绝时清除缓存，结束当前操作，不重复执行整次同步。
        if username.strip() and token_changed is not None:
            token_changed("")
        raise
    except HTTPException:
        raise SyncError("ZFile 传输中断，请检查 VPN 后重试。") from None
