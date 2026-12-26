# etra Android

适用于 Android 8.0 及以上的离线英译中工具。可以在阅读应用中选词、从系统分享截图，或直接在当前屏幕框选英文。翻译和文字识别都在手机上运行，无需连接电脑或 Google Play 服务。支持 arm64-v8a、armeabi-v7a 和 x86_64。

## 在手机上使用

| 操作 | 使用方法 |
| --- | --- |
| 划词 | 长按英文，点系统菜单或「更多」中的「etra 翻译」。也可以把选中的文本分享给 etra。 |
| 截图 | 把图片分享给「etra 截图翻译」，或在首页选择图片。轻点识别框翻译单行。拖出选区可以重新识别。 |
| 单击悬浮球 | 定格当前屏幕，拖框选取英文。松手显示译文，拖动卡片顶部可以移位。按返回键或轻点画面取消。 |
| 双击悬浮球 | 翻译剪贴板里第一条文本，应用仅在本次操作时读取。 |
| 长按悬浮球 | 进入快捷菜单，管理智能划词或关闭悬浮球。 |

悬浮球闲置 5 秒后自动贴边半隐藏，点击露出的部分就能操作。首页右上角的「设置与说明」可调整大小、不透明度和自动隐藏。Android 10 起，框选时会向系统申请避让左上方 200 dp 范围内的返回手势。若系统仍优先返回，可从边缘稍靠内向右拖，或从右下向左上框选。

单词优先查询本地词典，整句使用 OPUS-MT。每次最多 3000 个字符。识别以清晰、正向的横排英文为主。朗读使用手机安装的离线英语语音引擎和语音包。

## 可选权限和数据处理

首页的「开启悬浮球」提供两种方式。系统选词、分享图片和首页翻译均可在不开启悬浮球时使用。

- **解锁即用**适用于 Android 11 及以上。启用对应的无障碍服务后，应用可以按需截图。服务本身不订阅操作事件，不遍历控件树。熄屏时隐藏悬浮球，解锁后恢复。授权持续有效，直到用户或系统停用。
- **屏幕共享**使用系统的悬浮窗和屏幕共享授权。熄屏后如果系统终止了共享会话，再次使用时需重新授权。具体行为请参阅 [Android 屏幕共享说明](https://developer.android.com/media/grow/media-projection#status_bar_chip_and_auto_stop)。

确认框选后会读取一帧完整画面，可能包含个人信息。只有选区进入 OCR，画面不写入文件。受保护的页面可能拒绝截图。浮窗译文不写入最近记录。普通翻译最近 20 条记录仅保留在进程内，可在设置中关闭。收藏保存在手机上。

**智能划词**默认关闭，需单独启用无障碍服务。开启后，应用会在选区发生变化时访问当前控件的文字和位置，跳过密码控件和系统标记为敏感的控件。在其他应用里选中英文，再点蓝色「翻译」按钮。部分应用不提供可用选区，建议使用剪贴板或框选。可在系统无障碍设置中随时停用两项服务。

## 首次构建

在 Windows 上准备 PowerShell 7、JDK 21、64 位 Python 3.11 至 3.13（推荐 3.13）、Android SDK Platform 34 和 Build Tools 34.0.0。将 JDK 的 bin 目录加入 PATH。若 Android SDK 位于默认目录 `%LOCALAPPDATA%\Android\Sdk` 之外，请设置 `ANDROID_HOME`。

以下命令从仓库根目录执行。使用独立 Python 环境可避免与桌面版依赖冲突。

```powershell
Set-Location apps/android
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-build.txt
./build.ps1 -Prepare
```

第一次准备资源需要联网，之后可在本目录直接运行 `./build.ps1`。安装包输出至 `dist/etra-0.5.2-test.apk`。如已安装 Android Platform Tools，可连接自己的测试手机运行 `adb install -r dist/etra-0.5.2-test.apk`。

脚本为本地调试生成 `.local/debug.keystore`，仅供测试。保持该文件可沿用同一测试签名。不同密钥签名的 APK 无法直接覆盖安装。请勿上传密钥、将测试签名用于正式发布，或在尚未备份数据时卸载已有应用。

### 资源准备流程

1. [fetch.py](tools/fetch.py) 下载 ONNX 模型、词表、R8 和 ONNX Runtime Android。优先复用仓库内 `services/backend` 的 ECDICT 词典及匹配的 `source.spm`，缺失时会单独获取。无需预先安装桌面应用或语音模型。
2. [resources.py](tools/resources.py) 提取英文识别字符表，生成分块词典与分词数据。[mobile_model.py](tools/mobile_model.py) 为移动端转换编码器和解码器，复用量化嵌入表。
3. [package_apk.py](tools/package_apk.py) 按 [payload.json](tools/payload.json) 校验 13 项资源，生成只读索引并打包。缺少已生成资源时，可尝试复用本地上一份同版本 APK 中通过校验的内容。遇到摘要不匹配，请先核对模型版本、词典来源及生成环境。

如果只保留 Android 子目录，可将 ECDICT 的 SQLite 数据库放入 `build/ecdict.db`，或由脚本下载。首次构建依赖公开资源下载站点的可用性。脚本不会下载个人音色或访问设备数据。

## 验证

在 `apps/android` 内运行以下命令，对比索引版和原始数据的分词、解码与查词结果。

```powershell
javac -encoding UTF-8 -cp build/classes.jar -d build/index-test src/app/etra/Data.java tools/IndexSmoke.java
java -Xmx384m -cp 'build/index-test;build/classes.jar' app.etra.IndexSmoke dist/etra-0.5.2-test.apk
```

若要在桌面 JVM 运行真实模型测试，先完成完整资源构建，再补充桌面版 ONNX Runtime。OCR 测试会自行生成示例图片。

```powershell
python -E -B tools/fetch.py --jvm
javac -encoding UTF-8 -cp build/ort.jar -d build/smoke src/app/etra/Data.java src/app/etra/Translator.java src/app/etra/Ocr.java tools/Smoke.java tools/OcrSmoke.java
java -cp 'build/smoke;build/ort.jar' app.etra.Smoke
java -cp 'build/smoke;build/ort.jar' app.etra.OcrSmoke
```

## 实现与许可

应用使用原生 Java 视图和 AIDL。主进程负责悬浮球、选区、界面与查词。私有进程 `app.etra:inference` 负责截图转换、OCR 和神经翻译。浮窗翻译闲置约 25 秒、普通翻译闲置约 90 秒后会退出工作进程，熄屏时会提前释放资源。测量运行时内存应计入两个进程。

模型、词典及运行库另有各自许可。出处、作者和改动说明见 [sources.txt](assets/sources.txt)。许可文件与 ONNX Runtime 第三方声明保存在 [assets](assets/) 中，安装后可从「设置与说明」查看。
