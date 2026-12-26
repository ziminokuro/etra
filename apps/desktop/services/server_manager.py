"""enlibery 服务子进程管理：探测健康，必要时自动拉起，退出时回收。

- 监听端口取自设置的「服务地址」，不硬编码；
- 子进程退出（崩溃）后允许重新拉起；
- 子进程放入"随句柄关闭而终止"的 Job Object：主进程崩溃/被强杀时不留孤儿
  （孤儿 enlibery 会一直占着显存）。
"""
import ctypes
import json
import logging
import os
import secrets
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path
from urllib.parse import urlparse

log = logging.getLogger("app.server")


def check_translation_model(python: str, backend: str, directory: str) -> dict:
    """用服务解释器隔离试译，不在 Qt 进程中导入推理库或加载权重。"""
    if not (Path(backend) / "app/model_check.py").is_file():
        raise RuntimeError("当前服务目录缺少 app/model_check.py，请检查翻译服务设置。")
    try:
        proc = subprocess.run(
            [python, "-E", "-B", "-X", "utf8", "-m", "app.model_check", directory],
            cwd=backend, capture_output=True, encoding="utf-8", errors="replace",
            timeout=120, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("试译超时，请检查模型大小和可用显存。") from exc
    try:
        result = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError) as exc:
        log.error("模型探测异常 code=%s %s", proc.returncode, proc.stderr[-600:])
        raise RuntimeError("无法加载该模型，请检查 CTranslate2 格式、分词器和可用显存。") from exc
    if proc.returncode or result.get("error"):
        raise RuntimeError(result.get("error") or "模型探测进程异常退出。")
    return result

_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
    )]


class _JOB_BASIC_LIMIT(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _JOB_EXTENDED_LIMIT(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOB_BASIC_LIMIT),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _kill_on_close_job(proc) -> int | None:
    """把 proc 放进"随 Job 句柄关闭而终止"的 Job，返回 Job 句柄（需一直持有到本进程退出）。

    调用方进程（无论正常退出、崩溃还是被强杀）结束时内核关闭句柄，Job 内的子进程随之终止。
    失败时返回 None——不影响功能，只是退回到"可能留孤儿"。"""
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _JOB_EXTENDED_LIMIT()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
        )
        if ok:
            ok = kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(int(proc._handle)))
        if not ok:
            kernel32.CloseHandle(job)
            return None
        return job
    except Exception:
        log.exception("创建 Job Object 失败，子进程将不随主进程退出")
        return None


class ServerManager:
    def __init__(self, cfg):
        self.cfg = cfg
        self._proc: subprocess.Popen | None = None
        self._probe = None
        self._job: int | None = None
        self._launched_url = None
        self._model_key = ""
        self._model_dir = getattr(cfg, "translation_model_dir", "")
        # ensure_running 会被监控线程和请求线程同时调用：串行化，避免并发拉起多个进程
        self._lock = threading.RLock()
        self._stop_requested = threading.Event()

    @property
    def _base_url(self) -> str:
        return (self.cfg.server_url or "http://127.0.0.1:8000").rstrip("/")

    def _host_port(self) -> tuple[str, int]:
        """从 server_url 解析自动拉起用的 host/port。"""
        url = self._base_url if "//" in self._base_url else "//" + self._base_url
        u = urlparse(url)
        host = u.hostname or "127.0.0.1"
        port = u.port or 8000
        if u.scheme == "https":
            log.warning("server_url 为 https，自动拉起的本地服务不支持 TLS，仍以 http 启动端口 %s", port)
        return host, port

    def health_ok(self) -> bool:
        import httpx

        base = self._base_url
        try:
            url = base + "/api/health"
            if urlparse(base).hostname not in ("127.0.0.1", "localhost", "::1"):
                return httpx.get(url, timeout=3).status_code == 200
            with self._lock:
                if self._stop_requested.is_set():
                    return httpx.get(url, timeout=1, trust_env=False).status_code == 200
                if self._probe is None:
                    self._probe = httpx.Client(timeout=httpx.Timeout(3, connect=0.35), trust_env=False)
                return self._probe.get(url).status_code == 200
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            return False

    def ensure_running(self, timeout_s: float = 120) -> bool:
        """确保服务可用：已健康直接返回；否则按需拉起并等待就绪。"""
        with self._lock:
            if self._stop_requested.is_set():  # 正在退出：不再拉起，免得留下一个没人等待的子进程
                return False
            base = self._base_url
            if self._proc is not None and self._launched_url != base:
                self._stop_child()  # 更换服务地址，只回收自己启动的旧服务
            if self.health_ok():
                return True
            # 进程已退出（崩溃/被杀）：清掉句柄，允许重新拉起
            if self._proc is not None and self._proc.poll() is not None:
                log.warning("enlibery 进程已退出 code=%s，将重新拉起", self._proc.returncode)
                self._release()
            if not self.cfg.enlibery_auto_start or self._stop_requested.is_set() or base != self._base_url:
                return False
            if self._proc is None and not self._spawn():
                return False
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline and not self._stop_requested.is_set():
                if base != self._base_url:
                    return False
                if self.health_ok():
                    return True
                if self._proc.poll() is not None:
                    log.error("enlibery 进程已退出 code=%s", self._proc.returncode)
                    self._release()
                    return False
                self._stop_requested.wait(0.2)
            return False

    def _spawn(self) -> bool:
        py = Path(self.cfg.enlibery_python)
        cwd = Path(self.cfg.enlibery_dir)
        if not py.is_file():
            log.error("enlibery python 不存在: %s", py)
            return False
        if not (cwd / "app" / "main.py").is_file():
            log.error("enlibery 目录不正确: %s", cwd)
            return False
        base = self._base_url
        host, port = self._host_port()
        env = os.environ.copy()
        env.pop("ETRA_MODEL_CONTROL_KEY", None)
        if host in ("localhost", "127.0.0.1", "::1"):
            if self.cfg.api_key:
                env.setdefault("LIBRARY_API_KEY", self.cfg.api_key)
            self._model_key = secrets.token_hex(32)
            env["ETRA_MODEL_CONTROL_KEY"] = self._model_key
        if self._model_dir:
            env["LIBRARY_OPUS_DIR"] = self._model_dir
        log_dir = Path(__file__).resolve().parents[1] / "logs"
        log_dir.mkdir(exist_ok=True)
        try:
            # Popen 会复制子进程需要的标准流句柄，父进程可以立即释放自己的副本。
            with (log_dir / "enlibery.log").open("ab") as out, (log_dir / "enlibery.err").open("ab") as err:
                self._proc = subprocess.Popen(
                    [str(py), "-m", "uvicorn", "app.main:app", "--host", host, "--port", str(port)],
                    cwd=str(cwd), env=env, stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW,
                )
        except Exception:
            log.exception("启动 enlibery 失败")
            self._release()
            return False
        self._launched_url = base
        self._job = _kill_on_close_job(self._proc)
        log.info("已启动 enlibery 子进程 pid=%s (%s:%s)", self._proc.pid, host, port)
        return True

    def _local_model_headers(self):
        if (not self._model_key or self._proc is None or self._proc.poll() is not None
                or self._launched_url != self._base_url or self._stop_requested.is_set()):
            raise RuntimeError("仅可切换由 etra 启动的本机服务。独立服务请在服务端配置模型。")
        return {"X-API-Key": self.cfg.api_key, "X-Etra-Control": self._model_key}

    def model_status(self):
        import httpx

        with self._lock:
            response = httpx.get(f"{self._base_url}/api/models/status",
                                 headers=self._local_model_headers(), trust_env=False, timeout=5)
            return response.raise_for_status().json()["translator"]

    def switch_model(self, directory: str, setting: str, require_cuda: bool):
        """仅与本进程管理的子服务通信，切换成功后自愈重启也使用新目录。"""
        import httpx

        with self._lock:
            headers = self._local_model_headers()
            url = f"{self._launched_url}/api/models/translation"
        response = httpx.post(url, headers=headers, trust_env=False, timeout=120,
                              json={"directory": directory, "require_cuda": require_cuda})
        if response.status_code == 404:
            raise RuntimeError("当前翻译服务尚不支持切换，请从托盘退出后重新启动 etra。")
        if response.is_error:
            raise RuntimeError(response.json().get("detail", "服务拒绝切换模型。"))
        with self._lock:
            if headers != self._local_model_headers():
                raise RuntimeError("翻译服务已更换，请重新检测。")
            self._model_dir = setting
        return response.json()

    def _release(self):
        """丢弃当前子进程的句柄（不终止进程）。"""
        self._proc = None
        if self._job is not None:
            try:
                ctypes.windll.kernel32.CloseHandle(self._job)
            except Exception:
                pass
            self._job = None
        self._launched_url = None
        self._model_key = ""

    def _stop_child(self):
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            except OSError:
                log.exception("停止 enlibery 失败")
            log.info("enlibery 子进程已停止")
        self._release()

    def stop(self):
        self._stop_requested.set()
        with self._lock:
            self._stop_child()
            if self._probe is not None:
                self._probe.close()
                self._probe = None
