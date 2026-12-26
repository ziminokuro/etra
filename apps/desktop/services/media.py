"""图片和音频任务。在工作线程打开文件，输入和返回值都不包含控件或 QPixmap。"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage


def translate_image(ocr, client, source: QImage | str, preview_size=None):
    img = QImage(source) if isinstance(source, str) else source
    if img.isNull():
        raise ValueError(f"无法读取图片：{source}")
    preview = None
    if preview_size is not None:
        preview = img.scaled(preview_size, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    text = " ".join(ocr.ocr_image(img)).strip()
    if not text:
        return "", "", preview
    result = client.translate(text, "auto")
    return text, result.get("output", ""), preview


def transcribe_file(client, path: str, quality: str):
    file = Path(path)
    with file.open("rb") as stream:
        return client.transcribe(file.name, stream, quality, True)
