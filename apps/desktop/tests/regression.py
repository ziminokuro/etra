"""etra 回归检验。

覆盖：静态编译、后端单元测试、桌面端纯逻辑、enlibery 集成（HTTP）、OCR、语音合成、界面（离屏）。

用法（apps/desktop 目录下）：
    py -3.13 tests\\regression.py             # 全部
    py -3.13 tests\\regression.py --isolated  # 用随机本机端口独立拉起后端，不访问在用服务
    py -3.13 tests\\regression.py --no-tts    # 跳过语音合成（不占显存、更快）
    py -3.13 tests\\regression.py --no-server # 跳过需要 enlibery 的部分
    py -3.13 tests\\regression.py --filter 浮窗  # 只跑名字里含"浮窗"的用例（改了哪块就跑哪块）

与真实应用一致的地方：enlibery 未运行时按设置自动拉起（本脚本拉起的在结束时关闭），
读取真实的配置与音色。对使用环境无副作用：配置读写走内存副本，音色缓存用临时目录，
剪贴板用替身，不注入按键，不播放声音，界面跑在 Qt 离屏平台上不弹窗。

退出码 0 表示全部通过，任一失败为 1。
"""
import ast
import contextlib
import importlib
import json
import logging
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
from pathlib import Path

ARGS = sys.argv[1:]
APP_DIR = Path(__file__).resolve().parents[1]
WORKSPACE = APP_DIR.parents[1]
ENLIBERY = WORKSPACE / "services" / "backend"
OCR_PNG = WORKSPACE / "packages" / "ocr" / "test.png"
SAMPLE_AUDIO = APP_DIR / "tts" / "examples" / "sample.ogg"

sys.path.insert(0, str(APP_DIR))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # 必须早于 QApplication 创建
os.chdir(APP_DIR)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
logging.basicConfig(level=logging.WARNING)


# ====================== 子进程模式（供"退出安全""子进程托管"两个用例驱动） ======================
def _job_harness(outfile: str, use_job: bool):
    """拉起一个长活的子进程（可选放进 Job），把自己的真实 PID 和子进程 PID 写入 outfile 后长睡。"""
    from services.server_manager import _kill_on_close_job

    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if use_job:
        _kill_on_close_job(proc)
    Path(outfile).write_text(json.dumps({"harness": os.getpid(), "child": proc.pid}), encoding="utf-8")
    time.sleep(90)


def _mgr_harness(outfile: str, server_url: str | None):
    """用真实的 ServerManager 拉起 enlibery 后长睡，供"桌面进程被强杀后子进程是否留孤儿"的联调用例使用。"""
    from services.server_manager import ServerManager

    cfg = config_copy(AppConfig())
    if server_url:
        cfg.server_url = server_url
        cfg.enlibery_auto_start = True
    mgr = ServerManager(cfg)
    ready = mgr.ensure_running(timeout_s=180)
    info = {"harness": os.getpid(), "child": mgr._proc.pid if ready and mgr._proc else None}
    Path(outfile).write_text(json.dumps(info), encoding="utf-8")
    time.sleep(120)
    mgr.stop()


def _exit_probe():
    """复现"退出时仍有耗时任务在跑"：0.5 秒后退出应用，而任务要 30 秒。"""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from services.worker import Worker

    app = QApplication(sys.argv)
    worker = Worker(lambda: time.sleep(30))
    worker.start()
    QTimer.singleShot(500, app.quit)
    app.exec()
    sys.exit(0)


if ARGS[:1] == ["--job-harness"]:
    _job_harness(ARGS[1], "--no-job" not in ARGS)
    sys.exit(0)
if ARGS[:1] == ["--exit-probe"]:
    _exit_probe()

from config import DEFAULT_API_KEY, DEFAULT_TTS_MODELS_DIR, AppConfig  # noqa: E402


class FakeSettings:
    """QSettings 的内存替身。"""

    def __init__(self, data=None):
        self.data = dict(data or {})

    def value(self, key, default=None):
        return self.data.get(key, default)

    def setValue(self, key, value):
        self.data[key] = value

    def allKeys(self):
        return list(self.data)


def config_copy(real: AppConfig) -> AppConfig:
    """真实配置的内存副本：读到的值与真实一致，写入不落注册表。"""
    c = AppConfig()
    c._qs = FakeSettings({k: real._qs.value(k) for k in real._qs.allKeys()})
    return c


if ARGS[:1] == ["--mgr-harness"]:
    _mgr_harness(ARGS[1], ARGS[2] if len(ARGS) > 2 else None)
    sys.exit(0)

import httpx  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtCore import QEventLoop, QMimeData, QObject, QByteArray, QRect, QTimer, Qt, Signal  # noqa: E402
from PySide6.QtGui import QImage, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from services import selection_hook as sh  # noqa: E402
from services import tts_service, win32_input  # noqa: E402
from services.ocr_service import OCRService, qimage_to_bgr  # noqa: E402
from services.selection_hook import (  # noqa: E402
    GlobalHotkey, SelectionWatcher, _restore_clipboard, _snapshot_clipboard, capture_selected_text)
from services.server_manager import ServerManager  # noqa: E402
from services.tts_service import VoiceEngine, _localize, _prune_voice_refs  # noqa: E402
from services.translate_client import TranslateClient  # noqa: E402
from ui import settings_dialog as sd  # noqa: E402
from ui.capture_overlay import CaptureOverlay  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.overlay import OverlayWindow  # noqa: E402
from ui.result_window import ResultWindow  # noqa: E402
from ui.voice_editor import VoiceEditorDialog  # noqa: E402

CONFIG_PROPS = (
    "selection_enabled", "voice_enabled", "tts_hotkey", "tts_gpt_path", "tts_sovits_path",
    "current_voice", "voice_profiles", "tts_use_bert", "tts_language", "tts_models_dir", "capture_hotkey",
    "server_url", "api_key", "enlibery_auto_start", "enlibery_dir", "enlibery_python",
    "ocr_min_score", "ocr_use_cuda", "translation_model_dir",
)

FILTER = ARGS[ARGS.index("--filter") + 1] if "--filter" in ARGS and ARGS.index("--filter") + 1 < len(ARGS) else None

RESULTS: list[tuple[str, str, str]] = []
OWNED_SERVERS: list[ServerManager] = []  # 本脚本拉起的 enlibery，结束时统一关闭


# ====================== 结果收集 ======================
class _Skip(Exception):
    """用例的前置条件不满足时抛出，记为跳过而不是失败。"""


def _record(status: str, name: str, detail: str = ""):
    RESULTS.append((status, name, detail))
    print(f"[{status}] {name}" + (f"  ({detail})" if detail else ""), flush=True)


def check(name: str, cond, detail: str = "") -> bool:
    _record("PASS" if cond else "FAIL", name, detail)
    return bool(cond)


def skip(name: str, why: str = ""):
    _record("SKIP", name, why)


def section(title: str):
    print(f"\n=== {title} ===", flush=True)


def case(name: str):
    """把用例包起来：抛异常记为失败，而不是中断整轮检验。指定了 --filter 时只运行名字匹配的用例。"""

    def deco(fn):
        if FILTER and FILTER not in name:
            _record("SKIP", name, "--filter")
            return fn
        try:
            detail = fn()
            _record("PASS", name, detail or "")
        except _Skip as e:
            _record("SKIP", name, str(e))
        except Exception as e:  # noqa: BLE001
            tb = traceback.extract_tb(e.__traceback__)[-1]
            _record("FAIL", name, f"{type(e).__name__}: {e}  @ {Path(tb.filename).name}:{tb.lineno}")
        return fn

    return deco


def enlibery_log_tail(lines: int = 6) -> str:
    """enlibery 错误输出的最后几行，用在失败信息里省得再去翻日志。"""
    try:
        text = (APP_DIR / "logs" / "enlibery.err").read_bytes()[-3000:].decode("utf-8", errors="replace")
    except OSError:
        return ""
    tail = [ln for ln in text.splitlines() if ln.strip()][-lines:]
    return "\n".join("\n      " + ln for ln in tail)


def pid_alive(pid: int) -> bool:
    """tasklist 的输出是系统代码页（中文 Windows 为 GBK），按字节匹配以免解码失败。"""
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True).stdout
    return re.search(rf"\s{pid}\s".encode(), out or b"") is not None


# ====================== 测试替身 ======================
def free_local_port() -> int:
    """由系统分配空闲 IPv4 回环端口，排除桌面服务的默认端口。"""
    import socket

    while True:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port != 8000:
            return port


def config_props(cfg) -> dict:
    return {name: getattr(cfg, name) for name in CONFIG_PROPS}


_LONG_AUDIO: dict = {}


def long_audio() -> tuple[str, bytes]:
    """约 6.5 分钟的单声道 16kHz 测试音频（样例拼接），约 25MB。

    本机 whisper 约 40 倍速，几秒钟的音频瞬间就转完了，不足以构成并发场景。"""
    if "data" not in _LONG_AUDIO:
        import io

        import soundfile as sf

        data, rate = sf.read(str(SAMPLE_AUDIO), dtype="float32")  # 样例是 48kHz 双声道
        if data.ndim > 1:
            data = data.mean(axis=1)  # 转单声道
        data = data[::3]              # 简单抽取到 16kHz（whisper 的原生采样率），控制文件体积
        buf = io.BytesIO()
        sf.write(buf, np.tile(data, 56), rate // 3, format="WAV", subtype="FLOAT")
        _LONG_AUDIO["data"] = buf.getvalue()
    return "long.wav", _LONG_AUDIO["data"]


def start_transcribe(cli, name: str, payload: bytes, translate: bool):
    """在后台线程发一次长音频转写，返回 (线程, 是否成功, 异常列表)。

    线程里的异常必须记下来：否则请求一发出就失败时，线程瞬间结束，调用方会把"没构成并发"当成
    前置条件不满足而跳过，恰好掩盖要抓的故障。"""
    done, errs = [], []

    def run():
        try:
            cli.transcribe(name, payload, "default", translate)
        except Exception as e:  # noqa: BLE001
            errs.append(e)
        else:
            done.append(1)

    t = threading.Thread(target=run)
    t.start()
    return t, done, errs


def tts_cfg(**over) -> types.SimpleNamespace:
    base = dict(current_voice="", voice_profiles=[], tts_models_dir="",
                tts_gpt_path="", tts_sovits_path="", tts_use_bert=False, tts_language="auto")
    return types.SimpleNamespace(**{**base, **over})


class FakeClipboard:
    """QClipboard 的最小替身：只在测试进程内使用，不触碰系统剪贴板。"""

    def __init__(self, text="", html=None, image=None, extra=None):
        self._md = QMimeData()
        if text:
            self._md.setText(text)
        if html:
            self._md.setHtml(html)
        if image is not None:
            self._md.setImageData(image)
        for fmt, data in (extra or {}).items():
            self._md.setData(fmt, QByteArray(data))

    def mimeData(self):
        return self._md

    def text(self):
        return self._md.text()

    def image(self):
        return QImage(self._md.imageData()) if self._md.hasImage() else QImage()

    def pixmap(self):
        return QPixmap()

    def formats(self):
        return self._md.formats()

    def set_text(self, text: str):
        md = QMimeData()
        md.setText(text)
        self._md = md

    def setMimeData(self, md):
        self._md = md

    def clear(self):
        self._md = QMimeData()


class BrokenClipboard:
    def mimeData(self):
        raise RuntimeError("剪贴板被占用")


class StubVoice(QObject):
    """VoiceEngine 的替身：只提供界面需要的信号与方法，不加载模型。"""

    status_changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.spoken = []

    def speak(self, text):
        self.spoken.append(text)
        return True

    def backup_profiles(self):
        pass

    def reload(self):
        pass


class _FakeMsgBox:
    """替换 QMessageBox：把弹窗内容记下来而不是真的弹窗。"""
    warnings = []

    @staticmethod
    def warning(parent, title, text, *args):
        _FakeMsgBox.warnings.append((title, text))
        return 0


@contextlib.contextmanager
def isolated_voice_refs():
    """把 voice_refs/ 与索引重定向到临时目录，避免动到真实的音色副本。"""
    tmp = Path(tempfile.mkdtemp(prefix="etra_refs_"))
    saved = (tts_service.VOICE_REFS, tts_service.INDEX_FILE, tts_service._index_cache)
    tts_service.VOICE_REFS = tmp
    tts_service.INDEX_FILE = tmp / "index.json"
    tts_service._index_cache = None
    try:
        yield tmp
    finally:
        tts_service.VOICE_REFS, tts_service.INDEX_FILE, tts_service._index_cache = saved
        shutil.rmtree(tmp, ignore_errors=True)


# ====================== Qt 事件循环辅助 ======================
app = QApplication.instance() or QApplication(sys.argv)


def spin(ms: int):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait_until(pred, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > deadline:
            return False
        spin(30)
    return True


# ====================== 1. 静态检查 ======================
def source_files() -> list[Path]:
    app_py = [p for p in APP_DIR.rglob("*.py")
              if not any(part in (".venv", "tts", "__pycache__") for part in p.relative_to(APP_DIR).parts)]
    return sorted(app_py + list((ENLIBERY / "app").rglob("*.py")) + list((ENLIBERY / "scripts").rglob("*.py"))
                  + [WORKSPACE / "packages" / "ocr" / "ocr.py"])


def scan_unused_imports(files: list[Path]) -> list[str]:
    found = []
    for f in files:
        src = f.read_text(encoding="utf-8-sig")
        lines = src.splitlines()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                names = [((a.asname or a.name).split(".")[0], a.name) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [(a.asname or a.name, a.name) for a in node.names if a.name != "*"]
            else:
                continue
            rest = "\n".join(lines[:node.lineno - 1] + lines[node.end_lineno:])
            for asname, orig in names:
                if not re.search(r"\b" + re.escape(asname) + r"\b", rest):
                    found.append(f"{f.relative_to(WORKSPACE)}:{node.lineno} '{orig}'")
    return found


def scan_undefined_names(files: list[Path]) -> list[str]:
    """找出"引用了但任何作用域都没定义"的全局名——编译能通过、运行才 NameError 的那类错误。"""
    import builtins
    import symtable

    implicit = {"__class__", "__file__", "__name__", "__doc__", "__spec__", "__package__",
                "__loader__", "__builtins__", "__path__", "__module__", "__qualname__", "__dict__"}
    allowed = set(vars(builtins)) | implicit
    found = []

    def walk(table, defined, where):
        for sym in table.get_symbols():
            name = sym.get_name()
            if sym.is_referenced() and sym.is_global() and name not in defined and name not in allowed:
                found.append(f"{where}: '{name}'（作用于 {table.get_name()}）")
        for child in table.get_children():
            walk(child, defined, where)

    for f in files:
        src = f.read_text(encoding="utf-8-sig")
        if re.search(r"^\s*from\s+\S+\s+import\s+\*", src, re.M):  # 星号导入：无法静态判断
            continue
        top = symtable.symtable(src, str(f), "exec")
        walk(top, {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()},
             f.relative_to(WORKSPACE))
    return found


def static_checks():
    section("静态检查")
    files = source_files()

    @case("全部源文件可编译")
    def _():
        bad = []
        for p in files:
            try:
                py_compile.compile(str(p), doraise=True)
            except py_compile.PyCompileError as e:
                bad.append(f"{p.name}: {e.msg}")
        assert not bad, "; ".join(bad)
        return f"{len(files)} 个文件"

    @case("无未定义的全局名（运行时 NameError）")
    def _():
        undefined = scan_undefined_names(files)
        assert not undefined, "; ".join(undefined)

    @case("无未使用的导入")
    def _():
        unused = scan_unused_imports(files)
        assert not unused, "; ".join(unused)


# ====================== 2. 桌面端单元测试 ======================
def desktop_units():
    section("桌面端单元测试（不依赖服务与模型）")

    @case("热键组合解析：合法组合得到 (修饰键, 虚拟键码)，非法组合被拒绝")
    def _():
        from services.win32_input import MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, parse_combo

        assert parse_combo("f7") == (0, 0x76)
        assert parse_combo("ctrl+shift+v") == (MOD_CONTROL | MOD_SHIFT, ord("V"))
        assert parse_combo("alt+f2") == (MOD_ALT, 0x71)
        assert parse_combo("win+1") == (MOD_WIN, 0x31)
        assert parse_combo("esc")[1] == 0x1B and parse_combo("f24")[1] == 0x87
        for bad in ("", "bad key", "f25", "ctrl+", "v+x", "ctrl+alt+"):
            assert parse_combo(bad) is None, bad
        return "6 种合法 + 6 种非法"

    @case("配置：失效的模型目录回落到默认并写回，其余类型解析正确")
    def _():
        c = AppConfig()
        c._qs = FakeSettings({})
        assert c.tts_models_dir == DEFAULT_TTS_MODELS_DIR
        c._qs = FakeSettings({"tts_models_dir": r"C:\no\such\dir"})
        assert c.tts_models_dir == DEFAULT_TTS_MODELS_DIR
        assert c._qs.value("tts_models_dir") == DEFAULT_TTS_MODELS_DIR, "应把修正后的值写回"
        c._qs = FakeSettings({"tts_models_dir": str(APP_DIR)})
        assert c.tts_models_dir == str(APP_DIR), "存在的目录应保留"
        c._qs = FakeSettings({"voice_enabled": "false", "ocr_min_score": "0.75", "capture_hotkey": "ctrl+f9"})
        assert c.voice_enabled is False and c.ocr_min_score == 0.75 and c.capture_hotkey == "ctrl+f9"
        c._qs = FakeSettings({"voice_enabled": "TRUE", "ocr_min_score": "坏值"})
        assert c.voice_enabled is True and c.ocr_min_score == 0.5, "坏值应回落默认"

    @case("服务托管：共享解释器兼容旧默认路径，保留独立环境与自定义设置")
    def _():
        from unittest.mock import patch

        c = AppConfig()
        c._qs = FakeSettings({})
        default = Path(sys.executable)
        if default.name.lower() == "pythonw.exe":
            default = default.with_name("python.exe")
        assert Path(c.enlibery_python) == default
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "python.exe"
            with patch("config._LEGACY_ENLIBERY_PY", old):
                c.enlibery_python = str(old)
                assert Path(c.enlibery_python) == default
                assert c._qs.value("enlibery_python") == str(old)
                old.touch()
                assert c.enlibery_python == str(old)
                c.enlibery_python = "custom/python.exe"
                assert c.enlibery_python == "custom/python.exe"

    @case("服务托管：监听地址从「服务地址」解析，不硬编码端口")
    def _():
        def host_port(url):
            return ServerManager(types.SimpleNamespace(server_url=url))._host_port()

        assert host_port("http://127.0.0.1:8000") == ("127.0.0.1", 8000)
        assert host_port("http://localhost:9001") == ("localhost", 9001)
        assert host_port("http://192.168.1.5:8123/") == ("192.168.1.5", 8123)
        assert host_port("http://my-host") == ("my-host", 8000)

    @case("剪贴板快照/还原：文本、HTML、图片、文件列表与私有格式全部保留")
    def _():
        img = QImage(8, 8, QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.red)
        custom = 'application/x-qt-windows-mime;value="Rich Text Format"'
        cb = FakeClipboard(text="hello", html="<b>hello</b>", image=img,
                           extra={"text/uri-list": b"file:///C:/a.txt\r\n", custom: b"{\\rtf1 raw}"})
        snap = _snapshot_clipboard(cb)
        assert snap is not None and set(snap["raw"]) == {"text/uri-list", custom}, snap and snap["raw"]
        cb.clear()
        cb.set_text("changed")
        _restore_clipboard(cb, snap)
        md = cb.mimeData()
        assert md.text() == "hello" and md.hasHtml()
        assert bytes(md.data("text/uri-list")) == b"file:///C:/a.txt\r\n"
        assert bytes(md.data(custom)) == b"{\\rtf1 raw}"
        restored = md.imageData()
        assert md.hasImage() and restored.width() == 8 and restored.pixelColor(0, 0) == Qt.GlobalColor.red
        return "5 类格式"

    @case("空剪贴板：还原时不写入任何内容")
    def _():
        cb = FakeClipboard()
        before = cb._md
        _restore_clipboard(cb, _snapshot_clipboard(cb))
        assert cb._md is before and not cb.formats()

    @case("剪贴板快照失败：放弃本次捕获，不发送 Ctrl+C、不改动剪贴板")
    def _():
        sent, got = [], []
        orig = sh.win32_input.send_ctrl_c
        sh.win32_input.send_ctrl_c = lambda: sent.append(1) or True
        try:
            capture_selected_text(BrokenClipboard(), got.append)
        finally:
            sh.win32_input.send_ctrl_c = orig
        assert got == [""] and not sent

    def run_capture(cb, copied_text, send_ok=True, timeout=6.0):
        """跑一次 capture_selected_text。send_ctrl_c 被替换为"模拟目标应用把 copied_text 复制到剪贴板"。

        返回 (回调拿到的文本, 发送 Ctrl+C 那一刻剪贴板里的文本, 耗时秒)。"""
        got, at_send, t0 = [], {}, time.monotonic()

        def fake_send():
            at_send["text"] = cb.text()
            if send_ok and copied_text is not None:
                QTimer.singleShot(150, lambda: cb.set_text(copied_text))
            return send_ok

        orig = sh.win32_input.send_ctrl_c
        sh.win32_input.send_ctrl_c = fake_send
        try:
            capture_selected_text(cb, got.append)
            wait_until(lambda: bool(got), timeout)
        finally:
            sh.win32_input.send_ctrl_c = orig
        return (got[-1] if got else "<超时>"), at_send.get("text"), time.monotonic() - t0

    @case("选区捕获：先清空再注入 Ctrl+C，取到文本后剪贴板被还原")
    def _():
        cb = FakeClipboard(text="OLD CONTENT")
        text, at_send, _ = run_capture(cb, "  hello world  ")
        assert text == "hello world", text
        assert at_send == "", "注入 Ctrl+C 之前剪贴板应已被清空"
        assert cb.text() == "OLD CONTENT", "结束后应还原原有内容"

    @case("选区捕获：选区内容与剪贴板原有文本相同时也能取到")
    def _():
        cb = FakeClipboard(text="hello world")
        text, _, _ = run_capture(cb, "hello world")
        assert text == "hello world" and cb.text() == "hello world"

    @case("选区捕获：Ctrl+C 无效时超时返回空并还原剪贴板")
    def _():
        cb = FakeClipboard(text="OLD CONTENT")
        text, _, took = run_capture(cb, None)
        assert text == "" and cb.text() == "OLD CONTENT" and 1.2 <= took <= 5, (text, took)
        return f"{took:.1f}s"

    @case("选区捕获：按键注入失败时立即返回空并还原剪贴板")
    def _():
        cb = FakeClipboard(text="OLD CONTENT")
        text, _, took = run_capture(cb, "x", send_ok=False)
        assert text == "" and cb.text() == "OLD CONTENT" and took < 1.5, (text, took)

    @case("选区捕获：非英文或过长的内容被丢弃")
    def _():
        text, _, _ = run_capture(FakeClipboard(), "你好，世界")
        assert text == ""
        text, _, _ = run_capture(FakeClipboard(), "word " * 60)
        assert text == ""

    class Left:
        name = "left"

    class Right:
        name = "right"

    @case("划词判定：单击不触发，拖选触发并带出代际号，右键忽略")
    def _():
        w = SelectionWatcher(FakeClipboard(), lambda: True)  # is_self_active=True：不会真的去捕获
        req, dismissed = [], []
        w.capture_requested.connect(lambda rect, gen: req.append((QRect(rect), gen)))
        w.dismissed.connect(dismissed.append)

        w._on_click(100, 100, Left, True)
        w._on_click(103, 101, Left, False)  # 位移约 3px：是单击
        assert len(dismissed) == 1 and not req, "单击不应触发捕获"

        w._on_click(100, 100, Left, True)
        time.sleep(0.2)
        w._on_click(300, 140, Left, False)  # 拖选；(300,140) 是被包含的端点，所以是 201x41
        assert len(req) == 1 and req[0][0] == QRect(100, 100, 201, 41), req
        assert req[0][1] == dismissed[-1], "捕获请求应携带本次划词的代际号"

        w._last_trigger = 0.0
        w._on_click(300, 140, Left, True)
        time.sleep(0.2)
        w._on_click(100, 100, Left, False)  # 反向拖选：规范化后应是同一块区域
        # 注：QRect::normalized() 对负宽高的矩形会两端各缩 1px，所以只比较中心点与量级
        assert req[1][0].center() == req[0][0].center() and req[1][1] > req[0][1], req
        assert abs(req[1][0].width() - req[0][0].width()) <= 2

        n = len(dismissed)
        w._on_click(0, 0, Right, True)
        w._on_click(0, 0, Right, False)
        assert len(dismissed) == n, "右键不应算作取消选中"
        w.deleteLater()

    @case("音色副本：内容寻址、同内容去重、原文件删除后仍可用、宽限期后才清理")
    def _():
        with isolated_voice_refs(), tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "src").mkdir()
            a, b, c = d / "src" / "a.ogg", d / "src" / "b.ogg", d / "src" / "c.ogg"
            a.write_bytes(b"AAA")
            b.write_bytes(b"AAA")
            c.write_bytes(b"CCC")
            pa, pb, pc = _localize(a), _localize(b), _localize(c)
            assert pa and pa == pb and pc != pa, "同内容应指向同一个副本"
            assert Path(pa).parent == tts_service.VOICE_REFS and re.fullmatch(r"[0-9a-f]{12}\.ogg", Path(pa).name)
            a.unlink()
            assert _localize(a) == pa, "原文件删除后应按索引找回副本"
            assert _localize(str(a).upper().replace("\\", "/")) == pa, "路径键应与大小写/斜杠无关"
            assert _localize(d / "src" / "missing.ogg") is None

            with tts_service._edit_index():
                _prune_voice_refs(set())
            assert Path(pa).is_file(), "刚复制的副本在宽限期内不应被删除"
            old = time.time() - 10 * 86400
            os.utime(pa, (old, old))
            with tts_service._edit_index():
                _prune_voice_refs(set())
            assert not Path(pa).is_file() and _localize(a) is None, "过期副本应被删除并清掉索引"
            assert Path(pc).is_file()

    @case("音色加载：原文件被清理后命名音色依然可用，多段权重保留")
    def _():
        with isolated_voice_refs() as refs, tempfile.TemporaryDirectory() as d:
            src = Path(d) / "voice"
            src.mkdir()
            s1, s2, prompt = src / "s1.ogg", src / "s2.ogg", src / "p.ogg"
            for p in (s1, s2, prompt):
                p.write_bytes(b"data-" + p.name.encode())
            cfg = tts_cfg(current_voice="yuki", voice_profiles=[{
                "name": "yuki", "spk": {str(s1): 1.0, str(s2): 2.0},
                "prompt": str(prompt), "prompt_text": "こんにちは"}])
            eng = VoiceEngine(cfg)
            eng.reload()
            assert not list(refs.iterdir()), "启动和重载不应在 GUI 线程读写音频"
            eng.backup_profiles()
            assert len(list(refs.glob("*.ogg"))) == 3 and not eng._tts
            assert eng.load_voice() and eng._voice
            spk, prompt_local, text = eng._voice
            assert len(spk) == 2 and sorted(spk.values()) == [1.0, 2.0] and text == "こんにちは"
            shutil.rmtree(src)  # 原目录被整个删掉
            assert eng.load_voice(), "原文件删除后命名音色失效"
            assert eng._voice[0] == spk and eng._voice[1] == prompt_local
            assert all(Path(f).is_file() and Path(f).parent == refs for f in (*spk, prompt_local))

    @case("音色加载：未选择或缺少参考录音时使用本地示例音色")
    def _():
        from unittest.mock import patch
        with (isolated_voice_refs(), tempfile.TemporaryDirectory() as tmp,
              patch.object(tts_service, "FALLBACK_SPK", Path(tmp) / "speaker.wav"),
              patch.object(tts_service, "FALLBACK_PROMPT", Path(tmp) / "prompt.wav"),
              patch.object(tts_service, "FALLBACK_TEXT", Path(tmp) / "prompt.txt")):
            cfg = tts_cfg()
            eng = VoiceEngine(cfg)
            assert not eng.load_voice()
            tts_service.FALLBACK_SPK.touch()
            tts_service.FALLBACK_PROMPT.touch()
            assert eng.load_voice() and eng._voice[2] == ""
            tts_service.FALLBACK_TEXT.write_text("Hello", encoding="utf-8")
            assert eng.load_voice()
            spk, prompt, text = eng._voice
            assert spk == {str(tts_service.FALLBACK_SPK): 1.0}
            assert prompt == str(tts_service.FALLBACK_PROMPT) and text
            cfg.current_voice = "missing"
            cfg.voice_profiles = [{"name": "missing", "spk": {"missing.ogg": 1}, "prompt": "absent.wav"}]
            assert eng.load_voice() and eng._voice == (spk, prompt, text)

    @case("语音：模型目录不完整时明确报错，且不加载 gsv_tts（避免其联网下载）")
    def _():
        assert "gsv_tts" not in sys.modules, "本用例必须在真实加载 gsv_tts 之前执行"
        with isolated_voice_refs(), tempfile.TemporaryDirectory() as d:
            eng = VoiceEngine(tts_cfg(tts_models_dir=d))  # 回落到本地示例音色
            # 把 gsv_tts 的导入屏蔽掉：万一校验失效，也绝不能真的走到联网下载那一步
            sys.modules["gsv_tts"] = None
            try:
                try:
                    eng._ensure_engine()
                    msg = ""
                except RuntimeError as e:
                    msg = str(e)
            finally:
                del sys.modules["gsv_tts"]
            assert "语音模型不完整" in msg and "chinese-hubert-base" in msg, \
                f"应在校验阶段报错，实际: {msg!r}"

    @case("HTTP 客户端：连接失败时按就绪钩子的结果决定是否重试，服务恢复后重试成功")
    def _():
        from http.server import BaseHTTPRequestHandler, HTTPServer

        c = TranslateClient("http://127.0.0.1:1", "k", timeout=5)  # 本机 1 端口必然拒绝连接
        calls = []
        c.set_ready_hook(lambda: calls.append(1) or False)  # 服务救不回来：直接抛出
        try:
            c.translate("x")
            raise AssertionError("应抛出连接错误")
        except httpx.TransportError:
            pass
        assert calls == [1]
        c.set_ready_hook(lambda: calls.append(1) or True)  # 嘴上说恢复了、实际没有：只重试一次就抛出
        try:
            c.translate("x")
            raise AssertionError("重试仍失败时应抛出连接错误")
        except httpx.TransportError:
            pass
        assert len(calls) == 2, "应为：初次失败 → 钩子（声称已恢复）→ 重试仍失败 → 直接抛出"

        # 服务真的被钩子拉起来：重试应当拿到结果——这才区分得出"重试了"和"只是再抛一次"
        class Handler(BaseHTTPRequestHandler):
            hits = []

            def do_POST(self):
                Handler.hits.append(self.path)
                body = json.dumps({"mode": "dict", "input": "x", "output": "x的译文"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        port = free_local_port()
        server = {}

        def bring_up():
            server["srv"] = HTTPServer(("127.0.0.1", port), Handler)
            threading.Thread(target=server["srv"].serve_forever, daemon=True).start()
            return True

        try:
            c2 = TranslateClient(f"http://127.0.0.1:{port}", "k", timeout=5)
            c2.set_ready_hook(bring_up)
            assert c2.translate("x")["output"] == "x的译文", "服务被钩子拉起后，重试应成功"
            assert Handler.hits == ["/api/translate"], "服务启动后只应收到一次请求"
        finally:
            if server:
                server["srv"].shutdown()
                server["srv"].server_close()

    @case("全局热键（真实 RegisterHotKey）：注册、触发、换键、冲突、注销")
    def _():
        def registered(hk):
            return hk._thread is not None and hk.last_error is None

        hk = GlobalHotkey()
        assert hk.set_hotkey("ctrl+alt+shift+f24") is False, "未启用时不应注册"
        assert hk.set_enabled(True) and registered(hk)
        fired = []
        hk.triggered.connect(lambda: fired.append(1))
        # 直接向热键线程投递 WM_HOTKEY，等效于用户按下组合键，不需要真的按键
        win32_input.user32.PostThreadMessageW(hk._thread.ident, win32_input.WM_HOTKEY, hk._thread._hid, 0)
        assert wait_until(lambda: bool(fired), 3), "按下热键应触发信号"

        hk2 = GlobalHotkey()
        hk2.set_hotkey("ctrl+alt+shift+f24")
        assert hk2.set_enabled(True) is False and "注册失败" in (hk2.last_error or ""), "同一组合不应能注册两次"
        assert hk2._thread is None

        assert hk.set_hotkey("ctrl+alt+shift+f23") and registered(hk), "换键后应重新注册成功"
        assert hk2.set_enabled(True) and registered(hk2), "旧组合释放后应可被注册"

        hk3 = GlobalHotkey()
        hk3.set_hotkey("not a key")
        assert hk3.set_enabled(True) is False and "无法解析" in (hk3.last_error or "")

        for h in (hk, hk2, hk3):
            h.set_enabled(False)
        spin(100)
        leftovers = [t.name for t in threading.enumerate() if t.name.startswith("hotkey-")]
        assert not leftovers, f"热键线程未回收: {leftovers}"

    @case("全局热键（真实 RegisterHotKey）：应用默认的 F7 / F8 可以注册")
    def _():
        results = []
        for combo in ("f7", "f8"):
            hk = GlobalHotkey()
            hk.set_hotkey(combo)
            results.append(hk.set_enabled(True))
            hk.set_enabled(False)
        assert all(results), f"默认热键注册失败（被其他程序占用？）: {results}"

    @case("退出安全：任务未结束时退出应用，进程正常结束（不 abort）")
    def _():
        r = subprocess.run([sys.executable, "-X", "utf8", __file__, "--exit-probe"], cwd=APP_DIR,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
        out = r.stdout + r.stderr
        assert r.returncode == 0 and "QThread: Destroyed" not in out, f"退出码 {r.returncode}: {out[-300:]}"

    def kill_parent_and_check(use_job: bool) -> bool:
        """强杀夹具的主进程，返回它的子进程是否还活着。"""
        with tempfile.TemporaryDirectory() as d:
            info = Path(d) / "pids.json"
            args = [sys.executable, "-X", "utf8", __file__, "--job-harness", str(info)] + ([] if use_job else ["--no-job"])
            harness = subprocess.Popen(args, cwd=APP_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
            if not wait_until(info.is_file, 30):
                harness.kill()  # 夹具没就绪只可能是夹具或被测代码有问题，按失败处理而不是跳过
                raise AssertionError("子进程夹具 30 秒内没有写出 pids.json")
            pids = json.loads(info.read_text(encoding="utf-8"))
            time.sleep(0.5)
            # 只强杀夹具的真实解释器进程（不带 /T）：看它的子进程是跟着终止，还是成为孤儿
            subprocess.run(["taskkill", "/PID", str(pids["harness"]), "/F"], capture_output=True)
            time.sleep(1.5)
            alive = pid_alive(pids["child"])
            if alive:  # 清理对照组留下的进程树
                subprocess.run(["taskkill", "/PID", str(pids["child"]), "/T", "/F"], capture_output=True)
            harness.wait(timeout=15)
            return alive

    @case("子进程托管（对照组）：不放 Job 时强杀主进程，子进程成为孤儿")
    def _():
        alive = kill_parent_and_check(use_job=False)
        assert alive, "对照组的子进程本应存活；若系统会自动回收子进程，Job 托管就不是必需的"

    @case("子进程托管：放入 Job 后强杀主进程，子进程随之终止（enlibery 不留孤儿）")
    def _():
        assert kill_parent_and_check(use_job=True) is False, "主进程被强杀后子进程仍存活"


# ====================== 3. 后端单元测试 ======================
def backend_units(cfg: AppConfig):
    section("后端单元测试（配置的服务解释器）")
    script = ENLIBERY / "scripts" / "test_unit.py"

    @case("enlibery 后端单元测试")
    def _():
        r = subprocess.run([cfg.enlibery_python, "-X", "utf8", str(script)], cwd=ENLIBERY,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        failed = [ln for ln in r.stdout.splitlines() if ln.startswith("[FAIL]")]
        assert r.returncode == 0 and not failed, "; ".join(failed) or (r.stdout + r.stderr)[-300:]
        return r.stdout.strip().splitlines()[-1]


# ====================== 4. enlibery 集成 ======================
def integration(cfg: AppConfig):
    section("enlibery 集成（真实 HTTP）")
    base = cfg.server_url.rstrip("/")
    headers = {"X-API-Key": cfg.api_key}
    mgr = ServerManager(cfg)
    OWNED_SERVERS.append(mgr)
    t0 = time.time()
    ready = mgr.ensure_running(timeout_s=180)
    check("enlibery 服务就绪（未运行则按设置自动拉起）", ready, f"{time.time() - t0:.1f}s")
    if not ready:
        skip("其余集成用例", "服务未就绪")
        return None

    client = TranslateClient(cfg.server_url, cfg.api_key)

    @case("鉴权：健康检查免鉴权，其余端点缺 API Key 返回 401")
    def _():
        r = httpx.get(base + "/api/health", timeout=10)
        assert r.status_code == 200 and r.json()["status"] == "ok"
        assert httpx.post(base + "/api/translate", json={"text": "light"}, timeout=10).status_code == 401
        assert httpx.get(base + "/api/dict", params={"word": "light"}, timeout=10).status_code == 401

    @case("错误信息：API Key 不对时，界面能看到原因而不是一句 '401 Unauthorized'")
    def _():
        try:
            TranslateClient(cfg.server_url, "wrong-key").translate("light")
        except RuntimeError as e:
            assert "401" in str(e) and "X-API-Key" in str(e), e
        else:
            raise AssertionError("密钥错误时应抛出异常")

    @case("文本翻译：单词走词典（音标、词性、释义）")
    def _():
        r = client.translate("light")
        assert r["mode"] == "dict", r
        e = r["entries"][0]
        assert e["word"] == "light" and e["phonetic"] and e["translation"], e
        return f"/{e['phonetic']}/"

    @case("文本翻译：短语走模型")
    def _():
        r = client.translate("natural language processing", "model")
        assert r["mode"] == "model" and "自然语言处理" in r["output"], r

    @case("文本翻译：auto 模式分派，再次翻译命中缓存")
    def _():
        text = "natural language processing is a branch of artificial intelligence"
        r = client.translate(text)
        assert r["mode"] == "model" and r["output"].strip()
        assert client.translate(text) == r, "同一文本再次翻译应返回相同结果"

    @case("文本翻译：超长文本分块翻译，各块都译出")
    def _():
        out = client.translate("The quick brown fox jumps over the lazy dog near the river bank. " * 60, "model")["output"]
        assert "狐狸" in out and len(out) > 600, f"长度 {len(out)}: {out[:80]}"

    @case("文本翻译：空文本被拒绝（422）")
    def _():
        try:
            client.translate("")
        except httpx.HTTPStatusError as e:
            assert e.response.status_code == 422
        else:
            raise AssertionError("应抛出 422")

    @case("词典：直查命中，未收录词返回 404")
    def _():
        r = httpx.get(base + "/api/dict", params={"word": "translucent"}, headers=headers, timeout=10)
        assert r.status_code == 200 and r.json()["phonetic"], r.text[:120]
        r = httpx.get(base + "/api/dict", params={"word": "zzzzqqqqqq"}, headers=headers, timeout=10)
        assert r.status_code == 404

    @case("词典：前缀联想只返回该前缀开头的词")
    def _():
        words = client.dict_suggest("aardvar", 8)
        assert words and all(w.lower().startswith("aardvar") for w in words), words
        assert "aardvark" in words
        assert client.dict_suggest("qqqqzzzz") == []

    @case("模型状态：词典、翻译、语音识别均已就绪")
    def _():
        r = httpx.get(base + "/api/models/status", headers=headers, timeout=10).json()
        assert r["dict"]["ready"] and r["translator"]["ready"] and r["asr"]["ready"], r
        return f"翻译 {r['translator']['device']} / 识别 {r['asr']['device']}"

    @case("渐进翻译：流式片段返回译文，可重置会话")
    def _():
        url = base + "/api/translate/incremental"
        r = httpx.post(url, json={"text": "machine learning is", "session_id": "regress"}, headers=headers, timeout=120).json()
        assert r["translation"].strip() and r["reset"] is False, r
        assert httpx.post(url, json={"reset": True, "session_id": "regress"}, headers=headers, timeout=10).json()["reset"] is True

    @case("缓存清理：仅接受 POST")
    def _():
        assert httpx.post(base + "/api/cache/clear", headers=headers, timeout=10).status_code == 200
        assert httpx.get(base + "/api/cache/clear", headers=headers, timeout=10).status_code == 405

    @case("并发：8 线程同时翻译，全部成功且同文本结果一致")
    def _():
        texts = ["light", "natural language processing", "give up", "transparent",
                 "machine learning is a branch of artificial intelligence", "hello world"]
        out, errors = {}, []

        def run(i):
            try:
                for k in range(6):
                    t = texts[(i + k) % len(texts)]
                    out.setdefault(t, set()).add(client.translate(t)["output"])
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))

        threads = [threading.Thread(target=run, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, errors[:3]
        assert len(out) == len(texts) and all(len(v) == 1 for v in out.values()), "同文本应得到相同译文"

    @case("语音转写：分段 + 时间戳 + 逐句译文 + 全文译文")
    def _():
        r = client.transcribe(SAMPLE_AUDIO.name, SAMPLE_AUDIO.read_bytes(), "default", True)
        segs = r["segments"]
        assert segs and all(0 <= s["start"] < s["end"] and s["text"] and s["translation"] for s in segs), segs
        assert r["language"] == "en" and r["translation"].strip()
        return f"{len(segs)} 段, {segs[-1]['end']:.1f}s"

    if "--isolated" in ARGS:
        @case("翻译模型管理：独立检测、中文目录、热切换和恢复默认，保留推理设备与转写模型")
        def _():
            def status():
                return httpx.get(base + "/api/models/status", headers=headers, timeout=10).json()

            def save(dlg):
                dlg._save()
                assert wait_until(lambda: not dlg.models.busy, 260)
                assert dlg.result() == QDialog.DialogCode.Accepted, dlg.models.result.text()
                dlg.deleteLater()

            before = status()
            device = before["translator"]["device"]
            assert before["asr"]["loaded"]
            local = config_copy(cfg)
            dlg = sd.SettingsDialog(local, server_manager=mgr)
            page = dlg.models
            default = page.default
            with tempfile.TemporaryDirectory() as tmp:
                candidate = shutil.copytree(default, Path(tmp) / "英译中 测试")
                res = httpx.post(base + "/api/models/translation", headers=headers, timeout=10,
                                 json={"directory": str(candidate), "require_cuda": device == "cuda"})
                assert res.status_code == 403
                page.path.set_text(str(candidate))
                page.check.click()
                assert wait_until(lambda: not page.busy, 130)
                assert f"兼容 · {device.upper()}" in page.result.text(), page.result.text()
                assert local.translation_model_dir == cfg.translation_model_dir
                assert status()["translator"] == before["translator"]
                save(dlg)
                assert local.translation_model_dir == str(candidate)
                current = status()
                assert current["translator"]["model"] == candidate.name
                assert current["translator"]["device"] == device and current["asr"] == before["asr"]
                assert client.translate("We are ready.", "model")["output"].strip()
                restore = sd.SettingsDialog(local, server_manager=mgr)
                restore.models.restore.click()
                save(restore)
                final = status()
                assert final["translator"]["model"] == default.name
                assert final["translator"]["device"] == device and final["asr"] == before["asr"]
                return f"翻译 {device} / 识别 {final['asr']['device']}"

    @case("语音转写：不支持的格式、空文件、无法解码的内容都返回 400，且原因透传到错误信息")
    def _():
        cases = (("x.txt", b"abc", "unsupported audio type"),
                 ("a.wav", b"", "empty file"),
                 ("a.wav", b"\x00" * 4096, "无法处理该音频"))
        for name, data, expect in cases:
            try:
                client.transcribe(name, data)
            except RuntimeError as e:
                assert "400" in str(e) and expect in str(e), e
            else:
                raise AssertionError(f"{name!r} 应被拒绝")

    @case("并发：长音频转写进行期间，普通翻译不被阻塞")
    def _():
        name, payload = long_audio()
        t, done, errs = start_transcribe(client, name, payload, True)
        time.sleep(0.5)  # 等转写请求真正发出去、开始等结果，再发翻译；线程刚启动时两者会抢锁，结果不可复现
        # "是否构成并发"必须在发翻译之前判断：若翻译真被阻塞到转写结束，事后看线程一定已结束，
        # 那是被测的故障，不能当成前置条件不满足而跳过
        if not t.is_alive():
            t.join(timeout=300)
            assert done and not errs, f"转写请求没有成功: {errs[0]!r}" if errs else "转写请求没有成功"
            raise _Skip("转写在翻译发出前就已结束，未能构成并发场景")
        t0 = time.time()
        r = client.translate("light")
        took = time.time() - t0
        t.join(timeout=300)
        total = time.time() - t0 + 0.5
        assert done and not errs, f"转写请求没有成功: {errs[0]!r}" if errs else "转写请求没有成功"
        # 被阻塞的话，翻译要等到转写结束才返回：耗时接近整个转写时间
        assert r["mode"] == "dict" and took < max(1.0, total * 0.5), \
            f"翻译耗时 {took:.2f}s（转写共 {total:.2f}s）：被转写阻塞了"
        return f"{total:.1f}s 的转写进行中，翻译仅耗时 {took * 1000:.0f}ms"

    @case("并发：长音频转写期间服务保持响应（健康检查不被阻塞）")
    def _():
        name, payload = long_audio()
        t, done, errs = start_transcribe(client, name, payload, False)
        samples = []
        while t.is_alive() and len(samples) < 80:
            t0 = time.time()
            try:
                ok = httpx.get(base + "/api/health", timeout=2).status_code == 200
            except Exception:  # noqa: BLE001
                ok = False
            samples.append((ok, time.time() - t0))
            spin(250)
        t.join(timeout=300)
        assert done and not errs, f"转写请求没有成功: {errs[0]!r}" if errs else "转写请求没有成功"
        if len(samples) < 4:
            raise _Skip("转写结束得太快，未能构成并发场景")
        bad = [s for s in samples if not s[0] or s[1] > 1.0]
        assert not bad, f"转写期间 {len(bad)}/{len(samples)} 次健康检查失败或超过 1 秒: {bad[:3]}"
        return f"转写期间 {len(samples)} 次健康检查，最慢 {max(s[1] for s in samples) * 1000:.0f}ms"

    @case("服务停止：子进程被回收、端口释放，之后不再自动拉起")
    def _():
        mgr.stop()
        assert not mgr.health_ok(), "stop() 之后服务仍在响应"
        t0 = time.time()
        assert mgr.ensure_running() is False and mgr._proc is None, "stop() 之后不应再拉起"
        assert time.time() - t0 < 10
        OWNED_SERVERS.remove(mgr)

    @case("掉线自愈：服务不在时发起翻译，自动重新拉起并重试成功")
    def _():
        mgr2 = ServerManager(cfg)
        OWNED_SERVERS.append(mgr2)
        c = TranslateClient(cfg.server_url, cfg.api_key)
        c.set_ready_hook(mgr2.ensure_running)
        t0 = time.time()
        r = c.translate("light")
        assert r["mode"] == "dict" and mgr2.health_ok(), r
        return f"含重新启动共 {time.time() - t0:.1f}s"

    return client


# ====================== 5. OCR ======================
def ocr_tests():
    section("OCR")

    @case("OCR：文件路径输入与内存输入结果一致")
    def _():
        svc = OCRService()
        via_file = svc.ocr_file(str(OCR_PNG))
        via_mem = svc.ocr_image(QImage(str(OCR_PNG)))
        assert via_file and via_file == via_mem, (via_file, via_mem)
        return " / ".join(via_file)[:70]

    @case("OCR：识别出测试图中的英文，置信度阈值生效，引擎只创建一次")
    def _():
        svc = OCRService()
        assert any("EnglishOCR" in s for s in svc.ocr_file(str(OCR_PNG)))
        assert svc._ensure_engine() is svc._engine, "引擎应只创建一次"
        assert OCRService(min_score=1.01).ocr_file(str(OCR_PNG)) == [], "阈值高于 1 应滤掉全部结果"

    @case("OCR：无法读取的图片给出明确错误")
    def _():
        try:
            OCRService().ocr_file(str(APP_DIR / "no_such_image.png"))
        except RuntimeError as e:
            assert "识别失败" in str(e), e
        else:
            raise AssertionError("应抛出 RuntimeError")

    @case("QImage → 数组：通道序为 BGR，奇数宽度下行对齐正确，透明像素与 cv2 一致丢弃 alpha")
    def _():
        img = QImage(5, 2, QImage.Format.Format_RGB32)
        img.fill(0xFF102030)  # R=0x10 G=0x20 B=0x30
        arr = qimage_to_bgr(img)
        assert arr.shape == (2, 5, 3) and arr.dtype.name == "uint8" and arr.flags["C_CONTIGUOUS"]
        assert arr[1, 4].tolist() == [0x30, 0x20, 0x10], arr[1, 4].tolist()
        rgba = QImage(4, 4, QImage.Format.Format_ARGB32)
        rgba.fill(0x00000000)
        assert qimage_to_bgr(rgba).shape == (4, 4, 3)


# ====================== 6. 语音合成 ======================
class _FakeClip:
    """替换 gsv_tts 的 AudioClip：记录播放调用而不真正出声。"""
    played = []

    def __init__(self, audio_queue, audio, samplerate, audio_len_s, subtitles, text):
        self.audio_len_s = audio_len_s

    def play(self, volume=1.0):
        _FakeClip.played.append(self.audio_len_s)


def gsv_tts_module():
    """gsv_tts.TTS 模块对象。注意 `import gsv_tts.TTS as x` 拿到的是类：包的 __init__ 把名字 TTS 重新绑定成了类。"""
    return importlib.import_module("gsv_tts.TTS")


def tts_tests(cfg: AppConfig):
    section("语音合成（gsv_tts，不发声）")
    real = VoiceEngine(cfg)
    check("音色加载（真实配置）", real.load_voice() and real._voice is not None,
          f"命名音色 {cfg.current_voice}" if cfg.current_voice else "本地示例音色")
    if real._voice is None:
        skip("其余语音用例", "没有可用音色")
        return

    @case("语音：speak() 走完整流程（加载引擎 → 合成 → 入队播放），空文本直接返回 False")
    def _():
        gsv = gsv_tts_module()
        orig = gsv.AudioClip
        gsv.AudioClip = _FakeClip
        try:
            _FakeClip.played.clear()
            assert real.speak("") is False and not _FakeClip.played
            assert real.speak("  Hello, this is a regression check.  ") is True
        finally:
            gsv.AudioClip = orig
        assert _FakeClip.played, "合成结果应交给播放队列"
        return f"音频 {_FakeClip.played[0]:.1f}s"

    @case("语音：合成进行中调用 reload() 不阻塞界面线程，引擎随后重建")
    def _():
        gsv = gsv_tts_module()
        orig = gsv.AudioClip
        gsv.AudioClip = _FakeClip
        results = []
        try:
            t = threading.Thread(target=lambda: results.append(real.speak(
                "A slightly longer sentence so that synthesis takes a moment to finish on the gpu.")))
            t.start()
            in_flight = t.is_alive()
            t0 = time.time()
            real.reload()
            blocked = time.time() - t0
            t.join(timeout=180)
            before = real._tts
            assert real.speak("After reload.") is True
        finally:
            gsv.AudioClip = orig
        assert results == [True]
        if not in_flight:
            raise _Skip("合成瞬间完成，未能构成并发场景")
        assert blocked < 1.0, f"reload() 阻塞了 {blocked:.2f}s"
        assert before is not None and real._tts is not before, "reload() 之后引擎应被重建"
        return f"合成期间 reload() 仅耗时 {blocked * 1000:.0f}ms"

    @case("语音：真实合成（加载模型并推理出有效音频）")
    def _():
        t0 = time.time()
        tts, (spk, prompt, ptext) = real._ensure_engine()
        load_s = time.time() - t0
        t0 = time.time()
        clip = tts.infer(spk_audio_path=spk, prompt_audio_path=prompt, prompt_audio_text=ptext,
                         text="This is a regression test of the speech engine.",
                         text_language="en", prompt_language="auto",
                         gpt_model=real._gpt_key, sovits_model=real._sovits_key)
        infer_s = time.time() - t0
        assert clip.audio_len_s > 0.5 and len(clip.audio_data) > 0, clip.audio_len_s
        with tempfile.TemporaryDirectory() as d:
            wav = Path(d) / "out.wav"
            clip.save(str(wav))
            assert wav.stat().st_size > 1000, "应为有效的 WAV 文件"
        return f"加载 {load_s:.1f}s，合成 {infer_s:.1f}s → {clip.audio_len_s:.1f}s 音频"

    real._tts = None  # 释放显存


# ====================== 7. 界面（离屏） ======================
def ui_tests(real_cfg: AppConfig, client: TranslateClient):
    section("界面（Qt 离屏平台）")
    cfg = config_copy(real_cfg)  # 界面会写配置（开关、设置保存）：用内存副本，不动注册表

    @case("设置对话框：非法热键被拦截且不写配置；合法设置保存成功且不改变任何配置项")
    def _():
        before = config_props(cfg)
        dlg = sd.SettingsDialog(cfg)
        orig_box = sd.QMessageBox
        sd.QMessageBox = _FakeMsgBox
        try:
            _FakeMsgBox.warnings.clear()
            dlg._hotkey.setText("bad key")
            dlg._save()
            assert _FakeMsgBox.warnings and "朗读热键" in _FakeMsgBox.warnings[-1][1], _FakeMsgBox.warnings
            assert config_props(cfg) == before and dlg.result() != QDialog.DialogCode.Accepted, "不应写入配置"

            _FakeMsgBox.warnings.clear()
            dlg._cap_hotkey.setText("ctrl+shift+")  # 截图热键单独校验
            dlg._save()
            assert _FakeMsgBox.warnings and "截图热键" in _FakeMsgBox.warnings[-1][1]

            applied = []
            dlg.applied.connect(lambda: applied.append(1))
            dlg._hotkey.setText(before["tts_hotkey"])
            dlg._cap_hotkey.setText(before["capture_hotkey"])
            dlg._save()
        finally:
            sd.QMessageBox = orig_box
        assert applied and dlg.result() == QDialog.DialogCode.Accepted, "合法设置应保存成功"
        after = config_props(cfg)
        changed = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
        assert not changed, f"保存未改动的设置不应改变任何配置项: {changed}"

    @case("音色编辑：编辑时改名为已有音色被拦截，新建重名被拦截，合法改名通过")
    def _():
        audio = str(SAMPLE_AUDIO)
        prof_cfg = types.SimpleNamespace(
            voice_profiles=[{"name": "A", "spk": {audio: 1.0}, "prompt": audio, "prompt_text": "ta"},
                            {"name": "B", "spk": {audio: 1.0}, "prompt": audio, "prompt_text": "tb"}],
            current_voice="A")

        def try_save(dlg, name):
            dlg._name.setText(name)
            dlg._try_save()
            return dlg.profile, dlg._warn.text()

        edit = VoiceEditorDialog(prof_cfg, profile_name="A")
        assert edit._table.rowCount() == 1 and edit._prompt_text.toPlainText() == "ta", "编辑模式应回填原内容"
        prof, warn = try_save(edit, "B")
        assert prof is None and "同名" in warn, (prof, warn)
        prof, _ = try_save(edit, "A")
        assert prof and prof["name"] == "A", "保留原名应可保存"
        prof, _ = try_save(edit, "A2")
        assert prof and prof["name"] == "A2", "改成未占用的名字应可保存"

        new = VoiceEditorDialog(prof_cfg)
        new._add_row(audio)
        new._prompt_pick.set_text(audio)
        new._prompt_text.setPlainText("text")
        prof, warn = try_save(new, "B")
        assert prof is None and "同名" in warn, (prof, warn)

    @case("截图结果窗：显示英/中两行与提示信息")
    def _():
        rw = ResultWindow(cfg, StubVoice())
        rw.show_result("hello", "你好")
        assert rw._en_label.text() == "hello" and rw._zh_label.text() == "你好"
        rw.show_info("未识别到英文文本")
        assert rw._en_label.text() == "" and rw._zh_label.text() == "未识别到英文文本"
        rw.deleteLater()

    @case("截图框选层：公开的 screen 属性指向构造时传入的屏幕")
    def _():
        screen = QApplication.primaryScreen()
        ov = CaptureOverlay(screen)
        assert ov.screen is screen
        ov.close()  # WA_DeleteOnClose：之后不再触碰该对象

    clipboard = FakeClipboard()
    win = MainWindow(cfg, client, OCRService(), StubVoice(),
                     SelectionWatcher(clipboard, lambda: False), GlobalHotkey(), clipboard=clipboard)
    win.set_selection(False)
    win.show()

    @case("文本翻译页：输入 → 翻译 → 显示模式/原文/译文")
    def _():
        win.text_page.source.setPlainText("natural language processing")
        win.text_page.mode.setCurrentIndex(2)  # 模型
        win.text_page.translate()
        assert wait_until(lambda: win.text_page.result.copy_button.isEnabled(), 60), "翻译未完成"
        out = win.text_page.result.body.toPlainText()
        assert "模型" in win.text_page.result.title.text() and "自然语言处理" in out, out[:120]

    @case("图片翻译页：内存流水线识别 + 翻译，显示预览，不产生临时文件")
    def _():
        tmp_dir = Path(tempfile.gettempdir())
        before = set(tmp_dir.glob("tmp*.png"))
        win.tabs.setCurrentIndex(0)
        win.open_file(str(OCR_PNG))
        assert win.tabs.currentIndex() == 1, "应自动切到图片页"
        assert wait_until(lambda: not win.image_page.busy, 90), "图片翻译未结束"
        out = win.image_page.result.body.toPlainText()
        ocr, _, translation = out.partition("【中文翻译】")
        assert "EnglishOCR Test 2026" in ocr and translation.strip(), out[:200]
        pix = win.image_page.preview.pixmap()
        assert pix is not None and not pix.isNull(), "应显示预览图"
        assert set(tmp_dir.glob("tmp*.png")) - before == set(), "不应产生临时图片文件"

    @case("图片翻译页：无法读取的文件给出提示，不卡死")
    def _():
        win.open_file(str(APP_DIR / "no_such_image.png"))
        assert wait_until(lambda: not win.image_page.busy, 5)
        assert "无法读取图片" in win.image_page.result.body.toPlainText() and not win.image_page.busy

    @case("图片翻译页：剪贴板没有图片时给出明确提示")
    def _():
        win.image_page.read_clipboard()
        assert "剪贴板" in win.image_page.result.body.toPlainText() and not win.image_page.busy

    @case("截图翻译：框选区域 → 抓屏 → OCR 翻译 → 结果窗；抓屏失败时给出提示")
    def _():
        class Screen:
            def __init__(self, pix):
                self.pix, self.args = pix, None

            def grabWindow(self, wid, x, y, w, h):
                self.args = (wid, x, y, w, h)
                return self.pix

        screen = Screen(QPixmap(str(OCR_PNG)))
        win._grab_and_process(screen, QRect(10, 20, 300, 100))
        assert screen.args == (0, 10, 20, 300, 100), "应把框选区域原样传给 grabWindow"
        assert wait_until(lambda: not win._capture_busy, 90), "截图翻译未结束"
        rw = win._result_win
        assert rw is not None and "EnglishOCR Test 2026" in rw._en_label.text()
        assert rw._zh_label.text().strip(), "应显示中文译文"

        win._grab_and_process(Screen(QPixmap()), QRect(0, 0, 100, 100))
        assert not win._capture_busy and "截屏失败" in rw._zh_label.text()

    @case("划词翻译：译文在浮窗弹出；过期代际的结果（含取消选中后才返回的）不再弹出")
    def _():
        center = QRect(QApplication.primaryScreen().availableGeometry().center(),
                       QApplication.primaryScreen().availableGeometry().center())
        win._sel_gen = 5
        win._on_selection_captured("hello world", center, 5)
        assert wait_until(lambda: win._overlay is not None and win._overlay.isVisible(), 30), "浮窗未弹出"
        assert "hello world" in win._overlay._label.text(), win._overlay._label.text()

        win._on_selection_captured("ignored stale", center, 4)  # 上一次划词的迟到结果
        spin(800)
        assert "ignored stale" not in win._overlay._label.text(), "过期代际的结果不应显示"

        orig = client.translate

        def slow(text, mode="auto"):
            time.sleep(1.5)
            return orig(text, mode)

        client.translate = slow
        try:
            win._sel_gen = 6
            win._on_selection_captured("stale example", center, 6)
            win._dismiss_overlay(7)  # 用户立刻点击了别处（取消选中）
            assert wait_until(lambda: not win._overlay.isVisible(), 5), "取消选中后浮窗应消失"
            spin(2500)  # 等慢翻译返回
            assert not win._overlay.isVisible(), "已取消选中的划词不应再弹出译文"
        finally:
            client.translate = orig

    @case("划词浮窗：长文本按屏幕宽度换行；之后换成短文本恢复单行；首次显示也按样式表字号量宽")
    def _():
        def no_clipping(label):
            """文本在当前宽度下需要的高度不超过定下的高度（否则多出来的行会被裁掉）。"""
            return label.heightForWidth(label.width()) <= label.height()

        screen = QApplication.primaryScreen().availableGeometry()
        center = QRect(screen.center(), screen.center())
        ov = OverlayWindow()
        ov.show_result("word " * 16, "译" * 140, center)
        assert ov.width() <= screen.width() - 8 + 1, f"浮窗宽 {ov.width()}，屏幕宽 {screen.width()}"
        tall = ov._label.height()
        assert tall > ov._label.fontMetrics().height() * 2 and no_clipping(ov._label), "长文本应换成多行且完整显示"

        # 同一个浮窗先长后短：上一次定下的尺寸不能影响这一次的测量
        ov.show_result("hi", "你好", center)
        line_h = ov._label.fontMetrics().height()
        assert ov.width() < 240 and ov._label.height() <= line_h + 12 and no_clipping(ov._label), \
            f"短文本应是单行：{ov.width()}x{ov._label.height()}（行高 {line_h}）"
        ov.deleteLater()

        # 浮窗第一次弹出时样式表还没解析：若先量宽后解析，会按默认字号量窄，
        # 显示时文字折成两行而第二行被裁掉——固定的高度看不出来，要问"实际需要多高"
        fresh = OverlayWindow()
        fresh.show_result("This sentence is long enough to expose a bad fit.", "译文", center)
        line_h = fresh._label.fontMetrics().height()
        assert fresh._label.height() <= line_h + 12 and no_clipping(fresh._label), \
            f"单行文本被折成了多行：标签高 {fresh._label.height()}，行高 {line_h}，实际需要 {fresh._label.heightForWidth(fresh._label.width())}"
        fresh.deleteLater()

    @case("语音转写页：显示分段与全文译文；转写期间重复触发被拒绝")
    def _():
        orig = client.transcribe
        gate = threading.Event()

        def slow(filename, data, quality="default", translate=True):
            gate.wait(60)
            return orig(filename, data, quality, translate)

        client.transcribe = slow
        try:
            win.open_file(str(SAMPLE_AUDIO))
            win.open_file(str(SAMPLE_AUDIO))
            msg = win.statusBar().currentMessage()
            gate.set()
            assert wait_until(lambda: not win.audio_page.busy, 180), "转写未结束"
        finally:
            client.transcribe = orig
        assert "正在转写" in msg, f"重复触发应被拒绝，实际提示: {msg}"
        out = win.audio_page.result.body.toPlainText()
        assert "英语" in win.audio_page.result.title.text() and "【全文译文】" in out, out[:120]

    @case("开关：语音朗读关闭着启动、之后在界面打开时，热键按配置注册；关闭即注销；划词开关同步到复选框与托盘菜单")
    def _():
        hk = win.hotkey
        win.set_voice(False)  # 不依赖真实配置：从「关闭」开始
        assert hk._thread is None and not cfg.voice_enabled
        cfg.tts_hotkey = "ctrl+alt+shift+f22"  # 冷门组合，避免与本机已占用的热键冲突
        # 不预先 set_hotkey：走的是用户在界面里打开开关的真实路径，组合键只能来自配置
        win.set_voice(True)
        assert cfg.voice_enabled and hk._thread is not None, hk.last_error or "应已注册"
        assert hk._combo == "ctrl+alt+shift+f22", "应按配置里的组合键注册"
        win.set_voice(False)
        assert not cfg.voice_enabled and hk._thread is None
        win.set_selection(False)
        assert not cfg.selection_enabled and not win._tray_sel.isChecked() and not win._sel_check.isChecked()

    win.shutdown()
    win.close()
    win.deleteLater()
    spin(200)


# ====================== 8. 子进程托管联调 ======================
def orphan_wiring_test(cfg: AppConfig):
    """前面验证的是 Job 机制本身；这里验证 ServerManager 真的把 enlibery 放进了 Job。"""
    section("子进程托管联调（真实拉起 enlibery）")
    cleanup()  # 同一时间只能有一个 enlibery 监听端口：先让本脚本拉起的服务退出

    @case("子进程托管联调：经 ServerManager 真实拉起的 enlibery，在桌面进程被强杀后随之终止")
    def _():
        with tempfile.TemporaryDirectory() as d:
            info = Path(d) / "pids.json"
            args = [sys.executable, "-X", "utf8", __file__, "--mgr-harness", str(info)]
            if "--isolated" in ARGS:
                args.append(cfg.server_url)
            harness = subprocess.Popen(
                args, cwd=APP_DIR,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                if not wait_until(info.is_file, 200):
                    raise AssertionError("联调夹具 200 秒内没有写出 pids.json")
                pids = json.loads(info.read_text(encoding="utf-8"))
                # 拉不起服务正是本用例要抓的故障之一，不能当成前置条件不满足而跳过
                assert pids.get("child"), "夹具没能通过 ServerManager 拉起 enlibery" + enlibery_log_tail()
                time.sleep(1.0)
                # 只强杀"桌面进程"的真实解释器（不带 /T），看 enlibery 是跟着终止还是成为孤儿
                subprocess.run(["taskkill", "/PID", str(pids["harness"]), "/F"], capture_output=True)
                time.sleep(2.0)
                alive = pid_alive(pids["child"])
                try:
                    still_serving = httpx.get(cfg.server_url.rstrip("/") + "/api/health", timeout=5).status_code == 200
                except Exception:  # noqa: BLE001
                    still_serving = False
                if alive:  # 测试失败时清理留下的进程树
                    subprocess.run(["taskkill", "/PID", str(pids["child"]), "/T", "/F"], capture_output=True)
                harness.wait(timeout=15)
                assert not alive, "桌面进程被强杀后 enlibery 仍在运行"
                assert not still_serving, "enlibery 仍在提供服务"
            finally:
                if harness.poll() is None:
                    harness.kill()


# ====================== 汇总 ======================
def cleanup():
    for m in OWNED_SERVERS:
        m.stop()
    OWNED_SERVERS.clear()


def summary() -> int:
    passed = sum(1 for s, _, _ in RESULTS if s == "PASS")
    failed = [(n, d) for s, n, d in RESULTS if s == "FAIL"]
    skipped = sum(1 for s, _, _ in RESULTS if s == "SKIP")
    print(f"\n=== 回归检验汇总：{passed} 通过 / {len(failed)} 失败 / {skipped} 跳过（共 {len(RESULTS)} 项） ===")
    for n, d in failed:
        print(f"  FAIL  {n}  —  {d}")
    return 1 if failed else 0


def main() -> int:
    t0 = time.time()
    if "--no-server" in ARGS and "--no-tts" in ARGS:
        real_cfg = AppConfig()
        real_cfg._qs = FakeSettings()
    else:
        real_cfg = config_copy(AppConfig())
    static_checks()
    desktop_units()
    backend_units(real_cfg)
    client = None
    if "--no-server" not in ARGS:
        if "--isolated" in ARGS:
            real_cfg.server_url = f"http://127.0.0.1:{free_local_port()}"
            real_cfg.enlibery_auto_start = True
            real_cfg.api_key = os.environ.get("LIBRARY_API_KEY", DEFAULT_API_KEY)
            print(f"隔离回归使用独立后端 {real_cfg.server_url}", flush=True)
        client = integration(real_cfg)
    else:
        skip("enlibery 集成、界面集成与子进程托管联调", "--no-server")
    ocr_tests()
    if "--no-tts" in ARGS:
        skip("语音：真实音色、加载引擎、合成与重载", "--no-tts")
    else:
        with isolated_voice_refs() as refs:
            original = APP_DIR / "voice_refs"
            if original.is_dir():
                shutil.copytree(original, refs, dirs_exist_ok=True)
            tts_tests(config_copy(real_cfg))
    if client is not None:
        ui_tests(real_cfg, client)
        orphan_wiring_test(real_cfg)
    cleanup()
    code = summary()
    print(f"耗时 {time.time() - t0:.0f}s")
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        cleanup()
