"""ZFile 连接地址的归一化与校验，设置、凭据和同步共用同一结果。"""

from urllib.parse import urlsplit

from zfile_sync.core.errors import SyncError
from zfile_sync.core.models import Connection


def http_origin(url):
    """凭据标识和文件传输共用同一来源判断，显式默认端口与省略端口等价。"""
    default_port = 80 if url.scheme == "http" else 443
    return url.scheme, url.hostname, url.port if url.port is not None else default_port


def connection_location(connection):
    """只归一化等价地址，保留存储源和目录的大小写边界。"""
    fields = ("site", "storage", "folder", "username")
    if type(connection) is not Connection or not all(
        isinstance(getattr(connection, name), str) for name in fields
    ):
        raise SyncError("ZFile 连接设置格式无效。")
    address = connection.site.strip()
    try:
        url = urlsplit(address)
        origin = http_origin(url)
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
    site = (*origin, url.path.rstrip("/"))
    return site, storage, folder.removesuffix("/") or "/"
