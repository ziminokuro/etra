"""etra - 入口。

集成本工作区三个后端：
- services/backend（FastAPI 翻译 / 语音转写 / 词典）
- packages/ocr（图片英文识别）
- GSV-TTS-Lite（语音朗读，模型位于 tts/）
"""
import faulthandler
import logging
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from config import AppConfig
from services.ocr_service import OCRService
from services.selection_hook import GlobalHotkey, SelectionWatcher
from services.server_manager import ServerManager
from services.translate_client import TranslateClient
from services.tts_service import VoiceEngine
from services.worker import run_task
from ui.main_window import MainWindow
from ui.theme import BRAND, brand_icon

LOG_DIR = Path(__file__).resolve().parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

SERVER_CHECK_MS = 30_000  # enlibery 健康检查周期：崩溃后最迟这么多时间自动重新拉起


def _install_crash_logging():
    """崩溃与未捕获异常落盘，便于排查。"""
    faulthandler.enable(file=open(LOG_DIR / "faulthandler.log", "a", encoding="utf-8"))

    def _excepthook(tp, val, tb):
        logging.getLogger("app").critical(
            "未捕获异常\n%s", "".join(traceback.format_exception(tp, val, tb))
        )

    sys.excepthook = _excepthook


def main():
    _install_crash_logging()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(LOG_DIR / "app.log", encoding="utf-8"),
        ],
    )
    # 周期健康检查会让 httpx 每次都打一行 INFO，淹没真正有用的日志
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if sys.platform == "win32":
        from ui.windows_taskbar import set_process_id, set_window_identity

        set_process_id()
    app = QApplication(sys.argv)
    app.setApplicationName(BRAND)
    app.setApplicationDisplayName(BRAND)
    if hasattr(app.styleHints(), "setColorScheme"):
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setWindowIcon(brand_icon())
    app.setQuitOnLastWindowClosed(False)

    cfg = AppConfig()
    client = TranslateClient(cfg.server_url, cfg.api_key)
    ocr = OCRService(cfg.ocr_min_score, cfg.ocr_use_cuda)
    voice = VoiceEngine(cfg)
    mgr = ServerManager(cfg)
    # 请求遇到连接失败时，先让 ServerManager 把服务拉起来再重试一次：
    # 启动后的头几十秒、以及服务崩溃后的首个请求都不再直接报错
    client.set_ready_hook(mgr.ensure_running)

    watcher = SelectionWatcher(
        app.clipboard(),
        lambda: app.activeWindow() is not None,
    )
    hotkey = GlobalHotkey()
    capture_hotkey = GlobalHotkey()
    win = MainWindow(cfg, client, ocr, voice, watcher, hotkey, server_manager=mgr)
    if sys.platform == "win32":
        set_window_identity(win.winId())
        app.aboutToQuit.connect(lambda: set_window_identity(win.winId(), clear=True))
    win.show()

    if cfg.voice_profiles:
        win.backup_profiles()
    win.set_selection(cfg.selection_enabled)
    # 这里只设开关、连接信号；注册统一交给下面的 refresh_hotkeys，启动时每个热键只注册一次
    hotkey.set_enabled(cfg.voice_enabled)
    hotkey.triggered.connect(win.speak_selection)
    capture_hotkey.set_enabled(True)
    capture_hotkey.triggered.connect(win.start_capture)

    def refresh_hotkeys() -> str | None:
        """按当前设置重新注册两个热键，返回失败提示（全部成功返回 None）。"""
        errs = []
        for name, binding, combo in (("截图", capture_hotkey, cfg.capture_hotkey),
                                     ("朗读", hotkey, cfg.tts_hotkey if cfg.voice_enabled else "")):
            if not binding.set_hotkey(combo) and combo:
                errs.append(f"{name}热键 {combo}：{binding.last_error}")
        return "；".join(errs) or None

    win.post_settings_hook = refresh_hotkeys
    err = refresh_hotkeys()
    if err:
        win.notify("热键注册失败", f"热键注册失败：{err}")

    # 单次定时器在探测结束后重新计时，慢请求和异常都不会让监控并发或永久停摆。
    monitor = QTimer(win)
    monitor.setSingleShot(True)
    monitor.setInterval(SERVER_CHECK_MS)
    checking = False

    def check_server():
        nonlocal checking
        if checking:
            return
        checking = True
        monitor.stop()
        target = cfg.server_url

        def done(ok):
            nonlocal checking
            checking = False
            if cfg.server_url != target:
                check_server()
                return
            win.set_server_status("已连接" if ok else "不可用（请检查设置）")
            monitor.start()

        run_task(win, mgr.ensure_running, done, lambda _error: done(False))

    def reconnect():
        win.set_server_status("连接中…")
        check_server()

    monitor.timeout.connect(check_server)
    win.server_changed.connect(reconnect)
    reconnect()

    def on_quit():
        monitor.stop()
        watcher.set_enabled(False)
        hotkey.set_enabled(False)
        capture_hotkey.set_enabled(False)
        mgr.stop()
        win.shutdown()

    app.aboutToQuit.connect(on_quit)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
