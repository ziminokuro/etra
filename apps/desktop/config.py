"""应用配置（QSettings 持久化，Windows 下存于注册表）。"""
import json
import logging
import sys
from pathlib import Path

from PySide6.QtCore import QSettings

from launcher import BACKEND, ROOT, console_python

log = logging.getLogger("app.config")

TTS_DIR = ROOT / "tts"                           # 本地模型和自备参考音频

DEFAULT_SERVER_URL = "http://127.0.0.1:8000"
DEFAULT_API_KEY = "dev-key-change-me"
DEFAULT_ENLIBERY_DIR = str(BACKEND)
DEFAULT_ENLIBERY_PY = str(console_python(sys.executable))
_LEGACY_DESKTOP_PY = ROOT / ".venv" / "Scripts" / "python.exe"
_LEGACY_ENLIBERY_PY = Path(DEFAULT_ENLIBERY_DIR) / ".venv" / "Scripts" / "python.exe"
DEFAULT_TTS_MODELS_DIR = str(TTS_DIR / "models")


def _setting(key, default):
    """普通设置沿用原注册表键。特殊的路径校验与音色列表单独处理。"""
    def read(cfg):
        value = cfg._qs.value(key, default)
        if isinstance(default, bool):
            return str(value).lower() in ("1", "true", "yes", "on")
        if value is None:
            return default
        try:
            return type(default)(value)
        except (TypeError, ValueError):
            return default

    def write(cfg, value):
        cfg._qs.setValue(key, default if value is None else value)

    return property(read, write)


class AppConfig:
    selection_enabled = _setting("selection_enabled", True)
    voice_enabled = _setting("voice_enabled", False)
    capture_hotkey = _setting("capture_hotkey", "f7")
    tts_hotkey = _setting("tts_hotkey", "f8")

    server_url = _setting("server_url", DEFAULT_SERVER_URL)
    api_key = _setting("api_key", DEFAULT_API_KEY)
    enlibery_auto_start = _setting("enlibery_auto_start", True)
    enlibery_dir = _setting("enlibery_dir", DEFAULT_ENLIBERY_DIR)
    translation_model_dir = _setting("translation_model_dir", "")

    @property
    def enlibery_python(self) -> str:
        # 旧版设置页会保存当时的默认路径。仅在旧环境移除后回退，不改写用户配置。
        path = self._qs.value("enlibery_python") or DEFAULT_ENLIBERY_PY
        if Path(path) in (_LEGACY_ENLIBERY_PY, _LEGACY_DESKTOP_PY) and not Path(path).is_file():
            return DEFAULT_ENLIBERY_PY
        return str(path)

    @enlibery_python.setter
    def enlibery_python(self, value: str):
        self._qs.setValue("enlibery_python", value or DEFAULT_ENLIBERY_PY)

    ocr_min_score = _setting("ocr_min_score", 0.5)
    ocr_use_cuda = _setting("ocr_use_cuda", False)
    current_voice = _setting("current_voice", "")
    tts_use_bert = _setting("tts_use_bert", False)
    tts_language = _setting("tts_language", "auto")
    tts_gpt_path = _setting("tts_gpt_path", "")
    tts_sovits_path = _setting("tts_sovits_path", "")

    def __init__(self):
        self._qs = QSettings("etra", "etra")

    # ---- 命名音色配置 ----
    @property
    def voice_profiles(self) -> list:
        raw = self._qs.value("tts_voices", "")
        try:
            data = json.loads(raw) if raw else []
        except (TypeError, ValueError):
            data = []
        return [p for p in data if isinstance(p, dict)] if isinstance(data, list) else []

    def set_voice_profiles(self, profiles: list):
        self._qs.setValue("tts_voices", json.dumps(profiles or [], ensure_ascii=False))

    @property
    def tts_models_dir(self) -> str:
        raw = str(self._qs.value("tts_models_dir", DEFAULT_TTS_MODELS_DIR))
        if raw == DEFAULT_TTS_MODELS_DIR or (raw.strip() and Path(raw).is_dir()):
            return raw
        log.warning("tts_models_dir 无效(%s)，改用默认 %s", raw, DEFAULT_TTS_MODELS_DIR)
        self._qs.setValue("tts_models_dir", DEFAULT_TTS_MODELS_DIR)
        return DEFAULT_TTS_MODELS_DIR

    @tts_models_dir.setter
    def tts_models_dir(self, v: str):
        self._qs.setValue("tts_models_dir", v)
