"""把登录密码、目录密码和会话令牌交给系统凭据库保管，不写入设置文件或日志。"""

import ctypes
import hashlib
import json
import sys
from ctypes import wintypes

from zfile_sync.core.connections import connection_location
from zfile_sync.core.errors import SyncError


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
        site, _, _ = connection_location(connection)
        username = connection.username.strip()
        if not username:
            return ""
        backend = self._get_backend()
        return backend.read(_credential_key("token", site, username)) if backend is not None else ""

    def save_token(self, connection, token):
        """令牌仅保存至系统凭据库；空字符串用于清除已失效的会话。"""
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
