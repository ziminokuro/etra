"""etra 桌面主题。所有图标随程序分发，无需字体包或网络。"""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QCheckBox

BRAND = "etra"
BLUE = "#315ff5"

# 24 × 24 线形图标
_PATHS = {
    "text": "M4 7V4H20V7 M12 4V20 M8 20H16",
    "image": "M5 3H19Q21 3 21 5V19Q21 21 19 21H5Q3 21 3 19V5Q3 3 5 3Z M3 17L8 12L13 17L17 13L21 17 M17 8A1.5 1.5 0 1 1 14 8A1.5 1.5 0 1 1 17 8",
    "audio": "M3 10V14 M7.5 6V18 M12 3V21 M16.5 7V17 M21 10V14",
    "capture": "M8 3H5Q3 3 3 5V8 M16 3H19Q21 3 21 5V8 M3 16V19Q3 21 5 21H8 M21 16V19Q21 21 19 21H16 M6 12H18",
    "settings": "M10 2H14L15 4.6L17 5.8L20 5.6L22 9L20.1 11V13L22 15L20 18.4L17 18.2L15 19.4L14 22H10L9 19.4L7 18.2L4 18.4L2 15L3.9 13V11L2 9L4 5.6L7 5.8L9 4.6Z M15.4 12A3.4 3.4 0 1 1 8.6 12A3.4 3.4 0 1 1 15.4 12",
    "copy": "M10 8H19Q21 8 21 10V20Q21 22 19 22H10Q8 22 8 20V10Q8 8 10 8Z M4 16Q3 16 3 14V4Q3 2 5 2H14Q16 2 16 4",
    "paste": "M8 5H5Q4 5 4 7V19Q4 21 6 21H18Q20 21 20 19V7Q20 5 19 5H16 M8 3H16V7H8Z M9 12H15 M9 16H13",
    "clear": "M6 6L18 18 M18 6L6 18",
    "enter": "M20 5V12Q20 15 17 15H4 M9 10L4 15L9 20",
    "speaker": "M3 9H7L12 5V19L7 15H3Z M16 8Q20 12 16 16 M19 5Q26 12 19 19",
    "check": "M4 12L10 18L20 6",
    "folder": "M3 6Q3 4 5 4H10L12 7H19Q21 7 21 9V18Q21 20 19 20H5Q3 20 3 18Z M3 10H21",
}


@lru_cache
def brand_icon():
    return QIcon(str(Path(__file__).with_name("etra.ico")))


@lru_cache
def icon(name, color="#53647e"):
    result = QIcon()
    for state, stroke in ((QIcon.State.Off, color), (QIcon.State.On, BLUE)):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
               f'<path d="{_PATHS[name]}" stroke="{stroke}" stroke-width="1.8" fill="none" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>')
        renderer = QSvgRenderer(svg.encode())
        for n in (16, 20, 32, 48):
            pm = QPixmap(n, n)
            pm.fill(Qt.GlobalColor.transparent)
            with QPainter(pm) as painter:
                renderer.render(painter)
            result.addPixmap(pm, QIcon.Mode.Normal, state)
    return result


class Switch(QCheckBox):
    """保留原生复选框的键盘操作、焦点和无障碍状态。"""
    def __init__(self, text):
        super().__init__(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("QCheckBox {spacing: 8px} QCheckBox::indicator {width:32px; height:18px; background:transparent; border:none}")

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            y = (self.height() - 18) / 2
            p.setBrush(QColor(BLUE if self.isChecked() else "#bdc7d7"))
            p.drawRoundedRect(QRectF(0, y, 32, 18), 9, 9)
            p.setBrush(Qt.GlobalColor.white)
            p.drawEllipse(QRectF(16 if self.isChecked() else 2, y+2, 14, 14))


STYLE = """
QWidget { font-family: "Microsoft YaHei UI"; font-size: 14px; color: #24334d; }
QMainWindow, QDialog, QWidget#canvas { background: #f3f6fc; }
QFrame#header { background: white; border-bottom: 1px solid #e2e8f3; }
QLabel#brand { font: 700 30px "Segoe UI"; color: #132441; }
QFrame#rule { background: #e4e9f3; border: none; }
QFrame#panel { background: #ffffff; border: 1px solid #dbe3f0; border-radius: 15px; }
QFrame#panel[focusInside="true"] { border-color: #9bb6ff; }
QLabel#heading { font-size: 16px; font-weight: 600; color: #1d2a41; }
QLabel#code { font: 700 12px "Segoe UI"; color: #315ff5; background: #ecf2ff; border-radius: 6px; }
QLabel#muted, QStatusBar, QStatusBar QLabel { color: #63748c; font-size: 12px; }
QLabel#hint { color: #7485a0; }
QStatusBar { background: transparent; }
QStatusBar::item { border: none; }
QTabWidget::pane { border: none; background: transparent; top: 0px; }
QTabBar::tab { padding: 11px 13px; margin-right: 8px; border-bottom: 3px solid transparent; color: #52617a; font-size: 15px; }
QTabBar::tab:selected { color: #315ff5; border-color: #315ff5; font-weight: 600; }
QTabBar::tab:hover:!selected { color: #2548b5; background: #e8eefb; }
QPushButton { background: white; border: 1px solid #d7e0ef; border-radius: 8px; min-height: 32px; padding: 0 12px; }
QPushButton:hover { background: #eef4ff; border-color: #a9c2ff; }
QPushButton:pressed { background: #e3ebfc; }
QPushButton:disabled { color: #93a2b8; border-color: #e7ecf4; }
QPushButton#primary { background: #315ff5; color: white; border: none; border-radius: 9px; min-height: 38px; padding: 0 18px; font-weight: 600; }
QPushButton#primary:hover { background: #204ce2; }
QPushButton#primary:pressed { background: #183db9; }
QPushButton#primary:disabled { background: #8ca9fa; color: white; }
QPushButton#tool { background: transparent; border-color: transparent; padding: 0 6px; }
QPushButton#tool:hover:enabled { background: #edf3ff; }
QPushButton#paste { color: #2854de; background: #eef3ff; border: none; }
QPushButton#paste:hover { background: #dee9ff; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border: 1px solid #86a6ff; }
QComboBox, QDoubleSpinBox, QLineEdit, QListWidget, QTextEdit {
    border: 1px solid #dce4ef; border-radius: 7px; background: white; min-height: 28px; padding: 1px 7px;
}
QComboBox { min-width: 72px; font-size: 13px; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow { image: url("__chevron__"); width: 13px; height: 13px; }
QComboBox QAbstractItemView, QMenu, QAbstractItemView { background:white; color:#203048; selection-background-color:#e6efff; selection-color:#214cce; }
QMenu { padding: 5px; border: 1px solid #dae3f4; }
QMenu::item { padding:6px 25px; border-radius:5px; }
QMenu::item:selected { background: #eaf0ff; }
QMenu::separator { height:1px; background:#e3e9f2; margin:4px; }
QPlainTextEdit { background: white; color: #1e2b44; border: none; font-size: 17px; selection-background-color:#cbdcff; selection-color:#142950; }
QPlainTextEdit#source { font-size: 18px; }
QPlainTextEdit[error="true"] { color:#b73748; font-size: 14px; }
QLabel#preview { border-radius: 10px; background: #f5f8fe; color: #627698; border: 1px dashed #c2d1ec; }
QGroupBox { background: white; font-weight:600; margin-top:12px; padding:14px 8px 6px; border:1px solid #dde5f1; border-radius:10px; }
QGroupBox::title { subcontrol-origin:margin; left:14px; padding:0 4px; }
QToolTip { color:white; background:#253756; border:0; padding:5px; }
""".replace("__chevron__", Path(__file__).with_name("chevron.svg").as_posix())
