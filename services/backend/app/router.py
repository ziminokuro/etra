import io
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import BinaryIO

from . import config
from .dict_lookup import DictLookup
from .models.asr import ASR
from .models.translator import Translator

_AUTO_DICT = re.compile(r"[a-zA-Z][a-zA-Z'-]*(?: +[a-zA-Z'-]+)?")
_ALLOWED_AUDIO = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".oga", ".aac", ".opus"}


class _LRUCache:
    def __init__(self, limit: int):
        self.limit = max(0, limit)
        self._data: OrderedDict[tuple[str, str], dict] = OrderedDict()
        self._lock = threading.Lock()  # 同步端点跑在线程池里，get/put 会并发

    def get(self, key):
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                return self._data[key]
            return None

    def put(self, key, value: dict):
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.limit:
                self._data.popitem(last=False)

    def clear(self):
        with self._lock:
            self._data.clear()

    def __len__(self):
        with self._lock:
            return len(self._data)


class Engine:
    def __init__(self):
        self.lookup = DictLookup()
        self.translator = Translator()
        self.asr = ASR()
        self.translate_cache = _LRUCache(config.CACHE_LIMIT)
        self._sess_cache = {}
        self._sess_lock = threading.Lock()
        self._switch_lock = threading.Lock()

    def switch_translation_model(self, directory: str, require_cuda: bool) -> dict:
        from .model_check import validate_model

        # 试译期间旧模型继续服务。只在验证成功后替换引用，不动词典和 ASR。
        with self._switch_lock:
            candidate, report = validate_model(
                directory, require_cuda=require_cuda or self.translator._device_name == "cuda"
            )
            with self._sess_lock:
                self.translator = candidate
                self.translate_cache = _LRUCache(config.CACHE_LIMIT)
                self._sess_cache.clear()
            return report

    # ---- 词典 ----
    def _require_dictionary(self):
        if not self.lookup.is_ready():
            raise config.MissingResource(
                "缺少本地词典，请在 services/backend 下运行 "
                "python scripts/download_models.py --only ecdict"
            )

    def dict_query(self, word: str):
        self._require_dictionary()
        return self.lookup.query(word)

    def dict_suggest(self, prefix: str, limit: int = 10):
        self._require_dictionary()
        return self.lookup.suggest(prefix, limit)

    # ---- 翻译自动分派 ----
    def translate(self, text: str, mode: str = "auto") -> dict:
        text = (text or "").strip()
        if not text:
            return {"error": "empty text", "output": ""}
        # 返回值已保留 input，直接引用原字符串，省掉长文本拼接、编码和 SHA-256。
        key = (mode, text)
        # 切换前已开始的请求只能回填旧缓存。
        cache = self.translate_cache
        hit = cache.get(key)
        if hit is not None:
            return hit
        result = self._dispatch(text, mode)
        cache.put(key, result)
        return result

    def _dispatch(self, text: str, mode: str) -> dict:
        if mode == "dict":
            self._require_dictionary()
        if mode == "dict" or (mode == "auto" and _AUTO_DICT.fullmatch(text) and self.lookup.is_ready()):
            words = text.split()
            entries = []
            for word in words:
                entry = self.lookup.query(word)
                if not entry:
                    break  # 任一词未收录，整段只推理一次
                entries.append(self._entry(entry))
            else:
                return {
                    "mode": "dict",
                    "input": " ".join(words) if mode == "auto" else text,
                    "output": "\n".join(e["translation"] for e in entries if e["translation"]),
                    "entries": entries,
                }
        return {"mode": "model", "input": text, "output": self.translator.translate(text)}

    # ---- 渐进式实时翻译（流式英文文本：每个 partial 提交即返回实时中文） ----
    def incremental(self, text: str, session_id: str = "", reset: bool = False) -> dict:
        text = (text or "").strip()
        session_id = session_id or "default"
        result = {"session": session_id, "input": text, "translation": "", "reset": reset}
        with self._sess_lock:
            if reset:
                self._sess_cache.pop(session_id, None)
                return result
            if not text:
                return result
            cache = self._sess_cache.setdefault(session_id, {})
            if len(self._sess_cache) > 256:
                for key in list(self._sess_cache)[:-128]:
                    del self._sess_cache[key]
            out = cache.get(text)
        if out is None:
            out = self.translator.translate(text)  # 推理期间不阻塞其他会话或 reset
            with self._sess_lock:
                if self._sess_cache.get(session_id) is cache:  # 旧结果不能写入重置后的会话
                    cache[text] = out
                    if len(cache) > 64:
                        for key in list(cache)[:32]:
                            del cache[key]
        result["translation"] = out
        return result

    @staticmethod
    def _entry(e: dict) -> dict:
        return {
            "word": e["word"],
            "phonetic": e.get("phonetic"),
            "translation": e.get("translation"),
            "pos": e.get("pos"),
            "tags": e.get("tag"),
            "frq": e.get("frq"),
            "bnc": e.get("bnc"),
            "exchange": e.get("exchange"),
            "detail": e.get("detail"),
        }

    # ---- 语音识别 ----
    def transcribe(
        self, filename: str, data: BinaryIO | bytes, quality: str = "default", translate: bool = False
    ) -> dict:
        ext = Path(filename or "").suffix.lower()
        if ext not in _ALLOWED_AUDIO:
            raise ValueError(f"unsupported audio type '{ext}', allowed: {sorted(_ALLOWED_AUDIO)}")
        # PyAV 可以直接解码 UploadFile 的文件流，避免再次读入内存、哈希和写临时文件。
        audio = io.BytesIO(data) if isinstance(data, bytes) else data
        translator = self.translator
        result = self.asr.transcribe(audio, quality=quality)
        if translate:
            segments = result["segments"]
            texts = [seg["text"] for seg in segments] + [result["text"]]
            translations = translator.translate_many(texts)
            result["translation"] = translations[-1]
            for seg, part in zip(segments, translations[:-1], strict=True):
                seg["translation"] = part
        return result


engine = Engine()


def status_dict() -> dict:
    translator = engine.translator
    return {
        "dict": {
            "ready": engine.lookup.is_ready(),
            "path": config.ECDICT_DB.name,
        },
        "asr": {
            "model": config.WHISPER_MODEL_NAME,
            "ready": engine.asr.is_ready(),
            "loaded": engine.asr._model is not None,
            "device": getattr(engine.asr, "_device_name", ""),
        },
        "translator": {
            "model": Path(translator.model_dir).name,
            "ready": translator.is_ready(),
            "loaded": translator._worker is not None,
            "device": translator._device_name,
        },
        "caches": {
            "translate_entries": len(engine.translate_cache),
        },
    }
