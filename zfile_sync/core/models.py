"""设置文件与界面共用的数据模型。"""

from dataclasses import dataclass, field
from typing import Optional

from zfile_sync.core.constants import DEFAULT_FOLDER, DEFAULT_SITE, DEFAULT_STORAGE, KIND_GIT


@dataclass
class Connection:
    site: str = DEFAULT_SITE
    storage: str = DEFAULT_STORAGE
    folder: str = DEFAULT_FOLDER
    username: str = ""


@dataclass
class Project:
    path: str
    name: str
    # 空值表示跟随全局连接设置。
    connection: Optional[Connection] = None
    # 旧版设置没有该字段，按 Git 仓库迁移。
    kind: str = KIND_GIT


@dataclass
class AppSettings:
    default: Connection = field(default_factory=Connection)
    projects: list[Project] = field(default_factory=list)
    selected: str = ""
