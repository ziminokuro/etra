"""CTranslate2 设备选择（ASR / 翻译模型共用）。"""
from ..config import load_ctranslate2


def pick_device(pref: str) -> str:
    """GPU 优先；pref 显式指定 cuda/cpu 时照办，检测失败回退 CPU。"""
    if pref in ("cuda", "cpu"):
        return pref
    try:
        if load_ctranslate2().get_cuda_device_count() > 0:
            return "cuda"
    except Exception:
        pass
    return "cpu"
