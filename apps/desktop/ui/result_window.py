"""截图翻译结果小窗：英文/中文上下两行 + 🔊 播放英文按钮。

普通窗口（有标题栏、可关闭），尺寸紧凑可调；内容超长时内部滚动。
关闭只是隐藏（单实例复用），下次截图翻译重新显示。
"""
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from services.worker import run_task
from ui.theme import icon

SPEAK_MAX = 400  # 朗读超长文本时截断，避免合成过慢


class ResultWindow(QWidget):
    def __init__(self, cfg, voice, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.cfg = cfg
        self.voice = voice
        self._speaking = False

        self.setWindowTitle("截图翻译")
        self.setMinimumSize(300, 120)
        self.resize(480, 150)

        self._en_label = QLabel()
        self._en_label.setTextFormat(Qt.TextFormat.PlainText)
        self._en_label.setWordWrap(True)
        self._en_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._en_label.setStyleSheet("font-size: 14px; font-weight: 600;")
        self._zh_label = QLabel()
        self._zh_label.setTextFormat(Qt.TextFormat.PlainText)
        self._zh_label.setWordWrap(True)
        self._zh_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._zh_label.setStyleSheet("font-size: 15px; color: #264dbd;")

        container = QWidget()
        cbox = QVBoxLayout(container)
        cbox.setContentsMargins(0, 0, 0, 0)
        cbox.setSpacing(8)
        cbox.addWidget(self._en_label)
        cbox.addWidget(self._zh_label)
        cbox.addStretch(1)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setWidget(container)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; }")

        self._status = QLabel()
        self._status.setStyleSheet("color: #888888; font-size: 11px;")
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)

        self._speak_btn = QPushButton(icon("speaker"), " 朗读英文")
        self._speak_btn.setToolTip("朗读识别出的英文（需先在主窗口开启语音朗读）")
        self._speak_btn.clicked.connect(self._speak)

        bottom = QHBoxLayout()
        bottom.addWidget(self._status, 1)
        bottom.addWidget(self._speak_btn)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)
        root.addWidget(self._scroll, 1)
        root.addLayout(bottom)

    # ---- 对外 ----
    def show_result(self, en_text: str, zh_text: str):
        self._en_label.setText(en_text or "")
        self._zh_label.setText(zh_text or "")
        self._speak_btn.setEnabled(bool(en_text) and not self._speaking)
        self._status.clear()
        self._scroll.verticalScrollBar().setValue(0)
        if not self.isVisible() or self.isMinimized():
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def show_info(self, msg: str):
        self.show_result("", msg)

    # ---- 朗读 ----
    def _speak(self):
        if not self.cfg.voice_enabled:
            self._status.setText("语音朗读未开启：请先在主窗口/托盘打开开关")
            return
        text = self._en_label.text().strip()
        if not text:
            self._status.setText("没有可朗读的英文文本")
            return
        if len(text) > SPEAK_MAX:
            text = text[:SPEAK_MAX].rsplit(" ", 1)[0]
        self._speaking = True
        self._speak_btn.setEnabled(False)
        self._status.setText("语音合成中…")
        run_task(self, partial(self.voice.speak, text),
                 lambda ok: self._speak_finished("" if ok else "朗读失败，请查看日志"),
                 lambda error: self._speak_finished(f"朗读失败：{error}"))

    def _speak_finished(self, message):
        self._speaking = False
        self._speak_btn.setEnabled(bool(self._en_label.text()))
        self._status.setText(message)
