"""复核同步目标并分派到 Git bundle 或普通文件夹传输。"""

from http.client import HTTPException
from pathlib import Path

from zfile_sync.core.constants import DEFAULT_SIDE, KIND_FOLDER, KIND_GIT
from zfile_sync.core.errors import SyncError
from zfile_sync.core.projects import default_project_name, validate_project
from zfile_sync.infra.zfile_client import LoginRequired, ZFile
from zfile_sync.services.repository import inspect_folder, inspect_repository
from zfile_sync.transfer.bundle import receive, transfer, upload
from zfile_sync.transfer.folder import receive as receive_folder
from zfile_sync.transfer.folder import transfer as transfer_folder
from zfile_sync.transfer.folder import upload as upload_folder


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
