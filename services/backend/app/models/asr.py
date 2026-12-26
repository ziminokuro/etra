import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from .. import config
from ._device import pick_device

logger = logging.getLogger("library.asr")

_QUALITY = {
    "fast": {"beam_size": 1, "best_of": 2, "condition_on_previous_text": False},
    "default": {"beam_size": 5, "best_of": 5},
    "accurate": {"beam_size": 5, "best_of": 5, "temperature": (0.0, 0.2)},
}


@dataclass
class ASR:
    model_name: str = config.WHISPER_MODEL_NAME
    model_dir: str = str(config.WHISPER_MODEL_DIR)
    device: str = config.DEVICE
    compute_type: str = "int8"
    language: str = "en"

    _model: "object | None" = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _device_name: str = ""

    def is_ready(self) -> bool:
        return all((Path(self.model_dir) / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json"))

    def load(self):
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            if not self.is_ready():
                raise config.MissingResource(
                    "缺少本地语音识别模型，请在 services/backend 下运行 "
                    "python scripts/download_models.py --only whisper"
                )
            from concurrent.futures import ThreadPoolExecutor

            config.load_ctranslate2()  # faster_whisper 导入时会立即引用 CT2
            from faster_whisper import WhisperModel
            from faster_whisper.vad import get_vad_model

            device = pick_device(self.device)
            source = self.model_dir
            logger.info("loading faster-whisper %s on %s (%s)", source, device, self.compute_type)
            # 每次转写都启用 VAD。首次加载时并行初始化其缓存，避免串行等待 ONNX 和 Whisper。
            with ThreadPoolExecutor(max_workers=1) as pool:
                vad = pool.submit(get_vad_model)
                try:
                    model = WhisperModel(source, device=device, compute_type=self.compute_type)
                except Exception as e:
                    if device == "cpu" and self.compute_type == "int8":
                        raise
                    logger.warning("whisper load on %s failed (%s); falling back to cpu", device, e)
                    model = WhisperModel(source, device="cpu", compute_type="int8")
                    device = "cpu"
                vad.result()
            self._device_name = device
            self._model = model
            logger.info("whisper %s ready on %s", source, device)

    def transcribe(self, audio: str | BinaryIO, quality: str = "default") -> dict:
        self.load()
        segments_iter, info = self._model.transcribe(
            audio,
            language=self.language,
            vad_filter=True,
            **_QUALITY.get(quality, _QUALITY["default"]),
        )
        segments = [
            {"start": round(seg.start, 3), "end": round(seg.end, 3), "text": seg.text.strip()}
            for seg in segments_iter
        ]
        return {
            "language": info.language,
            "language_probability": round(info.language_probability, 4),
            "segments": segments,
            "text": " ".join(seg["text"] for seg in segments).strip(),
        }
