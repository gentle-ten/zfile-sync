"""后台同步进程入口：从标准输入读取任务，经标准输出逐行回传事件。"""

import json
import sys

sys.dont_write_bytecode = True

from zfile_sync.core.errors import SyncError
from zfile_sync.core.models import Connection
from zfile_sync.infra.credentials import CredentialStore
from zfile_sync.infra.git import checkout_local_branch
from zfile_sync.services.protocol import EVENT_DONE, EVENT_ERROR, EVENT_PROGRESS
from zfile_sync.services.repository import require_repository_root
from zfile_sync.services.sync_service import run_sync


def main():
    """连接参数通过管道传入；密码与令牌均只在子进程中访问本机凭据库。"""
    def emit(event, message=""):
        print(json.dumps((event, message), ensure_ascii=False), flush=True)

    try:
        payload = json.load(sys.stdin)
        connection = Connection(**payload.pop("connection"))
        if payload.get("action") == "switch":
            if payload.get("kind") != "git":
                raise SyncError("只有 Git 仓库项目可以切换分支。")
            emit(EVENT_PROGRESS, f"正在切换到分支 {payload['branch']}…")
            repository = require_repository_root(payload["repository"])
            checkout_local_branch(repository, payload["branch"])
            emit(EVENT_PROGRESS, f"已切换到分支 {payload['branch']}。")
            emit(EVENT_DONE)
            return 0
        credentials = CredentialStore()
        password, folder_password = credentials.read(connection)
        token = credentials.read_token(connection)
        run_sync(
            **payload, site=connection.site, storage=connection.storage, folder=connection.folder,
            username=connection.username, password=password, folder_password=folder_password,
            token=token, token_changed=lambda value: credentials.save_token(connection, value),
            progress=lambda message: emit(EVENT_PROGRESS, message),
        )
    except (SyncError, OSError, ValueError) as error:
        emit(EVENT_ERROR, str(error))
        return 1
    except Exception:
        emit(EVENT_ERROR, "同步遇到意外错误，请点击重试。")
        return 1
    emit(EVENT_DONE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
