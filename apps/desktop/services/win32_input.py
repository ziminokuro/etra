"""Windows 原生输入方案：SendInput 注入按键 + RegisterHotKey 全局热键。

不安装任何输入钩子（keyboard 库的钩子线程在本机引发 0xc0000374 堆损坏），
全部使用系统标准 API，线程安全。
"""
import ctypes
import logging
import threading
from ctypes import wintypes

log = logging.getLogger("app.win32")

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# ---- 显式原型（避免默认 32 位 int 转换导致溢出/传参错误） ----
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.DWORD, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL

# ---- SendInput ----
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_C = 0x43


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT


def _mk_key(vk: int, up: bool) -> _INPUT:
    i = _INPUT()
    i.type = INPUT_KEYBOARD
    i.ki.wVk = vk
    i.ki.dwFlags = KEYEVENTF_KEYUP if up else 0
    return i


def send_ctrl_c() -> bool:
    """SendInput 注入 Ctrl+C（全局生效，可在任意线程调用）。"""
    try:
        seq = (_INPUT * 4)(
            _mk_key(VK_CONTROL, False),
            _mk_key(VK_C, False),
            _mk_key(VK_C, True),
            _mk_key(VK_CONTROL, True),
        )
        n = user32.SendInput(4, seq, ctypes.sizeof(_INPUT))
        return n == 4
    except Exception:
        log.exception("SendInput Ctrl+C 失败")
        return False


# ---- RegisterHotKey ----
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HWND_MESSAGE = wintypes.HWND(-3)

_NAMED_KEYS = {
    "esc": 0x1B, "space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09,
    "backspace": 0x08, "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "right": 0x27,
    "up": 0x26, "down": 0x28, "capslock": 0x14,
}


def parse_combo(combo: str) -> tuple[int, int] | None:
    """解析 'ctrl+shift+v' 式热键为 (modifiers, vk)，非法返回 None。"""
    parts = [p.strip().lower() for p in (combo or "").split("+") if p.strip()]
    mods, key = 0, None
    for p in parts:
        if p == "ctrl":
            mods |= MOD_CONTROL
        elif p == "alt":
            mods |= MOD_ALT
        elif p == "shift":
            mods |= MOD_SHIFT
        elif p == "win":
            mods |= MOD_WIN
        elif key is None:
            if len(p) == 1 and p.isalpha():
                key = ord(p.upper())
            elif len(p) == 1 and p.isdigit():
                key = ord(p)
            elif p.startswith("f") and p[1:].isdigit() and 1 <= int(p[1:]) <= 24:
                key = 0x6F + int(p[1:])
            else:
                key = _NAMED_KEYS.get(p)
        else:
            return None
    if key is None:
        return None
    return mods, key


class HotkeyError(Exception):
    """热键无法注册（组合键非法 / 已被占用 / 消息窗口创建失败）。"""


class HotkeyThread(threading.Thread):
    """独立线程 + 消息窗口 + RegisterHotKey，WM_HOTKEY 触发回调。

    注册结果通过 ready 事件同步给启动方：start() 后调用 wait_ready()，再读 error。"""

    def __init__(self, combo: str, on_trigger, hotkey_id: int):
        super().__init__(daemon=True, name=f"hotkey-{hotkey_id}")
        self._combo = combo
        self._on_trigger = on_trigger
        self._hid = hotkey_id
        self._hwnd = None
        self._stop_event = threading.Event()
        self._ready = threading.Event()
        self._error = None

    @property
    def error(self):
        return self._error

    def wait_ready(self, timeout: float) -> bool:
        """等待注册流程结束（成功进入消息循环，或失败退出）。"""
        return self._ready.wait(timeout)

    def run(self):
        try:
            self._register_and_loop()
        except HotkeyError as e:
            self._error = str(e)
            log.warning("热键未注册: %s", e)
        except Exception as e:
            self._error = f"热键线程异常: {e}"
            log.exception("热键线程异常")
        finally:
            self._cleanup()
            self._ready.set()

    def _register_and_loop(self):
        parsed = parse_combo(self._combo)
        if parsed is None:
            raise HotkeyError(f"无法解析热键: {self._combo}")
        mods, vk = parsed
        self._hwnd = user32.CreateWindowExW(
            0, "STATIC", "translator-hotkey", 0,
            0, 0, 0, 0, HWND_MESSAGE, None, None, None,
        )
        if not self._hwnd:
            raise HotkeyError("创建热键消息窗口失败")
        # 消息窗口归属本线程，必须在创建它的线程里注册
        if not user32.RegisterHotKey(self._hwnd, self._hid, mods | MOD_NOREPEAT, vk):
            raise HotkeyError(f"热键注册失败（可能被其他程序占用）: {self._combo}")
        log.info("全局热键已注册: %s", self._combo)
        self._ready.set()
        msg = wintypes.MSG()
        while not self._stop_event.is_set():
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r <= 0:  # WM_QUIT 或出错
                break
            if msg.message == WM_HOTKEY and msg.wParam == self._hid:
                try:
                    self._on_trigger()
                except Exception:
                    log.exception("热键回调异常")

    def _cleanup(self):
        """注销热键并销毁消息窗口（只能在本线程执行）。"""
        if self._hwnd:
            try:
                user32.UnregisterHotKey(self._hwnd, self._hid)
                user32.DestroyWindow(self._hwnd)
            except Exception:
                pass
            self._hwnd = None

    def stop(self):
        if self.ident is None:  # 从未 start()
            return
        # 等消息队列建立后再投递 WM_QUIT，否则投递失败、线程会一直阻塞在 GetMessage
        self._ready.wait(2.0)
        self._stop_event.set()
        user32.PostThreadMessageW(self.ident, WM_QUIT, 0, 0)
        if self.is_alive():
            self.join(timeout=2)