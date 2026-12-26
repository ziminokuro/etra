# etra Windows

在 Windows 上使用 64 位 Python 3.13。下列 PowerShell 命令从仓库根目录运行。桌面程序和后端可以共用同一套 Python、PyTorch 和 CUDA 运行库。

## 安装与启动

1. 安装匹配的 PyTorch 和 torchaudio。已有对应版本可以跳过。使用支持 CUDA 12.8 的 NVIDIA 环境时运行以下命令。

   ```powershell
   py -3.13 -m pip install torch==2.11.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu128
   ```

   没有 NVIDIA 驱动时，可将索引地址换成 `https://download.pytorch.org/whl/cpu`。在检测到 NVIDIA 驱动的机器上，启动器会验证 CUDA 运行库、设备和实际计算。

2. 安装桌面依赖和后端转换工具，准备词典与英译中模型。

   ```powershell
   py -3.13 -m pip install -r apps/desktop/requirements.txt -r services/backend/requirements-convert.txt
   py -3.13 services/backend/scripts/download_models.py --only ecdict opus
   ```

   转换依赖已包含后端运行依赖。需要英文听写时，另运行 `py -3.13 services/backend/scripts/download_models.py --only whisper`。各项下载来源和存放位置见[后端指南](../../services/backend/README.md)。

3. 确认启动器能找到兼容的解释器，再打开程序。

   ```powershell
   py -3.13 -E -B -X utf8 apps/desktop/launcher.py --check
   .\apps\desktop\run.bat
   ```

   如果使用自定义解释器，先将 `ETRA_PYTHON` 指向对应的 `python.exe`，并在同一个环境中安装依赖。启动器会检查 GSV-TTS-Lite 等运行库，朗读用的模型和录音可以稍后添加。

## 使用

- 开启「划词翻译」，选中英文即可查看释义。按 **F7** 框选截图。需要调节热键时打开「设置 → 常规」。
- 在「设置 → 翻译模型」选择包含 `model.bin`、词表和分词器的 CTranslate2 英译中目录。执行「检测兼容性」试译，然后保存。切回内置路径可点「恢复默认模型」后保存。热切换仅适用于桌面程序自己启动的本地服务。
- 默认服务地址为 `http://127.0.0.1:8000`，示例密钥只用于本机。指定了环境变量 `LIBRARY_API_KEY` 时，请在「设置 → 翻译服务」中填写相同的值。使用独立服务时关闭自动启动。不要将默认服务暴露在公网。
- OCR 默认在 CPU 上识别。翻译和转写的设备选择与 OCR 分开，参见[识别模块](../../packages/ocr/README.md)。

## 可选朗读

将自己有权使用的 GSV-TTS-Lite 模型放入 `apps/desktop/tts/models/`，或在「设置 → 语音朗读」指定模型目录。默认目录需要 `chinese-hubert-base/`、`g2p/`、`sv/`、`s1v3.ckpt` 和 `s2Gv2ProPlus.pth`。如启用其他功能或权重，请按对应模型的要求补充资源。

在「音色管理」添加参考录音，选定音色并开启朗读，按 **F8** 朗读选区。也可在 `tts/examples/` 放置自己的 `speaker.wav`、`prompt.wav` 和可选的 UTF-8 文本 `prompt.txt`，用作本地示例音色。

设置使用 Windows 当前用户的 `etra/etra` 配置项。参考音频副本位于 `voice_refs/`，日志位于 `logs/`。分享日志前请检查其中的文本、路径和音色名称。

## 测试

以下命令在安装运行依赖后即可使用，无需个人录音或已下载的翻译权重。回归脚本会尝试注册 F7 和 F8，执行前请退出占用这两个热键的程序。

```powershell
Set-Location apps/desktop
py -3.13 -E -B -X utf8 -m unittest discover -s tests -p "test_*.py"
py -3.13 -E -B -X utf8 tests/regression.py --no-server --no-tts
```

运行 `py -3.13 -E -B -X utf8 tests/regression.py --isolated` 可使用随机本机端口进行完整联调。需提前准备词典、翻译和转写模型、朗读模型与可用音色，并在 `tts/examples/sample.ogg` 放入约 7 秒的 48 kHz 英语语音。此模式会读取本机配置，界面在 Qt 离屏模式下运行。
