"""同一套英译中检查供隔离探测和正式切换使用。"""
import json
import re
import sys
from pathlib import Path

from . import config
from .models._device import pick_device
from .models.translator import Translator

SAMPLE = "The weather is good today."


def validate_model(directory: str, *, require_cuda=False):
    path = Path(directory)
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("请选择存在的模型目录。")
    if not (path / "model.bin").is_file():
        raise ValueError("没有找到 model.bin，请选择 CTranslate2 模型所在的目录。")
    if not any((path / name).is_file() for name in ("tokenizer.json", "source.spm", "tokenizer_config.json")):
        raise ValueError("缺少翻译分词器。请检查 tokenizer.json 或配套的 SentencePiece 文件。")
    device = pick_device(config.DEVICE)
    candidate = Translator(model_dir=str(path), device=device)
    result = candidate.translate(SAMPLE)
    if (require_cuda or device == "cuda") and candidate._device_name != "cuda":
        raise RuntimeError("模型未能使用 CUDA 推理，已阻止切换到 CPU。")
    if not re.search(r"[\u3400-\u9fff]", result):
        raise ValueError("试译未产生中文，请检查翻译方向和分词器。")
    return candidate, {"model": path.name, "device": candidate._device_name,
                       "source": SAMPLE, "output": result}


if __name__ == "__main__":
    try:
        _, report = validate_model(sys.argv[1])
    except Exception as exc:
        print(json.dumps({"error": str(exc) or type(exc).__name__}))
        sys.exit(1)
    print(json.dumps(report))
