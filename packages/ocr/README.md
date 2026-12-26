# etra 英文图片识别

桌面端通过 `ocr.py` 调用 RapidOCR，也可以在本目录独立运行。Python 3.13 使用 RapidOCR 3.8.4 随包提供的 PP-OCRv4 模型。

```powershell
python -m pip install -r requirements.txt
python ocr.py test.png
python ocr.py "images/**/*.png" --min-score 0.6 --keep-mixed -o result.txt
```

`test.png` 是仅含 `EnglishOCR Test 2026` 的合成样图。默认保留英文、数字和常见标点，`--keep-mixed` 会保留含英文的整行原文。默认使用 CPU，配置好支持 CUDA 的 ONNX Runtime 后可加 `--cuda`。
