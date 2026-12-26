"""划词翻译悬浮小窗：无边框、置顶、不抢焦点、点击穿透，显示一行译文（放不下时自动换行）。

消失时机：任意左键点击（取消选中）或开始下一次划词，不按时间自动隐藏。
"""
from PySide6.QtCore import Qt, QRect, QEasingCurve, QPropertyAnimation
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel, QWidget, QVBoxLayout

_UNBOUNDED = 16777215  # QWIDGETSIZE_MAX：解除尺寸约束时用

_LABEL_QSS = (
    "QLabel {"
    " background-color: rgba(23, 39, 72, 244);"
    " color: #ffffff;"
    " border-radius: 9px;"
    " padding: 5px 13px;"
    " font-size: 13px;"
    "}"
)


def _screen_of(rect: QRect):
    """矩形中心所在的屏幕（找不到时取主屏）。"""
    return QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()


class OverlayWindow(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("etra · 划词翻译")

        self._label = QLabel(self)
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        self._label.setStyleSheet(_LABEL_QSS)
        self._label.setWordWrap(True)
        # 从不显示的量尺标签：同样的样式，但不换行，用来问出"单行时的自然宽度"
        self._measure = QLabel()
        self._measure.setTextFormat(Qt.TextFormat.PlainText)
        self._measure.setStyleSheet(_LABEL_QSS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._label)

        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._anim.finished.connect(self.hide)

    def show_result(self, source: str, translation: str, sel_rect: QRect):
        src = source if len(source) <= 80 else source[:77] + "…"
        trans = translation if len(translation) <= 140 else translation[:137] + "…"
        self._label.setText(f"{src} → {trans}")
        self._fit_label(sel_rect)
        self.adjustSize()
        self._place(sel_rect)
        self._anim.stop()
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()

    def _fit_label(self, sel_rect: QRect):
        """按选区所在屏幕限幅：一行放得下就按内容宽度显示；放不下才限到屏幕宽并自动换行。"""
        # 字号来自样式表，首次显示前样式还没解析，必须先 polish 再量
        self._label.ensurePolished()
        self._measure.ensurePolished()
        # 用同类标签自己量"单行自然宽度"：与排版是同一套度量。
        # fontMetrics().horizontalAdvance() 会比实际排版窄好几像素，照它定宽会把最后一个词挤到第二行。
        self._measure.setText(self._label.text())
        need = self._measure.sizeHint().width()
        max_w = max(240, _screen_of(sel_rect).availableGeometry().width() - 8)
        width = min(need, max_w)
        # 上一次 setFixedSize 留下的最小/最大尺寸会约束后续测量，先解除
        self._label.setMinimumSize(0, 0)
        self._label.setMaximumSize(_UNBOUNDED, _UNBOUNDED)
        self._label.setFixedSize(width, self._label.heightForWidth(width))

    def _place(self, sel_rect: QRect):
        """紧贴拖选范围：水平居中于选区，垂直贴在其上方 6px。多屏时用选区所在屏。"""
        geo: QRect = _screen_of(sel_rect).availableGeometry()
        w, h = self.width(), self.height()
        x = max(geo.left() + 4, min(sel_rect.center().x() - w // 2, geo.right() - w - 4))
        y = sel_rect.top() - h - 6
        if y < geo.top() + 4:
            y = sel_rect.bottom() + 10
        y = max(geo.top() + 4, min(y, geo.bottom() - h - 4))
        self.move(x, y)

    def dismiss(self):
        """取消选中时淡出隐藏。"""
        self._anim.stop()
        self._anim.start()
