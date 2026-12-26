# etra 本地翻译服务

提供英译中、英语词典和英文音频转写。桌面端可按需启动服务，Android 端独立运行。以下命令均在 `services/backend` 下执行，推荐使用 Python 3.13。

## 安装与准备资源

```powershell
python -m pip install -r requirements.txt
python scripts/test_unit.py
```

仓库不包含词典和模型。按需运行下列命令，下载后可离线使用。只准备词典时，脚本仅依赖 Python 标准库。

| 功能与来源 | 准备命令 | 本地位置 |
| --- | --- | --- |
| [ECDICT 词典](https://github.com/skywind3000/ECDICT/releases/tag/1.0.28) | `python scripts/download_models.py --only ecdict` | `data/ecdict.db` |
| [Whisper small 英语转写](https://huggingface.co/Systran/faster-whisper-small) | `python scripts/download_models.py --only whisper` | `models/faster-whisper-small/` |
| [OPUS-MT 英译中](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh) | `python scripts/download_models.py --only opus` | `models/opus-mt-en-zh-ct2/` |

首次转换 OPUS-MT 前请执行 `python -m pip install -r requirements-convert.txt`。不带 `--only` 的 `python scripts/download_models.py` 会准备全部资源。转换成功后可删除 `models/opus-mt-en-zh-raw/`，翻译推理使用 CTranslate2。

服务默认自动选择设备。Windows 优先复用当前 Python 或桌面环境中的 CUDA 12 和 cuDNN 9。独立部署缺少这些运行库时可安装 `requirements-gpu.txt`，也可以通过 `LIBRARY_CUDA_DLL_DIR` 指定 DLL 目录。使用 `LIBRARY_DEVICE=cpu` 可禁用 GPU。

## 独立运行与验证

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

桌面端已经启动服务时无需重复运行。健康检查为 `GET /api/health`，接口描述见 `/openapi.json`。其他业务请求需要在 `X-API-Key` 传入与 `LIBRARY_API_KEY` 一致的值。默认示例密钥仅用于本机开发，请勿将服务暴露到公网。浏览器跨域调试可使用 `LIBRARY_CORS_ORIGINS` 指定来源，多个来源用逗号隔开。

单元测试无需启动服务。缺少词典时测试使用内存样本，缺少分词器时使用简化输入检查分块逻辑。准备完词典和翻译模型并启动服务后，可另开终端运行 `python scripts/smoke_test.py` 和 `python scripts/test_incremental.py` 检查真实接口。缺少必需资源时，接口返回 HTTP 503 和准备命令。
