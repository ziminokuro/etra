"""主窗口：文本 / 图片 / 语音 三个功能区 + 划词翻译 + 语音朗读 + 截图翻译 + 托盘。"""
import logging
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QRect, QSignalBlocker, QSize, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu,
    QPushButton, QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget,
)

from services.media import translate_image
from services.selection_hook import capture_selected_text
from services.worker import LatestRequest, run_task, wait_for_tasks
from ui.capture_overlay import CaptureOverlay
from ui.overlay import OverlayWindow
from ui.pages import AudioPage, ImagePage, TextPage
from ui.result_window import ResultWindow
from ui.theme import BRAND, STYLE, Switch, brand_icon, icon
from ui.widgets import AUDIO_EXTS, IMAGE_EXTS, rule

log = logging.getLogger("app.ui")


class MainWindow(QMainWindow):
    server_changed = Signal()

    def __init__(self, cfg, client, ocr, voice, watcher, hotkey, parent=None, *, clipboard=None, server_manager=None):
        super().__init__(parent)
        self.cfg = cfg
        self.client = client
        self.server_manager = server_manager
        self.ocr = ocr
        self.voice = voice
        self.watcher = watcher
        self.hotkey = hotkey
        self._clipboard = clipboard if clipboard is not None else QApplication.clipboard()
        self._selection_query = LatestRequest(self)
        self._overlay = None
        self._capture_busy = False
        self._capture_overlay = None
        self._result_win = None
        self._tray_hint = None
        self._sel_gen = 0                     # 划词代际号：只显示与之匹配的划词结果
        self.post_settings_hook = None        # main.py 注入：设置保存后重新注册热键，返回失败提示或 None

        self.setWindowTitle(BRAND)
        self.setMinimumSize(620, 460)
        self.resize(964, 596)
        self.setStyleSheet(STYLE)
        self.setAcceptDrops(True)

        self._build_ui()
        self._build_tray()

        self.watcher.selection_captured.connect(self._on_selection_captured)
        self.watcher.dismissed.connect(self._dismiss_overlay)
        self.voice.status_changed.connect(self._voice_status)

    # ---------- UI ----------
    def _build_ui(self):
        central = QWidget(self)
        central.setObjectName("canvas")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("header")
        header = QHBoxLayout(bar)
        header.setContentsMargins(24, 13, 24, 13)
        header.setSpacing(7)
        logo = QLabel()
        logo.setPixmap(brand_icon().pixmap(QSize(42, 42), self.devicePixelRatioF()))
        title = QLabel(BRAND)
        title.setObjectName("brand")
        header.addWidget(logo)
        header.addWidget(title)
        header.addStretch()
        self._sel_check = Switch("划词翻译")
        self._sel_check.setChecked(self.cfg.selection_enabled)
        self._sel_check.toggled.connect(self.set_selection)
        self._voice_check = Switch("语音朗读")
        self._voice_check.setChecked(self.cfg.voice_enabled)
        self._voice_check.toggled.connect(self.set_voice)
        settings = QPushButton(icon("settings"), "")
        settings.setObjectName("tool")
        settings.setIconSize(QSize(21, 21))
        settings.setToolTip("设置")
        settings.setAccessibleName("设置")
        settings.clicked.connect(self._open_settings)
        header.addWidget(self._sel_check)
        header.addSpacing(16)
        header.addWidget(self._voice_check)
        header.addSpacing(13)
        header.addWidget(rule(vertical=True))
        header.addSpacing(4)
        header.addWidget(settings)
        root.addWidget(bar)

        workspace = QVBoxLayout()
        workspace.setContentsMargins(24, 16, 24, 6)
        self.tabs = QTabWidget(central)
        self.tabs.setDocumentMode(True)
        self.tabs.setIconSize(QSize(19, 19))
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setCursor(Qt.CursorShape.PointingHandCursor)
        workspace.addWidget(self.tabs)
        root.addLayout(workspace, 1)
        self.text_page = TextPage(self.client, self._read_source)
        self.image_page = ImagePage(self.ocr, self.client, self.status, self._clipboard)
        self.audio_page = AudioPage(self.client, self.status)
        self.tabs.addTab(self.text_page, icon("text"), " 文本翻译")
        self.tabs.addTab(self.image_page, icon("image"), " 图片翻译")
        self.tabs.addTab(self.audio_page, icon("audio"), " 语音转写")
        self._capture_button = QPushButton(icon("capture"), "")
        self._capture_button.clicked.connect(self.start_capture)
        self._update_capture_button()
        self.tabs.setCornerWidget(self._capture_button)
        self._ocr_requested = False
        self.tabs.currentChanged.connect(self._prepare_image_tab)
        for button in central.findChildren(QPushButton):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCentralWidget(central)
        self.text_page.source.setFocus()

        self._server_label = QLabel()
        self._server_label.setContentsMargins(0, 4, 24, 10)
        self._server_label.setTextFormat(Qt.TextFormat.PlainText)
        self._shortcuts = QLabel("Enter  翻译      Shift + Enter  换行")
        self._shortcuts.setContentsMargins(22, 4, 0, 10)
        self.tabs.currentChanged.connect(lambda index: self._shortcuts.setVisible(index == 0))
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().addWidget(self._shortcuts, 1)
        self.statusBar().addPermanentWidget(self._server_label)

    def _read_source(self, text):
        if self.cfg.voice_enabled:
            self._speak_text(text)
        else:
            self.status("请先开启右上方的语音朗读")

    def _update_capture_button(self):
        key = self.cfg.capture_hotkey.upper()
        self._capture_button.setToolTip("框选屏幕区域识别翻译" + (f"（{key}）" if key else ""))
        self._capture_button.setText(" 截图翻译" + (f"   {key}" if 0 < len(key) <= 4 else ""))

    def _build_tray(self):
        icon = brand_icon()
        self.setWindowIcon(icon)
        self._tray = QSystemTrayIcon(icon, self)
        self._tray.setToolTip(BRAND)
        menu = QMenu(self)
        show_act = QAction("显示主窗口", menu)
        show_act.triggered.connect(self._show_window)
        menu.addAction(show_act)
        menu.addSeparator()
        self._tray_sel = QAction("划词翻译", menu)
        self._tray_sel.setCheckable(True)
        self._tray_sel.setChecked(self.cfg.selection_enabled)
        self._tray_sel.toggled.connect(self.set_selection)
        menu.addAction(self._tray_sel)
        self._tray_voice = QAction("语音朗读", menu)
        self._tray_voice.setCheckable(True)
        self._tray_voice.setChecked(self.cfg.voice_enabled)
        self._tray_voice.toggled.connect(self.set_voice)
        menu.addAction(self._tray_voice)
        speak_act = QAction("朗读选中文本", menu)
        speak_act.triggered.connect(self.speak_selection)
        menu.addAction(speak_act)
        capture_act = QAction("截图翻译", menu)
        capture_act.triggered.connect(self.start_capture)
        menu.addAction(capture_act)
        menu.addSeparator()
        settings_act = QAction("设置", menu)
        settings_act.triggered.connect(self._open_settings)
        menu.addAction(settings_act)
        quit_act = QAction("退出", menu)
        # 避免 quit 关闭可见主窗口时被“关闭到托盘”的 closeEvent 拦截。
        quit_act.triggered.connect(self.hide)
        quit_act.triggered.connect(QApplication.instance().quit)
        menu.addAction(quit_act)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

    # ---------- 状态 ----------
    def status(self, msg: str, ms: int = 6000):
        self.statusBar().showMessage(msg, ms)

    def notify(self, title: str, msg: str):
        """需要用户注意的问题：托盘气泡 + 较长时间的状态栏消息。

        主窗口隐藏时仍能看到错误。"""
        if self._tray.isVisible() and QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.showMessage(title, msg, QSystemTrayIcon.MessageIcon.Warning, 8000)
        self.status(msg, 15000)

    def set_server_status(self, msg: str):
        color = {"已连接": "#138368", "连接中…": "#697995"}.get(msg, "#b24444")
        self._server_label.setStyleSheet(f"color: {color}")
        self._server_label.setText(f"●  翻译服务{msg}")

    def _voice_status(self, msg: str):
        self.status(f"语音: {msg}")

    # ---------- 开关 ----------
    def set_selection(self, on: bool):
        unavailable = False
        if on:
            if not self.watcher.set_enabled(True):  # pynput 未安装时开启失败
                on, unavailable = False, True
        else:
            self.watcher.set_enabled(False)
        self.cfg.selection_enabled = on
        for cb in (self._sel_check, self._tray_sel):
            if cb.isChecked() != on:
                with QSignalBlocker(cb):
                    cb.setChecked(on)
        if unavailable:
            self.status("划词翻译不可用：未安装 pynput（pip install pynput）")
        else:
            self.status("划词翻译已开启" if on else "划词翻译已关闭")

    def set_voice(self, on: bool):
        self.cfg.voice_enabled = on
        if on:
            # 朗读开关可能是关闭着启动的，之后才在这里打开，所以组合键不能指望启动时已经设置过。
            # 先关再设组合键：未启用时 set_hotkey 只记录、不注册，最后由 set_enable 注册这一次
            self.hotkey.set_enabled(False)
            self.hotkey.set_hotkey(self.cfg.tts_hotkey)
        self.hotkey.set_enabled(on)
        for cb in (self._voice_check, self._tray_voice):
            if cb.isChecked() != on:
                with QSignalBlocker(cb):
                    cb.setChecked(on)
        if not on:
            self.status("语音朗读已关闭")
        elif self.hotkey.last_error:
            self.status(f"语音朗读已开启，但热键 {self.cfg.tts_hotkey} 注册失败：{self.hotkey.last_error}")
        elif self.cfg.tts_hotkey:
            self.status(f"语音朗读已开启（热键 {self.cfg.tts_hotkey}）")
        else:
            self.status("语音朗读已开启")

    def _open_settings(self):
        from ui.settings_dialog import SettingsDialog

        dlg = SettingsDialog(self.cfg, self, server_manager=self.server_manager)
        dlg.applied.connect(self._on_settings_applied)
        # 音色管理独立保存，外层对话框取消也要更新音频副本和当前音色。
        dlg.profiles_changed.connect(self.backup_profiles)
        dlg.voice_changed.connect(self.voice.reload)
        dlg.server_changed.connect(self.server_changed)
        dlg.exec()
        dlg.deleteLater()

    def backup_profiles(self):
        run_task(self, self.voice.backup_profiles, failed=lambda e: self.status(f"备份参考音频失败：{e}"))

    def _on_settings_applied(self):
        self.client.reconfigure(self.cfg.server_url, self.cfg.api_key)
        self.ocr.reconfigure(self.cfg.ocr_min_score, self.cfg.ocr_use_cuda)
        self._update_capture_button()
        err = self.post_settings_hook() if self.post_settings_hook is not None else None
        if err:
            self.notify("热键注册失败", f"设置已保存，但热键注册失败：{err}")
        else:
            self.status("设置已保存")

    def _prepare_image_tab(self, index):
        if self.tabs.widget(index) is self.image_page:
            self._prepare_ocr()

    def _prepare_ocr(self):
        # 选图或框选期间在后台加载。识别时仍校验设备并重试失败的加载。
        if not self._ocr_requested:
            self._ocr_requested = True
            run_task(self, self.ocr.prepare)

    # ---------- 截图翻译 ----------
    def start_capture(self):
        """弹出框选层（当前光标所在屏幕）。"""
        if self._capture_busy or self.image_page.busy:
            self.status("正在处理上一次识别，请稍候")
            return
        if self._capture_overlay is not None:
            return
        self._prepare_ocr()
        self.status("拖动框选要识别的区域，ESC 取消")
        self._capture_overlay = CaptureOverlay.capture(
            self._on_capture_region,
            on_cancel=self._capture_canceled,
        )

    def _capture_canceled(self):
        self._capture_overlay = None
        self.status("已取消截图")

    def _on_capture_region(self, rect: QRect):
        ov = self._capture_overlay
        self._capture_overlay = None
        if ov is None:
            return
        screen = ov.screen  # overlay 是 WA_DeleteOnClose，关闭前先取
        self._capture_busy = True
        self.status("截图识别中...")
        # 等窗口从合成中移除后再抓屏，避免截到遮罩层
        QTimer.singleShot(150, self, lambda: self._grab_and_process(screen, rect))

    def _grab_and_process(self, screen, rect: QRect):
        self._capture_busy = True  # 与结束时清标志配对，保证本方法自洽
        try:
            # grabWindow 接受逻辑坐标，返回原生分辨率的位图（高 DPI 下像素更多，利于 OCR）
            pix = screen.grabWindow(0, rect.x(), rect.y(), rect.width(), rect.height())
            img = pix.toImage()  # QPixmap 只能在 GUI 线程使用，转成 QImage 再交给工作线程
            if img.isNull():
                raise RuntimeError("抓取屏幕区域失败")
        except Exception as e:
            log.exception("截屏失败")
            self._capture_busy = False
            self._show_capture_message(f"截屏失败：{e}")
            return
        self._result_window().show_info("正在识别并翻译截图…")
        run_task(self, partial(translate_image, self.ocr, self.client, img),
                 self._show_capture_result, self._capture_error)

    def _show_capture_result(self, result):
        self._capture_busy = False
        if not self._result_win.isVisible():
            self.status("截图结果窗口已关闭")
            return
        text, translation, _ = result
        if not text:
            self._show_capture_message("未识别到英文文本")
            return
        self._result_window().show_result(text, translation)
        self.status("截图翻译完成")

    def _capture_error(self, msg: str):
        self._capture_busy = False
        if self._result_win.isVisible():
            self._show_capture_message(f"识别失败：{msg}")
        else:
            self.status("截图结果窗口已关闭")

    def _show_capture_message(self, msg: str):
        self.status(msg)
        self._result_window().show_info(msg)

    def _result_window(self) -> ResultWindow:
        if self._result_win is None:
            self._result_win = ResultWindow(self.cfg, self.voice, self)
        return self._result_win

    # ---------- 划词翻译 ----------
    def _on_selection_captured(self, text: str, rect: QRect, gen: int):
        if gen != self._sel_gen:
            return  # 捕获选区期间用户已点击别处（取消选中），这次划词作废
        def show(result):
            if self._overlay is None:
                self._overlay = OverlayWindow()
            self._overlay.show_result(text, result.get("output", ""), rect)

        self._selection_query.submit(partial(self.client.translate, text, "auto"),
                                     show, lambda e: self.status(f"划词翻译失败：{e}"))

    def _dismiss_overlay(self, gen: int):
        self._sel_gen = gen
        self._selection_query.invalidate()
        if self._overlay is not None and self._overlay.isVisible():
            self._overlay.dismiss()

    # ---------- 语音朗读 ----------
    def speak_selection(self):
        if not self.cfg.voice_enabled:
            self.status("语音朗读未开启")
            return
        self.status("正在获取选区...")
        capture_selected_text(self._clipboard, self._speak_text)

    def _speak_text(self, text: str):
        if not self.cfg.voice_enabled:
            return
        if not text:
            self.status("未获取到英文选区（请先选中文本再按热键）")
            return
        run_task(self, partial(self.voice.speak, text),
                 lambda ok: self.status("已加入播放队列" if ok else "朗读失败"),
                 lambda e: self.status(f"朗读失败：{e}"))

    # ---------- 拖拽 ----------
    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if any(Path(u.toLocalFile()).suffix.lower() in IMAGE_EXTS + AUDIO_EXTS for u in urls):
            event.acceptProposedAction()

    def open_file(self, path: str):
        ext = Path(path).suffix.lower()
        if ext in IMAGE_EXTS:
            self.tabs.setCurrentWidget(self.image_page)
            self.image_page.process(path)
        elif ext in AUDIO_EXTS:
            self.tabs.setCurrentWidget(self.audio_page)
            self.audio_page.transcribe(path)

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            self.open_file(url.toLocalFile())
        event.acceptProposedAction()

    # ---------- 托盘 / 窗口 ----------
    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._show_window()

    def _show_window(self):
        if self._tray_hint is not None:
            self._tray_hint.hide()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self._tray.isVisible() and QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide()
            if self._tray_hint is None:
                from ui.tray_hint import TrayHint

                self._tray_hint = TrayHint()
                self._tray_hint.show_at_tray(self._tray.geometry())
        else:
            event.accept()
            QApplication.instance().quit()

    def shutdown(self):
        if self._tray_hint is not None:
            self._tray_hint.close()
        wait_for_tasks(self)
        self._overlay = None
