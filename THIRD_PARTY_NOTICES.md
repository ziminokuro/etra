# 第三方资源

[MIT 许可](LICENSE)适用于 etra 的原创代码。模型权重、词典数据、运行库与第三方声明各自保留原有许可。使用构建脚本生成或分发安装包时，请一并核对实际使用版本的条款。

## 仓库内的材料

Android 的 [sources.txt](apps/android/assets/sources.txt) 记录了来源、作者、版本和模型处理方式。以下文件随源码保留，并用于 APK 内的许可页面。

| 组件 | 随附材料 |
| --- | --- |
| [ECDICT](https://github.com/skywind3000/ECDICT) | [许可声明](apps/android/assets/ECDICT.txt) |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | [许可声明](apps/android/assets/ORT.txt) · [第三方声明](apps/android/assets/ORT-notices.txt) |
| [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) 与 [RapidOCR](https://github.com/RapidAI/RapidOCR) | [PaddleOCR 许可](apps/android/assets/PaddleOCR.txt) · [RapidOCR 许可](apps/android/assets/RapidOCR.txt) · [英文识别字符表](apps/android/assets/chars.txt) |

## 单独获取的资源

- 英译中使用 [Helsinki-NLP OPUS-MT en-zh](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh)。桌面端转换为 CTranslate2 格式，移动端使用 [ONNX 导出版本](https://huggingface.co/onnx-community/opus-mt-en-zh)，调整输出层量化、嵌入表及分词格式。模型署名见 [sources.txt](apps/android/assets/sources.txt)。
- 英文听写可选用 [faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small)。语音合成依赖 [GSV-TTS-Lite](https://pypi.org/project/gsv-tts-lite/)，请自行准备获得授权的权重和参考录音。
- 依赖版本与来源见[桌面端依赖](apps/desktop/requirements.txt)、[后端依赖](services/backend/requirements.txt)、[OCR 依赖](packages/ocr/requirements.txt)、[Android 构建依赖](apps/android/requirements-build.txt)和[资源下载脚本](apps/android/tools/fetch.py)。
