"""告诉 Windows 任务栏显示 etra，并用本项目的入口重新启动。"""
import ctypes as c
import logging
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from uuid import UUID

from ui.theme import BRAND

_APP_ID = "etra.Desktop.Translator"
_LOG = logging.getLogger("app.taskbar")
_GUID = c.c_ubyte * 16
_STORE = _GUID.from_buffer_copy(UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le)
_APP_KEY = _GUID.from_buffer_copy(UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le)


class _PropertyKey(c.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]


class _StringVariant(c.Structure):
    # PROPVARIANT 的 VT_LPWSTR 和 VT_EMPTY 两种形式。SetValue 会复制字符串。
    _fields_ = [("vt", c.c_ushort), ("reserved", c.c_ushort * 3),
                ("text", c.c_wchar_p), ("padding", c.c_void_p)]


def set_process_id():
    try:
        c.OleDLL("shell32").SetCurrentProcessExplicitAppUserModelID(c.c_wchar_p(_APP_ID))
    except OSError:
        _LOG.exception("无法设置任务栏应用标识")


def set_window_identity(hwnd, *, clear=False):
    """首次显示前设置窗口属性，退出时在 HWND 销毁前释放。"""
    store = c.c_void_p()
    try:
        c.OleDLL("shell32").SHGetPropertyStoreForWindow(
            wintypes.HWND(hwnd), c.byref(_STORE), c.byref(store)
        )
        # IPropertyStore 继承 IUnknown，方法 2 为 Release，6 为 SetValue。
        release = c.WINFUNCTYPE(c.c_ulong)(2, "Release")
        set_value = c.WINFUNCTYPE(c.HRESULT, c.POINTER(_PropertyKey),
                                 c.POINTER(_StringVariant))(6, "SetValue")
        try:
            ui = Path(__file__).resolve().parent
            cmd = subprocess.list2cmdline([sys.executable, "-E", str(ui.parent / "launcher.py")])
            # RelaunchCommand、RelaunchIconResource、RelaunchDisplayNameResource、ID。
            # ID 放最后，Shell 据此将窗口与显示信息关联。
            for pid, text in ((2, cmd), (3, f"{ui / 'etra.ico'},0"), (4, BRAND), (5, _APP_ID)):
                value = _StringVariant() if clear else _StringVariant(vt=31, text=text)
                set_value(store, c.byref(_PropertyKey(_APP_KEY, pid)), c.byref(value))
        finally:
            release(store)
    except OSError:
        _LOG.exception("无法更新任务栏窗口信息")
