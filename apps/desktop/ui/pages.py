"""三个工作页独立管理输入、任务状态和结果。"""
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPalette, QColor, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QSizePolicy, QWidget,
)

from services.media import transcribe_file, translate_image
from services.worker import LatestRequest, run_task
from ui.theme import BLUE, icon
from ui.widgets import AUDIO_FILTER, IMAGE_FILTER, Panel, ResultPane, heading, rule


class _SourceEdit(QPlainTextEdit):
    submitted = Signal()

    def _focus_border(self, focused):
        frame = self.parentWidget()
        frame.setProperty("focusInside", focused)
        frame.style().polish(frame)
        frame.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._focus_border(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._focus_border(False)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                if not event.isAutoRepeat():
                    self.submitted.emit()
                return
        super().keyPressEvent(event)

    def canInsertFromMimeData(self, data):
        # 本地文件拖放交给主窗口，普通文本仍可直接拖入编辑器。
        return not data.hasUrls() and super().canInsertFromMimeData(data)


def _translation_text(result: dict) -> str:
    entries = result.get("entries") or []
    if not entries:
        return result.get("output", "").strip()
    parts = []
    for entry in entries:
        word = entry.get("word", "")
        if entry.get("phonetic"):
            word += f"  /{entry['phonetic']}/"
        # ECDICT 的 pos 常为 "v:10/n:63" 这类频次统计，释义已逐行标注词性。
        pos = entry.get("pos")
        if pos and ":" not in pos:
            word += f"  [{pos}]"
        parts.append(f"{word}\n{entry.get('translation') or ''}")
    return "\n\n".join(parts)


def _columns(page):
    layout = QHBoxLayout(page)
    layout.setContentsMargins(0, 16, 0, 0)
    layout.setSpacing(16)
    return layout


class TextPage(QWidget):
    def __init__(self, client, speak=None):
        super().__init__()
        self.client = client
        self._request = LatestRequest(self)
        self.source = _SourceEdit()
        self.source.setAccessibleName("英文原文")
        self.source.setObjectName("source")
        self.source.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.source.setPlaceholderText("输入或粘贴英文…")
        self.source.document().setDocumentMargin(0)
        palette = self.source.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#8a99b1"))
        self.source.setPalette(palette)
        self.source.setTabChangesFocus(True)
        self.mode = QComboBox()
        self.mode.setAccessibleName("翻译模式")
        for label, mode in (("自动模式", "auto"), ("词典模式", "dict"), ("模型模式", "model")):
            self.mode.addItem(label, mode)
        self.clear = QPushButton(icon("clear"), "")
        self.clear.setObjectName("tool")
        self.clear.setToolTip("清空原文")
        self.clear.setAccessibleName("清空原文")
        self.clear.clicked.connect(self.source.clear)
        self.paste = QPushButton(icon("paste", BLUE), " 粘贴文本")
        self.paste.setObjectName("paste")
        self.paste.clicked.connect(self.source.paste)
        self.paste.clicked.connect(self.source.setFocus)
        self.submit = QPushButton(icon("enter", "#ffffff"), "翻译")
        self.submit.setObjectName("primary")
        self.submit.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.submit.setMinimumWidth(98)
        self.submit.setToolTip("Enter 翻译，Shift + Enter 换行")
        self.submit.clicked.connect(self.translate)
        self.count = QLabel()
        self.count.setObjectName("muted")
        left = Panel()
        row = heading(QLabel("英语"), "EN")
        row.addWidget(self.mode)
        left.layout().addLayout(row)
        left.layout().addWidget(rule())
        left.layout().addWidget(self.source, 1)
        actions = QHBoxLayout()
        actions.setSpacing(4)
        actions.addWidget(self.paste)
        self.read = QPushButton(icon("speaker"), "")
        self.read.setObjectName("tool")
        self.read.setToolTip("朗读原文")
        self.read.setAccessibleName("朗读原文")
        if speak:
            self.read.clicked.connect(lambda: speak(self.source.toPlainText().strip()))
        self.read.setEnabled(bool(speak))
        actions.addWidget(self.read)
        actions.addWidget(self.clear)
        actions.addSpacing(4)
        actions.addWidget(self.count)
        actions.addStretch()
        actions.addWidget(self.submit)
        left.layout().addLayout(actions)
        self.result = ResultPane("简体中文", "译文将显示在这里", "ZH")
        layout = _columns(self)
        layout.addWidget(left, 1)
        layout.addWidget(self.result, 1)
        self.source.submitted.connect(self.translate)
        self.source.textChanged.connect(self._reset)
        self.mode.currentIndexChanged.connect(self._reset)
        self._reset()

    def _reset(self):
        self._request.invalidate()
        length = self.source.document().characterCount() - 1
        self.submit.setEnabled(bool(length))
        self.paste.setVisible(not length)
        self.read.setVisible(bool(length))
        self.clear.setVisible(bool(length))
        self.count.setText(f"{length:,} 字符" if length else "")
        self.submit.setText("翻译")
        self.result.reset()

    def translate(self):
        if not self.submit.isEnabled():
            return
        text = self.source.toPlainText().strip()
        if not text:
            self.submit.setEnabled(False)
            return
        self.submit.setEnabled(False)
        self.submit.setText("翻译中…")
        self.result.reset("正在翻译…")
        self._request.submit(partial(self.client.translate, text, self.mode.currentData()),
                             self._show_result, self._failed)

    def _show_result(self, result):
        self._reset()
        output = _translation_text(result)
        if output:
            self.result.display(output, "词典" if result.get("mode") == "dict" else "模型")
        else:
            self.result.error("没有可用的译文")

    def _failed(self, message):
        self._reset()
        self.result.error(f"翻译失败：{message}")


class _Preview(QLabel):
    """窗口缩小时按比例缩放工作线程生成的预览，避免裁切。"""
    def __init__(self):
        super().__init__("将英文图片拖到这里")
        self._image = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setObjectName("preview")
        self.setMinimumSize(120, 90)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def show_image(self, image):
        self._image = QPixmap.fromImage(image)
        self._fit()

    def _fit(self):
        size = self._image.size().boundedTo(self.contentsRect().size())
        self.setPixmap(self._image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._image.isNull():
            self._fit()

    def reset(self, message="将英文图片拖到这里"):
        self._image = QPixmap()
        self.setText(message)


class ImagePage(QWidget):
    def __init__(self, ocr, client, status, clipboard):
        super().__init__()
        self.ocr = ocr
        self.clipboard = clipboard
        self.client = client
        self.status = status
        self.busy = False
        self.choose = QPushButton(icon("folder", "white"), " 选择图片")
        self.choose.setObjectName("primary")
        self.choose.clicked.connect(self._choose_file)
        self.paste = QPushButton(icon("paste"), " 粘贴图片")
        self.paste.clicked.connect(self.read_clipboard)
        self.preview = _Preview()
        left = Panel()
        row = heading(QLabel("英文图片"))
        row.addWidget(self.paste)
        left.layout().addLayout(row)
        left.layout().addWidget(rule())
        left.layout().addWidget(self.preview, 1)
        left.layout().addWidget(self.choose, 0, Qt.AlignmentFlag.AlignRight)
        self.result = ResultPane("识别与翻译", "原文和译文将显示在这里")
        layout = _columns(self)
        layout.addWidget(left, 1)
        layout.addWidget(self.result, 1)

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择图片", "", IMAGE_FILTER)
        if path:
            self.process(path)

    def read_clipboard(self):
        if self.busy:
            return
        try:
            image = self.clipboard.image()
            if image.isNull():
                image = self.clipboard.pixmap().toImage()
        except Exception as exc:
            self._failed(f"读取剪贴板失败：{exc}")
            return
        if image.isNull():
            self.preview.reset()
            self.result.error("剪贴板中没有图片，请先复制图片或截图。")
            return
        self.process(image)

    def process(self, source):
        if self.busy:
            self.status("正在处理上一张图片，请稍候")
            return
        self.busy = True
        self.choose.setEnabled(False)
        self.paste.setEnabled(False)
        self.preview.reset("识别中…")
        self.result.reset("正在识别并翻译图片…")
        task = partial(translate_image, self.ocr, self.client, source, self.preview.contentsRect().size())
        run_task(self, task, self._show_result, self._failed, self._finished)

    def _show_result(self, result):
        text, translation, preview = result
        self.preview.show_image(preview)
        if text:
            self.result.display(f"【识别文本】\n{text}\n\n【中文翻译】\n{translation}")
        else:
            self.result.error("未识别到英文文本")

    def _failed(self, message):
        self.preview.reset()
        self.result.error(f"图片处理失败：{message}")

    def _finished(self):
        self.busy = False
        self.choose.setEnabled(True)
        self.paste.setEnabled(True)


def _transcript_text(result: dict) -> str:
    parts = []
    for segment in result.get("segments") or ():
        line = f"[{segment['start']:.1f} – {segment['end']:.1f} s]  {segment['text']}"
        if segment.get("translation"):
            line += f"\n{segment['translation']}"
        parts.append(line)
    if result.get("translation"):
        parts.append(f"【全文译文】\n{result['translation']}")
    return "\n\n".join(parts)


class AudioPage(QWidget):
    def __init__(self, client, status):
        super().__init__()
        self.client = client
        self.status = status
        self.busy = False
        self.quality = QComboBox()
        self.quality.setAccessibleName("转写质量")
        for label, value in (("标准", "default"), ("快速", "fast"), ("精确", "accurate")):
            self.quality.addItem(label, value)
        self.choose = QPushButton(icon("folder", "white"), " 选择音频")
        self.choose.setObjectName("primary")
        self.choose.clicked.connect(self._choose_file)
        left = Panel()
        row = heading(QLabel("英语音频"))
        quality = QLabel("转写质量")
        quality.setObjectName("muted")
        row.addWidget(quality)
        row.addWidget(self.quality)
        left.layout().addLayout(row)
        left.layout().addWidget(rule())
        self.filename = QLabel("将英语音频拖到这里")
        self.filename.setWordWrap(True)
        self.filename.setTextFormat(Qt.TextFormat.PlainText)
        self.filename.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.filename.setObjectName("preview")
        self.filename.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        left.layout().addWidget(self.filename, 1)
        left.layout().addWidget(self.choose, 0, Qt.AlignmentFlag.AlignRight)
        self.result = ResultPane("转写与翻译", "时间戳、原文和译文将显示在这里")
        layout = _columns(self)
        layout.addWidget(left, 1)
        layout.addWidget(self.result, 1)

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择音频", "", AUDIO_FILTER)
        if path:
            self.transcribe(path)

    def transcribe(self, path):
        if self.busy:
            self.status("正在转写上一条音频，请稍候")
            return
        self.busy = True
        self.choose.setEnabled(False)
        self.quality.setEnabled(False)
        self.filename.setText(Path(path).name)
        self.result.reset(f"正在转写并翻译 {Path(path).name}…")
        task = partial(transcribe_file, self.client, path, self.quality.currentData())
        run_task(self, task, self._show_result, self._failed, self._finished)

    def _show_result(self, result):
        output = _transcript_text(result)
        if output:
            language = result.get("language", "")
            self.result.display(output, "英语" if language == "en" else language)
        else:
            self.result.error("没有识别到语音")

    def _failed(self, message):
        self.result.error(f"转写失败：{message}")

    def _finished(self):
        self.busy = False
        self.choose.setEnabled(True)
        self.quality.setEnabled(True)
