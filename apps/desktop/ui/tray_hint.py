"""首次收起到托盘时显示应用自己的图标，避免系统通知显示 Python 宿主。"""
from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtWidgets import QApplication, QFrame, QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ui.theme import BRAND, brand_icon, icon


class TrayHint(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(BRAND)
        self.setWindowIcon(brand_icon())
        self.setStyleSheet("""
            QFrame#notice { background: white; border: 1px solid #cddaf2; border-radius: 14px; }
            QLabel { color: #52617a; font: 13px "Microsoft YaHei UI"; }
            QLabel#title { color: #132441; font-size: 15px; font-weight: 600; }
            QPushButton { border: none; border-radius: 6px; background: transparent; }
            QPushButton:hover { background: #edf3ff; }
        """)
        card = QFrame()
        card.setObjectName("notice")
        logo = QLabel()
        logo.setPixmap(brand_icon().pixmap(QSize(42, 42), self.devicePixelRatioF()))
        title = QLabel(f"{BRAND} 已收起到系统托盘")
        title.setObjectName("title")
        close = QPushButton(icon("clear"), "")
        close.setAccessibleName("关闭提示")
        close.setFixedSize(24, 24)
        close.clicked.connect(self.hide)
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 12, 10, 16)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.addWidget(logo, 0, 0, 2, 1)
        grid.addWidget(title, 0, 1)
        grid.addWidget(close, 0, 2)
        grid.addWidget(QLabel("单击托盘图标恢复窗口，右键可退出。"), 1, 1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(card)

    def show_at_tray(self, rect):
        screen = QApplication.screenAt(rect.center()) if rect.isValid() else None
        area = (screen or QApplication.primaryScreen()).availableGeometry()
        self.adjustSize()
        self.move(area.right() - self.width() - 15, area.bottom() - self.height() - 15)
        self.show()
        QTimer.singleShot(4000, self, self.hide)
