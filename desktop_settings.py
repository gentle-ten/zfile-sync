"""保存项目设置，并用操作系统的凭据库单独保管密码。"""

import ctypes
import hashlib
import json
import os
import sys
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Optional
from urllib.parse import urlsplit

from bundle_git import SyncError
from desktop_sync import DEFAULT_FOLDER, DEFAULT_SITE, DEFAULT_STORAGE
from sync_bundle import KIND_GIT, PROJECT_KINDS, validate_project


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


def _config_path():
    if sys.platform == "darwin":
        directory = Path.home() / "Library" / "Application Support" / "Git Bundle Sync"
    elif sys.platform == "win32":
        roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        directory = roaming / "Git Bundle Sync"
    else:
        xdg = Path(os.environ.get("XDG_CONFIG_HOME", ""))
        directory = (xdg if xdg.is_absolute() else Path.home() / ".config") / "git-bundle-sync"
    return directory / "settings.json"


def _location(connection):
    """只归一化等价地址，保留存储源和目录的大小写边界。"""
    fields = ("site", "storage", "folder", "username")
    if type(connection) is not Connection or not all(
        isinstance(getattr(connection, name), str) for name in fields
    ):
        raise SyncError("ZFile 连接设置格式无效。")
    address = connection.site.strip()
    try:
        url = urlsplit(address)
        port = url.port
    except ValueError:
        raise SyncError("请输入有效的 ZFile 站点地址。") from None
    if (
        url.scheme not in ("http", "https") or not url.hostname or url.username is not None
        or "?" in address or "#" in address or "\\" in address
        or any(char.isspace() for char in url.netloc)
    ):
        raise SyncError("请输入有效的 ZFile 站点地址。")
    storage = connection.storage.strip()
    folder = connection.folder.strip()
    if not storage or not folder.startswith("/"):
        raise SyncError("请填写 ZFile 存储源和以 / 开头的目录。")
    if "//" in folder or "\\" in folder or any(part in (".", "..") for part in folder.split("/")):
        raise SyncError("ZFile 目录不能包含重复斜杠、反斜杠、. 或 .. 路径段。")
    default_port = 80 if url.scheme == "http" else 443
    site = (url.scheme, url.hostname, port if port is not None else default_port, url.path.rstrip("/"))
    return site, storage, folder.removesuffix("/") or "/"


def _validate_settings(settings):
    if type(settings) is not AppSettings or not isinstance(settings.projects, list):
        raise SyncError("项目设置格式无效。")
    default_location = _location(settings.default)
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
        location = default_location if project.connection is None else _location(project.connection)
        # 上传文件名使用项目名。同一目录兼容大小写不敏感的存储源。
        sync_key = (location, project.name.casefold())
        if sync_key in sync_keys:
            raise SyncError(f"同一个 ZFile 目录不能使用重复的同步项目名「{project.name}」。")
        sync_keys.add(sync_key)
    if not isinstance(settings.selected, str) or (
        settings.selected and settings.selected not in project_paths
    ):
        raise SyncError("当前选中的项目已不在项目列表中。")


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
        self.path = Path(path) if path is not None else _config_path()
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
            _validate_settings(settings)
        except (TypeError, ValueError, SyncError):
            raise SyncError("本机设置文件内容无效，原设置已保留。请检查设置文件后重试。") from None
        return data, settings

    def load(self):
        self._last_read, settings = self._read()
        return settings

    def save(self, settings):
        """先完整写入临时文件，再替换原文件，防止写入中断丢失设置。"""
        _validate_settings(settings)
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


def _credential_key(kind, *scope):
    # 凭据库的显示名称仅含用途和摘要，避免在条目名中暴露真实连接信息。
    data = json.dumps(scope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"{kind}/{hashlib.sha256(data).hexdigest()}"


class CredentialStore:
    def __init__(self):
        self._backend = None
        self._backend_type = {"darwin": _MacKeychain, "win32": _WindowsCredentials}.get(sys.platform)

    def _get_backend(self):
        if self._backend is None and self._backend_type is not None:
            try:
                self._backend = self._backend_type()
            except (AttributeError, OSError):
                raise SyncError("无法打开系统凭据库。请检查当前系统会话和凭据库设置。") from None
        return self._backend

    def read(self, connection):
        backend = self._get_backend()
        if backend is None:
            return "", ""
        site, storage, folder = _location(connection)
        username = connection.username.strip()
        login = backend.read(_credential_key("login", site, username)) if username else ""
        # 不同 ZFile 账号可能看到不同的存储源根目录。
        # 无账号的公开目录也可能有独立访问密码，使用空账号隔离这类凭据。
        folder_password = backend.read(_credential_key("folder", site, storage, folder, username))
        return login, folder_password

    def save(self, connection, login_password=None, folder_password=None):
        """None 表示保留原密码，空字符串表示仅删除对应连接的密码。"""
        if login_password is None and folder_password is None:
            return
        backend = self._get_backend()
        if backend is None:
            if login_password or folder_password:
                raise SyncError("当前系统无法保存密码。下次打开工具时请手动填写。")
            return
        site, storage, folder = _location(connection)
        username = connection.username.strip()
        if login_password and not username:
            raise SyncError("保存 ZFile 登录密码前，请先填写账号。")
        if login_password is not None and username:
            login_key = _credential_key("login", site, username)
            # 同一密码回填保存不影响会话；真正修改或清除密码时不能继续复用旧令牌。
            if not login_password or backend.read(login_key) != login_password:
                backend.save(_credential_key("token", site, username), "")
            backend.save(login_key, login_password)
        if folder_password is not None:
            backend.save(_credential_key("folder", site, storage, folder, username), folder_password)

    def read_token(self, connection):
        """按站点与账号读取本机会话，供不同项目及后续同步进程复用。"""
        site, _, _ = _location(connection)
        username = connection.username.strip()
        if not username:
            return ""
        backend = self._get_backend()
        return backend.read(_credential_key("token", site, username)) if backend is not None else ""

    def save_token(self, connection, token):
        """令牌仅保存至系统凭据库；空字符串用于清除已失效的会话。"""
        if not isinstance(token, str):
            raise SyncError("ZFile 登录令牌格式无效。")
        site, _, _ = _location(connection)
        username = connection.username.strip()
        if not username:
            if token:
                raise SyncError("保存 ZFile 登录状态前，请先填写账号。")
            return
        backend = self._get_backend()
        if backend is None:
            if token:
                raise SyncError("当前系统无法缓存 ZFile 登录状态。")
            return
        backend.save(_credential_key("token", site, username), token)


class _MacKeychain:
    _service = b"Git Bundle Sync"
    _not_found = -25300

    def __init__(self):
        self._security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        self._core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        pointer, count = ctypes.c_void_p, ctypes.c_uint32
        self._security.SecKeychainFindGenericPassword.argtypes = [
            pointer, count, ctypes.c_char_p, count, ctypes.c_char_p,
            ctypes.POINTER(count), ctypes.POINTER(pointer), ctypes.POINTER(pointer),
        ]
        self._security.SecKeychainAddGenericPassword.argtypes = [
            pointer, count, ctypes.c_char_p, count, ctypes.c_char_p, count, pointer, ctypes.POINTER(pointer),
        ]
        self._security.SecKeychainItemModifyAttributesAndData.argtypes = [pointer, pointer, count, pointer]
        self._security.SecKeychainItemFreeContent.argtypes = [pointer, pointer]
        self._security.SecKeychainItemDelete.argtypes = [pointer]
        self._core.CFRelease.argtypes = [pointer]
        self._core.CFRelease.restype = None

    def _search(self, key, count=None, data=None, item=None):
        return self._security.SecKeychainFindGenericPassword(
            None, len(self._service), self._service, len(key), key, count, data, item,
        )

    @staticmethod
    def _check(status):
        if status:
            raise SyncError(f"macOS 钥匙串操作失败（{status}）。请解锁钥匙串并允许访问。")

    def read(self, key):
        count, data = ctypes.c_uint32(), ctypes.c_void_p()
        status = self._search(key.encode("ascii"), ctypes.byref(count), ctypes.byref(data))
        if status == self._not_found:
            return ""
        self._check(status)
        try:
            return ctypes.string_at(data, count.value).decode("utf-8") if count.value else ""
        except UnicodeError:
            raise SyncError("macOS 钥匙串中的密码格式无效，请重新保存。") from None
        finally:
            self._security.SecKeychainItemFreeContent(None, data)

    def save(self, key, password):
        account = key.encode("ascii")
        data = password.encode("utf-8")
        item = ctypes.c_void_p()
        status = self._search(account, item=ctypes.byref(item))
        if status == self._not_found:
            if data:
                status = self._security.SecKeychainAddGenericPassword(
                    None, len(self._service), self._service, len(account), account, len(data), data, None,
                )
                self._check(status)
            return
        self._check(status)
        try:
            if data:
                status = self._security.SecKeychainItemModifyAttributesAndData(item, None, len(data), data)
            else:
                status = self._security.SecKeychainItemDelete(item)
            self._check(status)
        finally:
            # 删除的是凭据内容，返回的原生对象引用仍由调用方释放。
            self._core.CFRelease(item)


class _WinCredential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.c_void_p), ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


class _WindowsCredentials:
    _generic = 1
    _local_machine = 2
    _not_found = 1168
    _max_blob_size = 2560

    def __init__(self):
        self._api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        pointer = ctypes.POINTER(_WinCredential)
        parameters = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._api.CredReadW.argtypes = [*parameters, ctypes.POINTER(pointer)]
        self._api.CredDeleteW.argtypes = parameters
        self._api.CredWriteW.argtypes = [pointer, wintypes.DWORD]
        self._api.CredFree.argtypes = [ctypes.c_void_p]
        self._api.CredFree.restype = None

    @staticmethod
    def _error_status():
        status = ctypes.get_last_error()
        if status != _WindowsCredentials._not_found:
            raise SyncError(f"Windows 凭据管理器操作失败（{status}）。请检查当前用户会话。")

    def read(self, key):
        result = ctypes.POINTER(_WinCredential)()
        if not self._api.CredReadW("Git Bundle Sync/" + key, self._generic, 0, ctypes.byref(result)):
            self._error_status()
            return ""
        try:
            credential = result.contents
            return ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize).decode("utf-8")
        except UnicodeError:
            raise SyncError("Windows 凭据管理器中的密码格式无效，请重新保存。") from None
        finally:
            self._api.CredFree(result)

    def save(self, key, password):
        target = "Git Bundle Sync/" + key
        if not password:
            if not self._api.CredDeleteW(target, self._generic, 0):
                self._error_status()
            return
        encoded = password.encode("utf-8")
        if len(encoded) > self._max_blob_size:
            raise SyncError("凭据内容超过 Windows 凭据管理器支持的长度。")
        data = ctypes.create_string_buffer(encoded)
        credential = _WinCredential(
            Type=self._generic, TargetName=target, UserName="Git Bundle Sync",
            Persist=self._local_machine, CredentialBlobSize=len(encoded),
            CredentialBlob=ctypes.cast(data, ctypes.c_void_p),
        )
        if not self._api.CredWriteW(ctypes.byref(credential), 0):
            status = ctypes.get_last_error()
            raise SyncError(f"Windows 凭据管理器写入失败（{status}）。请检查当前用户会话。")
