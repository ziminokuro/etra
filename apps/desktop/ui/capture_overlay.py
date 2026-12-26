"""截图框选层：全屏半透明置顶窗口，拖拽框选区域，ESC/右键取消。

选区矩形为 Qt 逻辑坐标（相对所在屏幕）。
"""
from PySide6.QtCore import Qt, QRect, QPoint, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

_DIM = QColor(20, 20, 30, 110)          # 遮罩色
_HIGHLIGHT = QColor(255, 255, 255, 40)  # 选区内提亮
_BORDER = QColor(0, 150, 255)           # 选区边框
_MIN_SIZE = 10                          # 小于该尺寸视为取消

CURSOR_TEXT = "拖动框选要识别的区域   ·   ESC / 右键取消"
SIZE_OFFSET = 8


class CaptureOverlay(QWidget):
    region_selected = Signal(object)  # QRect（逻辑坐标，相对所在屏幕）
    canceled = Signal()

    def __init__(self, screen):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self._screen = screen
        self.setGeometry(screen.geometry())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setWindowTitle("capture-overlay")

        self._origin: QPoint | None = None
        self._current = QRect()
        self._selected = False

    @property
    def screen(self):
        """框选层所在屏幕；选区矩形即相对它的坐标，调用方据此抓屏。"""
        return self._screen

    # ---- 鼠标 ----
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.close()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = QRect(self._origin, self._origin)
            self.update()  # 移除操作提示

    def mouseMoveEvent(self, event):
        if self._origin is None:
            return
        old = self._current
        self._current = self._region(event.position().toPoint())
        if old != self._current:
            # 大屏拖动时只重绘两次选区和尺寸文字所在区域。
            for rect in (old, self._current):
                self.update(rect.adjusted(-1, -1, 1, 1))
                self.update(self._size_label(rect)[0])

    def _region(self, pos):
        start = self._origin
        rect = QRect(QPoint(min(start.x(), pos.x()), min(start.y(), pos.y())),
                     QPoint(max(start.x(), pos.x()), max(start.y(), pos.y())))
        return rect.intersected(self.rect())

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._origin is None:
            return
        rect = self._region(event.position().toPoint())
        self._origin = None
        self._current = QRect()
        if rect.width() >= _MIN_SIZE and rect.height() >= _MIN_SIZE:
            self._selected = True
            self.region_selected.emit(rect)
        self.close()

    # ---- 键盘 ----
    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        if not self._selected:  # ESC、右键、选区过小和系统关闭走同一路径
            self.canceled.emit()
        super().closeEvent(event)

    def _activate(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    # ---- 绘制 ----
    def _size_label(self, rect):
        label = f"{rect.width()} × {rect.height()}"
        fm = self.fontMetrics()
        w, h = fm.horizontalAdvance(label) + 14, fm.height() + 6
        x, y = rect.right() + SIZE_OFFSET, rect.top() - h - SIZE_OFFSET
        if x + w > self.width() - 4:
            x = max(4, rect.left() - w - SIZE_OFFSET)
        if y < 4:
            y = min(self.height() - h - 4, rect.bottom() + SIZE_OFFSET)
        return QRect(x, y, w, h), label

    def paintEvent(self, _event):
        p = QPainter(self)
        # 遮罩 + 光标提示
        p.fillRect(self.rect(), _DIM)
        if self._origin is None:
            p.setPen(QPen(QColor(255, 255, 255, 220)))
            f = p.font()
            f.setPixelSize(15)
            p.setFont(f)
            metrics = p.fontMetrics()
            w = metrics.horizontalAdvance(CURSOR_TEXT) + 24
            h = metrics.height() + 12
            tip = QRect((self.width() - w) // 2, 36, w, h)
            p.fillRect(tip, QColor(0, 0, 0, 120))
            p.drawText(tip, Qt.AlignmentFlag.AlignCenter, CURSOR_TEXT)
        # 选区
        if not self._current.isEmpty():
            p.fillRect(self._current, _HIGHLIGHT)
            p.setPen(QPen(_BORDER, 1))
            p.drawRect(self._current.adjusted(0, 0, -1, -1))
            # 尺寸标签
            box, label = self._size_label(self._current)
            p.fillRect(box, QColor(0, 0, 0, 150))
            p.setPen(QPen(QColor(255, 255, 255)))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
        p.end()

    @classmethod
    def capture(cls, on_region, on_cancel=None):
        """在当前光标所在屏幕弹出框选层。返回层实例。"""
        cursor_pos = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor_pos)
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        ov = cls(screen)
        ov.region_selected.connect(on_region)
        if on_cancel is not None:
            ov.canceled.connect(on_cancel)
        ov._activate()
        return ov
