"""旧版安装入口保留为只读检查。兼容逻辑已移入项目，无需修改 site-packages。"""
import sys
from pathlib import Path


def prepare():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.config import load_ctranslate2

    ct2 = load_ctranslate2()
    from faster_whisper import WhisperModel

    if ct2.__version__ != "4.8.1" or not (ct2.Translator and ct2.models.Whisper and WhisperModel):
        raise RuntimeError("需要包含原生推理扩展的 CTranslate2 4.8.1")
    if {"torch", "transformers", "ctranslate2.converters", "ctranslate2.specs"}.intersection(sys.modules):
        raise RuntimeError("CTranslate2 导入了额外的模型转换依赖")
    print(f"CTranslate2 {ct2.__version__} OK")


if __name__ == "__main__":
    prepare()
