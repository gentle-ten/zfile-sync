"""通过 ZFile 用户接口传输同步包和校验说明。"""

import json
import shutil
from http.client import HTTPException, IncompleteRead
from itertools import chain
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from zfile_sync.core.connections import connection_location, http_origin
from zfile_sync.core.errors import SyncError
from zfile_sync.core.models import Connection


CONNECTION_TIMEOUT = 10
MAX_ATTEMPTS = 5
# 首个连接失败立即再试，连续快速失败才逐步增加间隔，最多三秒。
MAX_RETRY_INTERVAL = 3
# 兼容旧版及新版 ZFile 明确的未登录业务码；权限不足和目录密码错误不在此列。
LOGIN_REQUIRED_CODES = {"401", "42000"}


class LoginRequired(SyncError):
    """只标记服务端明确拒绝登录状态，供请求层有界地重新认证。"""

    def __init__(self):
        super().__init__("ZFile 登录状态无效，请在连接设置中核对账号和密码。")


class NoRedirect(HTTPRedirectHandler):
    """保护登录凭据和会话令牌，拒绝自动重发到重定向地址。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ZFile:
    def __init__(self, site, storage, folder, *, token="", folder_password="", progress=print,
                 refresh_login=None):
        location, storage, _ = connection_location(Connection(site, storage, folder))
        self.base = site.strip().rstrip("/")
        self.origin = location[:3]
        self.directory = {"storageKey": storage, "path": folder.strip()}
        if folder_password:
            self.directory["password"] = folder_password
        self.opener = build_opener(NoRedirect())
        self.token = token
        self.progress = progress
        # 桌面层负责读取本机密码及保存新令牌；网络层不接触系统凭据库。
        self.refresh_login = refresh_login

    @property
    def token(self):
        return self._token

    @token.setter
    def token(self, value):
        # 在写入凭据库或交给 HTTP 库前拦截异常值，避免请求头错误把令牌原文带入日志。
        if not isinstance(value, str) or not value.isascii() or not value.isprintable() or value.isspace():
            raise SyncError("ZFile 登录令牌格式无效，请核对账号和登录设置。")
        self._token = value

    def login(self, username, password):
        """在当前操作中用本机输入的账号密码换取会话令牌。"""
        if not username or not password:
            raise SyncError("请填写 ZFile 账号和密码。")
        # 当前站点关闭了验证码校验，保留网页的四个字段；成功时 data 是令牌字符串。
        payload = {"username": username, "password": password, "verifyCode": "", "verifyCodeUUID": ""}
        data = self.post("/admin/login", payload, "登录")
        token = data.get("token") if isinstance(data, dict) else data
        if not isinstance(token, str) or not token:
            raise SyncError("登录没有返回令牌。请检查账号和站点登录设置。")
        self.token = token
        self.progress("ZFile 登录成功。")

    def same_site_url(self, value):
        """验证服务端返回的地址，确保会话令牌只发给已配置的站点。"""
        if not isinstance(value, str) or not value:
            raise SyncError("ZFile 没有返回有效的文件地址。")
        try:
            url = urljoin(self.base + "/", value)
            actual = urlsplit(url)
            origin = http_origin(actual)
        except ValueError:
            raise SyncError("ZFile 没有返回有效的文件地址。") from None
        if origin != self.origin or actual.username is not None or "\\" in url:
            raise SyncError("文件地址和站点地址不同。请核对 ZFile 站点地址和存储源设置。")
        return url

    def open(self, request, operation):
        """每次连接及阻塞读写最多等待十秒，失败后由完整操作负责重试。"""
        # 文件传输也要求返回接口错误，避免登录失效被重定向到网页后无法识别。
        request.add_unredirected_header("axios-request", "true")
        if self.token:
            request.add_unredirected_header("zfile-token", self.token)
        else:
            # Request 保存的是规范化名称，移除时也要使用相同大小写。
            request.remove_header("Zfile-token")
        return self.opener.open(request, timeout=CONNECTION_TIMEOUT)

    def _with_login(self, operation, send):
        """令牌失效时仅重新登录一次，重发当前请求，不重跑已经完成的同步步骤。"""
        try:
            return self._retry(operation, send)
        except LoginRequired:
            # 登录接口本身不能递归重新登录；公共目录也不能擅自改为账号访问。
            if operation == "登录" or not self.token or self.refresh_login is None:
                raise
        self.progress("ZFile 登录状态已失效，正在重新登录…")
        self.token = ""
        token = self.refresh_login()
        if not isinstance(token, str) or not token:
            raise LoginRequired()
        self.token = token
        # 再次被拒绝就交由调用方处理，不能无限登录或重复整次上传／拉取。
        return self._retry(operation, send)

    def _retry(self, operation, send):
        """每步最多尝试五次，首次连接失败立即重试，后续仅做短暂退避。

        重试包含响应读取，并由调用方重新打开文件流。
        """
        for attempt in range(1, MAX_ATTEMPTS + 1):
            # 首次只显示正常进度，发生真实重试后再展示次数和超时设置，避免被误认为已超时。
            if attempt == 1:
                self.progress(f"正在{operation}…")
            else:
                self.progress(f"正在{operation}（第 {attempt}/{MAX_ATTEMPTS} 次，连接等待上限 {CONNECTION_TIMEOUT} 秒）…")
            attempt_started = monotonic()
            try:
                return send()
            except HTTPError as error:
                # 站点把目录密码等业务错误放在 HTTP 500 中，仍需解析 JSON 给出操作提示。
                try:
                    if error.headers is not None and error.headers.get_content_type() == "application/json":
                        self.json_data(error, operation)
                    if error.code == 401 and operation != "登录":
                        raise LoginRequired()
                finally:
                    error.close()
                # 权限、地址等错误需要修改设置，重复提交无法解决。
                raise SyncError(f"ZFile {operation}失败（HTTP {error.code}）。") from None
            except (URLError, TimeoutError, ConnectionError, HTTPException):
                # 次数耗尽就结束，不为最后一次失败额外等待。
                if attempt == MAX_ATTEMPTS:
                    raise SyncError(
                        f"ZFile {operation}连接失败，已尝试 {MAX_ATTEMPTS} 次"
                        f"（每次连接等待上限 {CONNECTION_TIMEOUT} 秒）。请检查 VPN 和站点地址后点击重试。"
                    ) from None
                # 超时上限不充当失败后的等待时间；首次立即再试，连续失败才按一至三秒退避。
                # 请求已经消耗的时间计入间隔，避免一次十秒超时后还要额外等待。
                remaining = min(attempt - 1, MAX_RETRY_INTERVAL) - (monotonic() - attempt_started)
                if remaining > 0:
                    self.progress(
                        f"ZFile {operation}连接失败，等待 {remaining:.1f} 秒后重试"
                        f"（第 {attempt + 1}/{MAX_ATTEMPTS} 次）…"
                    )
                    sleep(remaining)
                else:
                    self.progress(f"ZFile {operation}连接失败，立即重试（第 {attempt + 1}/{MAX_ATTEMPTS} 次）…")

    @staticmethod
    def json_data(response, operation):
        status = getattr(response, "code", None)
        try:
            body = json.load(response)
        except (ValueError, UnicodeError):
            if status == 401 and operation != "登录":
                raise LoginRequired() from None
            raise SyncError(
                f"ZFile {operation}返回的不是接口数据。请确认站点地址和服务端接口配置后重试。"
            ) from None
        if not isinstance(body, dict) or str(body.get("code")) != "0":
            code = body.get("code") if isinstance(body, dict) else None
            code = str(code) if str(code).isdigit() else "未知"
            if code == "405":
                raise SyncError(
                    "共享目录需要独立的密码。请在对应 ZFile 设置中填写“共享目录密码”并保存后重试。"
                )
            if code == "406":
                raise SyncError("共享目录密码不正确。请核对网页访问该文件夹时使用的密码，再到 ZFile 设置中修改。")
            # HTTP 状态与业务码冲突时，明确的权限和目录密码错误不能清掉登录缓存。
            if status != 403 and code != "403" and operation != "登录" and (
                status == 401 or code in LOGIN_REQUIRED_CODES
            ):
                raise LoginRequired()
            hint = "请检查账号和密码。" if operation == "登录" else "请检查账号权限和目录设置。"
            raise SyncError(f"ZFile {operation}失败（业务码 {code}）。{hint}")
        return body.get("data")

    def post(self, endpoint, payload, operation):
        request = Request(
            self.base + endpoint,
            data=json.dumps(payload).encode("utf-8"),
            # 与网页使用相同的接口标记，避免服务端返回前端页面。
            headers={"Content-Type": "application/json", "Accept": "application/json", "axios-request": "true"},
            method="POST",
        )

        def send():
            with self.open(request, operation) as response:
                return self.json_data(response, operation)

        return self._with_login(operation, send)

    def upload(self, path, name):
        """先申请上传地址，再向 ZFile 的代理接口分块发送文件。"""
        size = path.stat().st_size
        data = self.post(
            "/api/file/operator/upload/file", dict(self.directory, name=name, size=size), "申请上传地址"
        )
        url = self.same_site_url(data)
        proxy_path = urlsplit(self.base).path + "/file/upload/"
        if not urlsplit(url).path.startswith(proxy_path):
            raise SyncError("当前存储源没有返回 ZFile 代理上传地址。")

        boundary = uuid4().hex
        prefix = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("ascii")
        suffix = f"\r\n--{boundary}--\r\n".encode("ascii")

        def send():
            # 上一次请求可能已消费部分文件，重试必须从头发送完整的 multipart。
            with path.open("rb") as source:
                chunks = chain((prefix,), iter(lambda: source.read(1024 * 1024), b""), (suffix,))
                request = Request(
                    url,
                    data=chunks,
                    method="POST",
                    headers={
                        "Content-Type": f"multipart/form-data; boundary={boundary}",
                        "Content-Length": str(len(prefix) + size + len(suffix)),
                    },
                )
                with self.open(request, "上传文件") as response:
                    self.json_data(response, "上传文件")

        self._with_login("上传文件", send)

    def list_files(self):
        data = self.post("/api/storage/files", self.directory, "获取目录")
        if not isinstance(data, dict) or not isinstance(data.get("files"), list):
            raise SyncError("文件列表格式与脚本支持的 ZFile 接口不匹配。")
        return [item for item in data["files"] if isinstance(item, dict) and item.get("type") == "FILE"]

    def download(self, item, path):
        url = self.same_site_url(item.get("url"))

        def send():
            # 每次下载覆盖上次的残缺文件，避免重试后拼接出损坏的 bundle。
            with self.open(Request(url), "下载文件") as response:
                prefix = b""
                headers = getattr(response, "headers", None)
                if headers is not None and headers.get_content_type() == "application/json":
                    # 部分站点把未登录返回为 HTTP 200 的 JSON；正常的校验说明本身也是 JSON。
                    # 只识别有界的小型未登录响应，其余内容原样写回，不能破坏校验说明或大文件。
                    prefix = response.read(64 * 1024 + 1)
                    if len(prefix) <= 64 * 1024:
                        try:
                            body = json.loads(prefix)
                        except (ValueError, UnicodeError):
                            body = None
                        if isinstance(body, dict) and str(body.get("code")) in LOGIN_REQUIRED_CODES:
                            raise LoginRequired()
                with path.open("wb") as destination:
                    destination.write(prefix)
                    shutil.copyfileobj(response, destination)
                # 分块 read 遇到提前断流可能只返回空字节，已声明的长度未读完时重试本次下载。
                remaining = getattr(response, "length", None)
                if isinstance(remaining, int) and remaining > 0:
                    raise IncompleteRead(b"", remaining)

        self._with_login("下载文件", send)
