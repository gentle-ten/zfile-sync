"""登录密码、目录密码和令牌保存在 Mac 私有文件或 Windows 凭据管理器中。"""

import ctypes
import hashlib
import json
import os
import plistlib
import re
import stat
import sys
from ctypes import wintypes
from pathlib import Path
from tempfile import NamedTemporaryFile

from zfile_sync.core.connections import connection_location
from zfile_sync.core.errors import SyncError
from zfile_sync.core.paths import mac_credentials_dir


def _credential_key(kind, *scope):
    # 凭据库的显示名称仅含用途和摘要，避免在条目名中暴露真实连接信息。
    data = json.dumps(scope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"{kind}/{hashlib.sha256(data).hexdigest()}"


class CredentialStore:
    def __init__(self):
        self._backend = None
        self._backend_type = {"darwin": _MacCredentials, "win32": _WindowsCredentials}.get(sys.platform)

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
        site, storage, folder = connection_location(connection)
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
        site, storage, folder = connection_location(connection)
        username = connection.username.strip()
        if login_password and not username:
            raise SyncError("保存 ZFile 登录密码前，请先填写账号。")
        updates = {}
        if login_password is not None and username:
            login_key = _credential_key("login", site, username)
            # 同一密码回填保存不影响会话；真正修改或清除密码时不能继续复用旧令牌。
            if not login_password or backend.read(login_key) != login_password:
                updates[_credential_key("token", site, username)] = ""
            updates[login_key] = login_password
        if folder_password is not None:
            updates[_credential_key("folder", site, storage, folder, username)] = folder_password
        if updates:
            backend.save_many(updates)

    def read_token(self, connection):
        """按站点与账号读取本机会话，供不同项目及后续同步进程复用。"""
        site, _, _ = connection_location(connection)
        username = connection.username.strip()
        if not username:
            return ""
        backend = self._get_backend()
        return backend.read(_credential_key("token", site, username)) if backend is not None else ""

    def save_token(self, connection, token):
        """令牌仅保存在本机，空字符串用于清除已失效的会话。"""
        if not isinstance(token, str):
            raise SyncError("ZFile 登录令牌格式无效。")
        site, _, _ = connection_location(connection)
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
        backend.save_many({_credential_key("token", site, username): token})


class _MacCredentials:
    """只访问当前用户的本地文件。首次为空，不查询或迁移旧钥匙串。"""

    def __init__(self):
        self.path = mac_credentials_dir() / "credentials.plist"

    @staticmethod
    def _check_private(info):
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise SyncError("本机凭据权限不安全，请将凭据目录和文件限制为仅当前用户可访问。")

    def _load(self):
        try:
            directory = self.path.parent.lstat()
            if not stat.S_ISDIR(directory.st_mode) or self.path.parent.parent.is_symlink():
                raise SyncError("本机凭据目录无效，请检查配置目录是否为链接。")
            self._check_private(directory)
            # 在已打开的文件上检查权限，避免检查后又跟随被替换的链接。
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as source:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise SyncError("本机凭据文件无效，请检查文件是否为链接。")
                self._check_private(info)
                if source.read(8) != b"bplist00":
                    raise SyncError("本机凭据文件格式无效，原文件已保留。")
                source.seek(0)
                entries = plistlib.load(source, fmt=plistlib.FMT_BINARY)
        except FileNotFoundError:
            return {}
        except OSError:
            raise SyncError("无法读取本机凭据，请检查文件访问权限。") from None
        except (plistlib.InvalidFileException, ValueError, TypeError, OverflowError):
            raise SyncError("本机凭据文件损坏，原文件已保留。") from None
        if not isinstance(entries, dict) or not all(
            isinstance(key, str) and re.fullmatch(r"(login|folder|token)/[0-9a-f]{64}", key)
            and isinstance(value, str) for key, value in entries.items()
        ):
            raise SyncError("本机凭据文件格式无效，原文件已保留。")
        return entries

    def read(self, key):
        return self._load().get(key, "")

    def save_many(self, updates):
        """锁定目录后合并最新内容，避免窗口保存密码与工作进程更新令牌互相覆盖。"""
        import fcntl

        directory = self.path.parent
        temporary = None
        try:
            if directory.parent.is_symlink():
                raise SyncError("配置目录是链接，无法保存本机凭据。")
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX)
                entries = self._load()
                if all(entries.get(key, "") == value for key, value in updates.items()):
                    return
                for key, value in updates.items():
                    if value:
                        entries[key] = value
                    else:
                        entries.pop(key, None)
                # 临时文件创建时即为 0600，整批替换让密码变更与旧令牌清除同时生效。
                with NamedTemporaryFile(dir=directory, delete=False) as target:
                    temporary = Path(target.name)
                    plistlib.dump(entries, target, fmt=plistlib.FMT_BINARY)
                    target.flush()
                    os.fsync(target.fileno())
                os.replace(temporary, self.path)
                temporary = None
            finally:
                os.close(lock)
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        except OSError:
            raise SyncError("无法保存本机凭据，请检查配置目录的写入权限。") from None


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

    def save_many(self, updates):
        for key, password in updates.items():
            self.save(key, password)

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
