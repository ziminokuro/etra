"""enlibery FastAPI 服务 HTTP 客户端封装（线程安全）。

httpx.Client 本身线程安全，锁只保护 Client 的创建/替换，请求本身不持锁——
否则一次长音频转写会阻塞期间的所有划词翻译。
"""
import logging
import threading
from contextlib import contextmanager
from typing import BinaryIO
from urllib.parse import urlsplit

log = logging.getLogger("app.client")


class TranslateClient:
    def __init__(self, base_url: str, api_key: str, timeout: float = 120):
        self._base = (base_url or "").rstrip("/")
        self._key = api_key or ""
        self._timeout = timeout
        self._lock = threading.Lock()
        self._client = None
        self._active = {}
        self._wait_ready = None

    def set_ready_hook(self, fn):
        """注册"服务未就绪"回调：连接失败时先调用 fn()，返回 True 表示服务已拉起、值得重试。

        由 ServerManager.ensure_running 提供，使启动阶段/崩溃后的首个请求不再直接失败。"""
        self._wait_ready = fn

    def reconfigure(self, base_url: str, api_key: str):
        base = (base_url or "").rstrip("/")
        key = api_key or ""
        with self._lock:
            if base == self._base and key == self._key:
                return  # 设置未变：不打断进行中的请求
            self._base = base
            self._key = key
            old, self._client = self._client, None
            idle = old is not None and old not in self._active
        if idle:
            old.close()

    @contextmanager
    def _session(self):
        """正在上传的文件继续交给原服务，最后一个在途请求负责释放旧连接。"""
        import httpx

        with self._lock:
            if self._client is None:
                local = urlsplit(self._base).hostname in ("127.0.0.1", "localhost", "::1")
                self._client = httpx.Client(
                    base_url=self._base,
                    headers={"X-API-Key": self._key},
                    timeout=httpx.Timeout(self._timeout, connect=0.5) if local else self._timeout,
                    trust_env=not local,
                )
            client = self._client
            self._active[client] = self._active.get(client, 0) + 1
        try:
            yield client
        finally:
            with self._lock:
                self._active[client] -= 1
                idle = not self._active[client]
                if idle:
                    del self._active[client]
                retired = client is not self._client
            if retired and idle:
                client.close()

    def _request(self, method: str, url: str, **kwargs):
        """发请求；连接阶段失败（服务尚未启动/刚崩溃）时等待服务就绪后重试一次。"""
        import httpx

        with self._session() as client:
            try:
                return client.request(method, url, **kwargs)
            except httpx.TransportError as e:
                if isinstance(e, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout)):
                    raise
                if client is not self._client or self._wait_ready is None or not self._wait_ready():
                    raise
                log.info("翻译服务已恢复，重试请求 %s", url)
                return client.request(method, url, **kwargs)

    @staticmethod
    def _ok(r):
        """非 2xx 时抛错。服务端在 detail 里给了原因就带出来（界面直接显示这段文字），
        否则用户只能看到一句 '400 Bad Request'。"""
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if isinstance(detail, str) and detail:
                raise RuntimeError(f"服务返回 {r.status_code}：{detail}")
            r.raise_for_status()
        return r

    def translate(self, text: str, mode: str = "auto") -> dict:
        return self._ok(self._request("POST", "/api/translate", json={"text": text, "mode": mode})).json()

    def transcribe(self, filename: str, data: bytes | BinaryIO, quality: str = "default", translate: bool = True) -> dict:
        r = self._request(
            "POST",
            "/api/transcribe",
            files={"file": (filename, data)},
            data={"quality": quality, "translate": translate},
        )
        return self._ok(r).json()

    def dict_suggest(self, prefix: str, limit: int = 10) -> list[str]:
        r = self._request("GET", "/api/dict/suggest", params={"prefix": prefix, "limit": limit})
        return self._ok(r).json().get("words", [])
