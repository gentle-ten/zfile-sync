"""设置对象的结构与冲突校验，规则独立于 JSON 读写与文件锁。"""

import os
from pathlib import Path

from zfile_sync.core.connections import connection_location
from zfile_sync.core.constants import PROJECT_KINDS
from zfile_sync.core.errors import SyncError
from zfile_sync.core.models import AppSettings, Project
from zfile_sync.core.projects import validate_project


def validate_settings(settings):
    if type(settings) is not AppSettings or not isinstance(settings.projects, list):
        raise SyncError("项目设置格式无效。")
    default_location = connection_location(settings.default)
    sync_keys = set()
    paths = set()
    project_paths = set()
    for project in settings.projects:
        if (
            type(project) is not Project or not isinstance(project.path, str)
            or not Path(project.path).is_absolute() or not isinstance(project.name, str)
        ):
            raise SyncError("项目需要本地文件夹的绝对路径和有效的同步名称。")
        if project.kind not in PROJECT_KINDS:
            raise SyncError("项目类型无效，请重新添加项目。")
        project_paths.add(project.path)
        normalized_path = os.path.normcase(os.path.normpath(project.path))
        if normalized_path in paths:
            raise SyncError("该本地仓库已经加入项目列表。")
        paths.add(normalized_path)

        validate_project(project.name)
        location = default_location if project.connection is None else connection_location(project.connection)
        # 上传文件名使用项目名。同一目录兼容大小写不敏感的存储源。
        sync_key = (location, project.name.casefold())
        if sync_key in sync_keys:
            raise SyncError(f"同一个 ZFile 目录不能使用重复的同步项目名「{project.name}」。")
        sync_keys.add(sync_key)
    if not isinstance(settings.selected, str) or (
        settings.selected and settings.selected not in project_paths
    ):
        raise SyncError("当前选中的项目已不在项目列表中。")
