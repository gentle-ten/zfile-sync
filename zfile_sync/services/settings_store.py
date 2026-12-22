"""本机设置文件的读取、JSON 解析、文件锁与原子保存。"""

import json
import os
import sys
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from zfile_sync.core.constants import KIND_GIT
from zfile_sync.core.errors import SyncError
from zfile_sync.core.models import AppSettings, Connection, Project
from zfile_sync.core.paths import config_path
from zfile_sync.core.settings_rules import validate_settings


def _json_object(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("duplicate setting")
        values[key] = value
    return values


def _connection_from_json(value):
    if not isinstance(value, dict) or set(value) != {"site", "storage", "folder", "username"}:
        raise ValueError("invalid connection")
    return Connection(**value)


@contextmanager
def _settings_lock(path):
    """锁定固定的同目录文件，替换设置时不会更换锁所对应的文件。"""
    lock_path = path.with_name(f".{path.name}.lock")
    with lock_path.open("a+b") as lock:
        try:
            if sys.platform == "win32":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SyncError("另一个窗口正在保存本机设置，请稍后重试。") from None
        try:
            yield
        finally:
            if sys.platform == "win32":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


class SettingsStore:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else config_path()
        # 记录最近读取的文件内容，避免覆盖另一个窗口已保存的设置。
        self._last_read = None

    def _read(self):
        try:
            if self.path.is_symlink():
                raise SyncError("设置文件是一个链接，原设置已保留。")
            data = self.path.read_bytes()
        except FileNotFoundError:
            return None, AppSettings()
        except OSError:
            raise SyncError("无法读取本机设置文件，原设置已保留。") from None
        try:
            raw = json.loads(data, object_pairs_hook=_json_object)
            if not isinstance(raw, dict) or set(raw) != {"version", "default", "projects", "selected"}:
                raise ValueError("unexpected settings")
            # 版本 1 的项目没有类型字段，读取时按 Git 仓库迁移；保存统一写版本 2。
            if type(raw["version"]) is not int or raw["version"] not in (1, 2) or not isinstance(
                raw["projects"], list
            ):
                raise ValueError("unsupported settings")
            expected_keys = {"path", "name", "connection"} if raw["version"] == 1 else {
                "path", "name", "connection", "kind",
            }
            projects = []
            for entry in raw["projects"]:
                if not isinstance(entry, dict) or set(entry) != expected_keys:
                    raise ValueError("invalid project entry")
                connection = None if entry["connection"] is None else _connection_from_json(entry["connection"])
                kind = KIND_GIT if raw["version"] == 1 else entry["kind"]
                projects.append(Project(entry["path"], entry["name"], connection, kind))
            settings = AppSettings(_connection_from_json(raw["default"]), projects, raw["selected"])
            validate_settings(settings)
        except (TypeError, ValueError, SyncError):
            raise SyncError("本机设置文件内容无效，原设置已保留。请检查设置文件后重试。") from None
        return data, settings

    def load(self):
        self._last_read, settings = self._read()
        return settings

    def save(self, settings):
        """先完整写入临时文件，再替换原文件，防止写入中断丢失设置。"""
        validate_settings(settings)
        data = (json.dumps({"version": 2, **asdict(settings)}, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with _settings_lock(self.path):
                current, _ = self._read()
                if current != self._last_read:
                    raise SyncError("本机设置已被其他窗口修改，请重新打开工具后保存。")
                temporary = None
                try:
                    with NamedTemporaryFile(dir=self.path.parent, prefix=".settings-", delete=False) as file:
                        temporary = Path(file.name)
                        file.write(data)
                        file.flush()
                        os.fsync(file.fileno())
                    os.replace(temporary, self.path)
                    self._last_read = data
                finally:
                    if temporary is not None:
                        temporary.unlink(missing_ok=True)
        except OSError:
            raise SyncError("无法保存本机设置。请检查配置目录的写入权限。") from None
