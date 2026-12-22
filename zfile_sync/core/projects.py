"""同步项目名的规则，供传输、设置校验和界面共用。"""

import hashlib
import re
from pathlib import Path

from zfile_sync.core.errors import SyncError


def validate_project(project):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", project):
        raise SyncError("项目名称需为 1 至 64 位字母、数字、点、下划线或短横线。")


def default_project_name(repository):
    """保留已有的同步名称，目录名含空格或中文时使用两端可复现的名称。"""
    name = Path(repository).name
    try:
        validate_project(name)
    except SyncError:
        return "project-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
    return name
