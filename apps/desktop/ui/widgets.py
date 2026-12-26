"""页面和设置对话框共用的小控件。"""
from PySide6.QtCore import Qt, QPointF, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QFrame, QStackedWidget, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ui.theme import BLUE, brand_icon, icon

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")
AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".oga", ".aac", ".opus")
IMAGE_FILTER = "图片 (" + " ".join("*" + ext for ext in IMAGE_EXTS) + ")"
AUDIO_FILTER = "音频 (" + " ".join("*" + ext for ext in AUDIO_EXTS) + ")"


class PathPicker(QWidget):
    changed = Signal(str)

    def __init__(self, value="", *, placeholder="", file_filter="所有文件 (*)", directory=False):
        super().__init__()
        self._edit = QLineEdit(value)
        self._edit.textChanged.connect(self.changed)
        self._edit.setPlaceholderText(placeholder)
        self._directory = directory
        self._filter = file_filter
        btn = QPushButton("浏览…")
        btn.clicked.connect(self._browse)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._edit, 1)
        row.addWidget(btn)

    def _browse(self):
        if self._directory:
            path = QFileDialog.getExistingDirectory(self, "选择目录", self.text())
        else:
            path, _ = QFileDialog.getOpenFileName(self, "选择文件", self.text(), self._filter)
        if path:
            self.set_text(path)

    def set_text(self, text):
        self._edit.setText(text)

    def text(self):
        return self._edit.text().strip()


def rule(vertical=False):
    line = QFrame()
    line.setObjectName("rule")
    if vertical:
        line.setFixedSize(1, 22)
    else:
        line.setFixedHeight(1)
    return line


class Panel(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 15, 20, 16)
        layout.setSpacing(12)


def heading(title, code=""):
    row = QHBoxLayout()
    row.setSpacing(9)
    if code:
        badge = QLabel(code)
        badge.setObjectName("code")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(31, 24)
        row.addWidget(badge)
    title.setObjectName("heading")
    title.setMinimumHeight(34)
    row.addWidget(title)
    row.addStretch()
    return row


class Flight(QWidget):
    """空白译文页的小插画，复用程序图标。"""
    def __init__(self):
        super().__init__()
        self.setFixedSize(198, 110)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#f1f5ff"))
            p.drawEllipse(55, 4, 100, 100)
            p.setPen(QPen(QColor("#9fbafc"), 1.5, Qt.PenStyle.DashLine))
            path = QPainterPath(QPointF(10, 77))
            path.cubicTo(53, 112, 81, 51, 52, 58)
            path.cubicTo(20, 66, 70, 114, 105, 62)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            p.setPen(QPen(QColor("#89adfc"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for x, y, r in ((40, 33, 4), (162, 75, 5), (177, 42, 2)):
                p.drawLine(x-r, y, x+r, y)
                p.drawLine(x, y-r, x, y+r)
            p.setOpacity(0.80)
            brand_icon().paint(p, 78, 11, 78, 78)


class ResultPane(Panel):
    """结果和提示分开，处理中、错误和空结果都不可复制。"""
    def __init__(self, title, hint, code=""):
        super().__init__()
        self._title = title
        self.title = QLabel(title)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.copy_button = QPushButton(icon("copy"), " 复制译文" if code else " 复制结果")
        self._copy_text = self.copy_button.text()
        self.copy_button.clicked.connect(self._copy)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body.setAccessibleName(title)
        self.body.setAcceptDrops(False)
        self.body.document().setDocumentMargin(0)

        self.stack = QStackedWidget()
        self.stack.setAcceptDrops(False)
        empty = QWidget()
        illustration = QVBoxLayout(empty)
        illustration.setContentsMargins(0, 0, 0, 0)
        illustration.addStretch()
        illustration.addWidget(Flight(), 0, Qt.AlignmentFlag.AlignCenter)
        label = QLabel(hint)
        label.setObjectName("hint")
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        illustration.addWidget(label)
        illustration.addStretch()
        self.stack.addWidget(empty)
        self.stack.addWidget(self.body)

        row = heading(self.title, code)
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(self.copy_button)
        root = self.layout()
        root.addLayout(row)
        root.addWidget(rule())
        root.addWidget(self.stack, 1)
        root.addLayout(footer)
        self.reset()

    def _set_error(self, error):
        if bool(self.body.property("error")) != error:
            self.body.setProperty("error", error)
            self.body.style().polish(self.body)

    def reset(self, message=""):
        if not message and self.stack.currentIndex() == 0 and not self.copy_button.isEnabled():
            return
        self.title.setText(self._title)
        self.copy_button.setEnabled(False)
        self.copy_button.setText(self._copy_text)
        self.copy_button.setIcon(icon("copy"))
        self.body.clear()
        self._set_error(False)
        self.body.setPlaceholderText(message)
        self.stack.setCurrentIndex(1 if message else 0)

    def display(self, text, detail=""):
        self.title.setText(f"{self._title}  ·  {detail}" if detail else self._title)
        self._set_error(False)
        self.stack.setCurrentWidget(self.body)
        self.body.setPlainText(text)
        self.copy_button.setEnabled(bool(text))

    def error(self, message):
        self.reset()
        self._set_error(True)
        self.stack.setCurrentWidget(self.body)
        self.body.setPlainText(message)

    def _copy(self):
        QApplication.clipboard().setText(self.body.toPlainText())
        self.copy_button.setIcon(icon("check", BLUE))
        self.copy_button.setText(" 已复制")
