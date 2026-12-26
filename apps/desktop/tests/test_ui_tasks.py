"""不启动服务、不加载模型的 Qt 任务和设置回归测试。"""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QSystemTrayIcon

from config import AppConfig
from services.worker import Worker, run_task
from ui.capture_overlay import CaptureOverlay
from ui.main_window import MainWindow
from ui.pages import AudioPage, ImagePage, TextPage, _translation_text
from ui.settings_dialog import SettingsDialog
from ui.theme import brand_icon


class TaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def track(self, widget):
        # 失败路径的 mock/traceback 可能保留控件，须在 GUI 线程确定性释放。
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(widget.deleteLater)
        return widget

    def until(self, condition):
        timeout = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), timeout, "等待界面更新超时")
            QTest.qWait(5)

    def test_finished_tasks_are_released_on_gui_thread(self):
        page = self.track(TextPage(Mock()))
        thread_ids = []
        for _ in range(20):
            run_task(page, threading.get_ident, lambda tid: thread_ids.append((tid, threading.get_ident())))
        self.until(lambda: len(thread_ids) == 20 and not page.findChildren(Worker))
        for work, callback in thread_ids:
            self.assertNotEqual(work, callback)
            self.assertEqual(callback, threading.get_ident())

    def test_superseded_results_and_errors_are_ignored(self):
        release = threading.Event()
        calls = []

        def translate(text, mode):
            calls.append(text)
            if text != "latest":
                release.wait(3)
                if text == "error":
                    raise ValueError("过期错误")
            return {"output": text, "mode": "model"}

        page = self.track(TextPage(SimpleNamespace(translate=translate)))
        with self.assertLogs("app.worker", "ERROR"):
            try:
                for text in ("first", "error", "skip", "latest"):
                    page.source.setPlainText(text)
                    page.translate()
                    page.translate()  # 同一输入重复提交
                self.until(lambda: len(calls) >= 2)
                self.assertCountEqual(calls, ["first", "error"])
            finally:
                release.set()
            self.until(lambda: not page.findChildren(Worker))
        self.assertCountEqual(calls, ["first", "error", "latest"])
        self.assertEqual(page.result.body.toPlainText(), "latest")
        self.assertTrue(page.submit.isEnabled())
        self.assertTrue(page.result.copy_button.isEnabled())

    def test_enter_newline_and_error_recovery(self):
        client = Mock()
        client.translate.side_effect = [ValueError("连接失败"), {"mode": "model", "output": "你好"}]
        page = self.track(TextPage(client))
        page.source.insertPlainText("hello")
        QTest.keyClick(page.source, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(page.source.toPlainText(), "hello\n")
        client.translate.assert_not_called()
        with self.assertLogs("app.worker", "ERROR"):
            QTest.keyClick(page.source, Qt.Key.Key_Return)
            self.until(page.submit.isEnabled)
        self.assertIn("连接失败", page.result.body.toPlainText())
        self.assertFalse(page.result.copy_button.isEnabled())
        page.translate()
        self.until(page.result.copy_button.isEnabled)
        self.assertEqual(page.result.body.toPlainText(), "你好")
        page.mode.setCurrentIndex(1)
        self.assertFalse(page.result.body.toPlainText())
        self.assertFalse(page.result.copy_button.isEnabled())

    def test_dictionary_shows_definitions_once_without_frequency_codes(self):
        entry = dict(word="light", phonetic="lait", pos="v:10/n:63", translation="n. 光")
        text = _translation_text({"output": "n. 光", "entries": [entry]})
        self.assertEqual(text, "light  /lait/\nn. 光")

    def test_etra_icons_and_text_actions(self):
        for size in (16, 32, 64, 256):
            self.assertFalse(brand_icon().pixmap(size).isNull())
        spoken = []
        page = self.track(TextPage(Mock(), spoken.append))
        self.assertFalse(page.paste.isHidden())
        page.source.setPlainText("hello")
        self.assertTrue(page.paste.isHidden())
        self.assertEqual(page.count.text(), "5 字符")
        page.read.click()
        self.assertEqual(spoken, ["hello"])
        page._show_result({"mode": "model", "output": "你好"})
        self.assertIs(page.result.stack.currentWidget(), page.result.body)
        page.clear.click()
        self.assertFalse(page.result.copy_button.isEnabled())
        self.assertFalse(page.paste.isHidden())
        self.assertFalse(page.result.body.toPlainText())

    def test_minimize_and_close_to_tray(self):
        with (patch.object(QSystemTrayIcon, "show"),
              patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True),
              patch.object(QSystemTrayIcon, "isVisible", return_value=True),
              patch.object(QSystemTrayIcon, "showMessage") as system_popup):
            win = self.track(MainWindow(AppConfig(), Mock(), Mock(), Mock(), Mock(), Mock()))
            win.showMinimized()
            self.assertTrue(win.isMinimized())
            self.assertIsNone(win._tray_hint)
            win.showNormal()
            win.close()
            hint = self.track(win._tray_hint)
            self.assertFalse(win.isVisible())
            self.assertTrue(hint.isVisible())
            self.assertEqual(hint.windowTitle(), "etra")
            self.assertFalse(hint.windowIcon().isNull())
            self.assertTrue(hint.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
            hint.findChild(QPushButton).click()
            self.assertFalse(hint.isVisible())
            win._show_window()
            self.assertTrue(win.isVisible())
            win.close()
            self.assertFalse(hint.isVisible())
            system_popup.assert_not_called()

    def test_image_preview_fits_after_resize(self):
        page = self.track(ImagePage(Mock(), Mock(), Mock(), Mock()))
        page.resize(980, 600)
        page.show()
        img = QImage(400, 200, QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.white)
        page._show_result(("light", "光", img))
        page.resize(620, 460)
        self.app.processEvents()
        small = page.preview.pixmap()
        self.assertLessEqual(small.width(), page.preview.contentsRect().width())
        self.assertAlmostEqual(small.width(), small.height()*2, delta=1)
        page.resize(980, 600)
        self.app.processEvents()
        self.assertEqual(page.preview.pixmap().size(), img.size())
        page._failed("invalid")
        self.assertFalse(page.result.copy_button.isEnabled())

    def test_capture_reverse_drag_release_and_cancel(self):
        regions, cancelled = [], []
        overlay = CaptureOverlay.capture(regions.append, lambda: cancelled.append(True))
        QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(90, 60))
        QTest.mouseMove(overlay, QPoint(45, 40))
        QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
        self.assertEqual(regions, [QRect(10, 10, 81, 51)])
        self.assertFalse(cancelled)
        overlay = CaptureOverlay.capture(regions.append, lambda: cancelled.append(True))
        overlay.close()
        self.assertEqual(cancelled, [True])
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_audio_stream_off_gui_thread_and_missing_file_unlocks(self):
        streams = []

        def transcribe(filename, stream, quality, translate):
            streams.append((threading.get_ident(), stream, stream.read()))
            return {"language": "en", "segments": [], "translation": "测试"}

        page = self.track(AudioPage(SimpleNamespace(transcribe=transcribe), Mock()))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.wav"
            with self.assertLogs("app.worker", "ERROR"):
                page.transcribe(str(path))
                self.until(lambda: not page.busy)
            self.assertIn("转写失败", page.result.body.toPlainText())
            self.assertTrue(page.choose.isEnabled() and page.quality.isEnabled())
            path.write_bytes(b"data")
            page.transcribe(str(path))
            self.until(lambda: not page.busy)
            tid, stream, contents = streams[0]
            self.assertNotEqual(tid, threading.get_ident())
            self.assertTrue(stream.closed)
            self.assertEqual(contents, b"data")
            self.assertIn("测试", page.result.body.toPlainText())

    def test_settings_validation_and_selective_reload(self):
        cfg = AppConfig()
        data = {}
        cfg._qs = SimpleNamespace(value=data.get, setValue=data.__setitem__)
        dialog = self.track(SettingsDialog(cfg))
        signals = []
        dialog.voice_changed.connect(lambda: signals.append("voice"))
        dialog.server_changed.connect(lambda: signals.append("server"))
        dialog._server_url.setText("http://127.0.0.1:8899")
        dialog._gpt_path.set_text("missing-weight.ckpt")
        with patch("ui.settings_dialog.QMessageBox.warning") as warning:
            dialog._save()
            warning.assert_called_once()
        self.assertEqual(data, {})
        self.assertFalse(signals)
        dialog._gpt_path.set_text("")
        dialog._save()
        self.assertEqual(signals, ["server"])
        dialog._use_bert.toggle()
        dialog._save()
        self.assertEqual(signals, ["server", "voice"])

    def test_model_settings_only_persist_successful_switches(self):
        cfg = AppConfig()
        data = {}
        cfg._qs = SimpleNamespace(value=data.get, setValue=data.__setitem__)
        manager = Mock()
        manager.model_status.return_value = dict(model="original", ready=True, loaded=True, device="cuda")
        report = dict(model="custom", device="cuda", source="Hello", output="你好")
        dialog = self.track(SettingsDialog(cfg, server_manager=manager))
        page = dialog.models
        custom = str(page.default.parent / "custom")
        page.path.set_text(custom)
        with patch("ui.model_page.check_translation_model", return_value=report) as check:
            page.check.click()
            self.until(lambda: not page.busy)
            self.assertIn("CUDA", page.result.text())
            self.assertEqual(data, {})
            manager.switch_model.assert_not_called()
            manager.switch_model.side_effect = RuntimeError("拒绝切换")
            with self.assertLogs("app.worker", "ERROR"):
                dialog._save()
                self.until(lambda: not page.busy)
            self.assertEqual(data, {})
            self.assertIn("拒绝切换", page.result.text())
            manager.switch_model.side_effect = None
            dialog._save()
            self.until(lambda: not page.busy)
            manager.switch_model.assert_called_with(custom, custom, True)
            self.assertEqual(cfg.translation_model_dir, custom)
            self.assertEqual(check.call_count, 3)
            restore = self.track(SettingsDialog(cfg, server_manager=manager))
            restore.models.restore.click()
            self.assertEqual(restore.models.path.text(), str(page.default))
            restore._save()
            self.until(lambda: not restore.models.busy)
            self.assertIn(cfg.translation_model_dir, ("", str(page.default)))

    def test_bad_model_does_not_change_settings(self):
        cfg = AppConfig()
        data = {}
        cfg._qs = SimpleNamespace(value=data.get, setValue=data.__setitem__)
        manager = Mock()
        dialog = self.track(SettingsDialog(cfg, server_manager=manager))
        dialog.models.path.set_text("relative")
        dialog._save()
        self.assertIn("完整", dialog.models.result.text())
        manager.switch_model.assert_not_called()
        self.assertEqual(data, {})
