"""划词翻译：全局鼠标监听 + 原生 SendInput 模拟 Ctrl+C + 剪贴板备份还原。

剪贴板操作只能在 GUI 线程进行，因此钩子线程只发送信号，
捕获流程（保存剪贴板 → 注入复制 → 轮询 → 还原）全部在 GUI 线程执行。
全局热键用 RegisterHotKey（消息线程），不使用 keyboard 库
（其输入钩子在本机引发 0xc0000374 堆损坏崩溃）。

过期丢弃：每次左键按下（取消选中/开始新划词）代际号 +1，捕获与翻译结果都携带
发出时的代际号；界面侧只显示代际号仍然有效的结果，避免"已取消选中却还弹出译文"。
"""
import logging
import re
import time

from PySide6.QtCore import QByteArray, QMimeData, QObject, QPoint, QRect, QTimer, Signal
from PySide6.QtGui import QClipboard, QCursor, QGuiApplication

from services import win32_input

log = logging.getLogger("app.selection")

_EN_RE = re.compile(r"[A-Za-z]")
MAX_SELECT_LEN = 200
DEADLINE_S = 1.2
RESTORE_DELAY_MS = 80

# Qt 会由 setText/setHtml/setImageData 自动合成的格式，单独快照/还原；
# 其余格式（文件列表 text/uri-list、RTF、应用私有格式…）按原始字节保留，
# 否则用户复制过的文件等内容会在一次划词之后从剪贴板消失。
_OWNED_FORMAT_PREFIXES = ("text/plain", "text/html", "image/", "application/x-qt-image")


def _snapshot_clipboard(cb) -> dict | None:
    """快照剪贴板当前内容；失败返回 None（此时不应继续，以免破坏无法还原的剪贴板）。

    不能持有 mimeData 对象：剪贴板一变，其 C++ 对象即被删除。"""
    snap = {"text": "", "html": None, "image": None, "raw": {}}
    try:
        mime = cb.mimeData()
        snap["text"] = mime.text() or ""
        snap["html"] = mime.html() if mime.hasHtml() else None
        snap["image"] = cb.image() if mime.hasImage() else None
        for fmt in mime.formats():
            if fmt.startswith(_OWNED_FORMAT_PREFIXES):
                continue
            data = mime.data(fmt)
            if data is not None and len(data) > 0:
                snap["raw"][fmt] = bytes(data)
    except Exception:
        log.exception("剪贴板快照失败")
        return None
    return snap


def _restore_clipboard(cb, snap: dict):
    try:
        md = QMimeData()
        for fmt, data in snap.get("raw", {}).items():
            md.setData(fmt, QByteArray(data))
        if snap.get("html"):
            md.setHtml(snap["html"])
        if snap.get("text"):
            md.setText(snap["text"])
        img = snap.get("image")
        if img is not None and not img.isNull():
            md.setImageData(img)
        if md.formats():
            cb.setMimeData(md)
    except Exception:
        log.exception("还原剪贴板失败")


def capture_selected_text(cb, on_done, max_len: int = MAX_SELECT_LEN):
    """注入 Ctrl+C 读取当前选区（GUI 线程调用，非阻塞，结果经 on_done 回调）。"""
    saved = _snapshot_clipboard(cb)
    if saved is None:
        on_done("")
        return
    try:
        # 先清空再复制：否则选区内容与剪贴板原有文本相同时，无法判断"已经复制成功"
        cb.clear()
        if not win32_input.send_ctrl_c():
            _restore_clipboard(cb, saved)
            on_done("")
            return
        t0 = time.monotonic()

        def poll():
            if time.monotonic() - t0 > DEADLINE_S:
                _restore_clipboard(cb, saved)
                on_done("")
                return
            text = cb.text()
            if text:
                # 稍候再还原，给源应用释放剪贴板的时间，避免 OpenClipboard 争用卡顿
                QTimer.singleShot(
                    RESTORE_DELAY_MS,
                    lambda: (_restore_clipboard(cb, saved), _emit(text, on_done, max_len)),
                )
                return
            QTimer.singleShot(60, poll)

        QTimer.singleShot(80, poll)
    except Exception:
        log.exception("选区捕获异常")
        _restore_clipboard(cb, saved)
        on_done("")


def _emit(text: str, on_done, max_len: int = MAX_SELECT_LEN):
    text = text.strip()
    if _EN_RE.search(text) and len(text) <= max_len:
        on_done(text)
    else:
        on_done("")


class SelectionWatcher(QObject):
    """检测鼠标拖选（按下→移动→松开），请求 GUI 线程捕获选区文本。"""

    selection_captured = Signal(str, object, int)  # (text, QRect 拖选范围, 代际号)
    capture_requested = Signal(object, int)        # (QRect 拖选范围, 代际号)
    dismissed = Signal(int)                        # 任意左键按下（取消选中/开始新划词），携带新的代际号

    def __init__(self, clipboard: QClipboard, is_self_active, parent=None):
        super().__init__(parent)
        self._clipboard = clipboard
        self._is_self_active = is_self_active
        self._listener = None
        self._enabled = False
        self._press_pos = None
        self._press_time = 0.0
        self._last_trigger = 0.0
        self._gen = 0
        self.capture_requested.connect(self._on_capture_requested)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, on: bool) -> bool:
        """开启/关闭监听。返回实际状态（pynput 未安装时开启失败，返回 False）。"""
        if on == self._enabled:
            return self._enabled
        if on:
            try:
                from pynput import mouse
            except ImportError:
                log.error("pynput 未安装，划词翻译不可用")
                return False
            self._listener = mouse.Listener(on_click=self._on_click)
            self._listener.daemon = True
            self._listener.start()
            self._enabled = True
            log.info("划词翻译已开启")
        else:
            self._enabled = False
            if self._listener is not None:
                self._listener.stop()
                self._listener = None
            self._press_pos = None
            self._gen += 1
            self.dismissed.emit(self._gen)
            log.info("划词翻译已关闭")
        return self._enabled

    def _on_click(self, x, y, button, pressed):
        if button.name != "left":
            return
        if pressed:
            # 点击即视为取消选中：收起当前浮窗，并让此前未完成的划词结果作废
            self._gen += 1
            self.dismissed.emit(self._gen)
            self._press_pos = (x, y)
            self._press_time = time.monotonic()
            return
        pos, t = self._press_pos, self._press_time
        self._press_pos = None
        if pos is None:
            return
        dx, dy = x - pos[0], y - pos[1]
        if dx * dx + dy * dy < 36 or time.monotonic() - t < 0.15:
            return
        now = time.monotonic()
        if now - self._last_trigger < 0.35:
            return
        self._last_trigger = now
        # 传拖选范围（按下→松开 的规范化矩形），浮窗可据此贴近选区定位
        rect = QRect(QPoint(pos[0], pos[1]), QPoint(x, y)).normalized()
        self.capture_requested.emit(rect, self._gen)

    def _on_capture_requested(self, rect: QRect, gen: int):
        if not self._enabled or gen != self._gen or self._is_self_active():
            return
        rect_qt = self._to_qt_rect(rect)
        capture_selected_text(self._clipboard, lambda text: self._emit(text, rect_qt, gen))

    @staticmethod
    def _to_qt_rect(r: QRect) -> QRect:
        """pynput 钩子坐标是物理像素，转换为 Qt 逻辑坐标（按光标所在屏幕 DPR 换算）。"""
        try:
            scr = QGuiApplication.screenAt(QCursor.pos())
            dpr = scr.devicePixelRatio() if scr is not None else 1.0
        except Exception:
            dpr = 1.0
        if dpr <= 0:
            dpr = 1.0
        return QRect(
            round(r.x() / dpr),
            round(r.y() / dpr),
            max(1, round(r.width() / dpr)),
            max(1, round(r.height() / dpr)),
        )

    def _emit(self, text: str, rect: QRect, gen: int):
        if self._enabled and gen == self._gen and text:
            self.selection_captured.emit(text, rect, gen)


class GlobalHotkey(QObject):
    """全局热键（RegisterHotKey 消息线程），回调线程安全地转发为 Qt 信号。"""

    triggered = Signal()

    _ID_BASE = 0x5A11

    def __init__(self, parent=None):
        super().__init__(parent)
        self._combo = ""
        self._enabled = False
        self._thread = None
        self._id = GlobalHotkey._ID_BASE
        self.last_error: str | None = None  # 最近一次注册失败的原因，成功时为 None

    def set_hotkey(self, combo: str) -> bool:
        """更换热键组合；已启用时立即重新注册。返回当前是否注册成功。"""
        combo = (combo or "").strip()
        if combo == self._combo and self._thread is not None:
            return True
        self._combo = combo
        return self._register()

    def set_enabled(self, on: bool) -> bool:
        """开启/关闭热键；返回当前是否处于已注册状态。"""
        self._enabled = on
        if on:
            return self._register()
        self._unregister()
        return False

    def _register(self) -> bool:
        self._unregister()
        self.last_error = None
        if not (self._enabled and self._combo):
            return False
        self._id += 1
        thread = win32_input.HotkeyThread(self._combo, self._fire, self._id)
        thread.start()
        thread.wait_ready(2.0)  # 等注册流程结束再判断成败，避免"注册还没完成就被当作成功"
        if thread.error:
            self.last_error = thread.error
            return False
        self._thread = thread
        return True

    def _unregister(self):
        if self._thread is not None:
            self._thread.stop()
            self._thread = None

    def _fire(self):
        self.triggered.emit()
