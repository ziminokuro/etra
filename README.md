<p align="center">
  <img src="apps/android/res/drawable/etra.png" alt="etra" width="96" height="96">
</p>

<h1 align="center">etra</h1>

<p align="center">
  在 Windows 和 Android 上离线查词、划词翻译、框选英文截图。
</p>

<p align="center">
  <a href="apps/desktop/README.md">Windows 安装</a> ·
  <a href="apps/android/README.md">Android 构建</a> ·
  <a href="services/backend/README.md">本地 API</a> ·
  <a href="LICENSE">MIT</a>
</p>

## 选择平台

etra 目前支持**英语译成中文**。单词优先查本地英汉词典，句子交给 OPUS-MT。首次安装和准备模型需要联网，日常翻译可在设备上完成。

| | Windows | Android 8.0+ |
| --- | --- | --- |
| 阅读时查词 | 选中英文，在浮窗查看释义 | 使用系统选词菜单，或开启智能划词 |
| 看图翻译 | 按 F7 在屏幕上框选，也能打开图片 | 单击悬浮球框选，或分享截图给 etra |
| 其他操作 | 音频转写、选区朗读、切换翻译模型 | 双击悬浮球翻译剪贴板，长按打开菜单 |
| 运行方式 | Python 3.13 和本地服务，支持 NVIDIA GPU | 端侧推理，运行时无需电脑或 Google Play 服务 |

## 从源码开始

```powershell
git clone https://github.com/ziminokuro/etra.git
Set-Location etra
```

- **Windows** 按[桌面版指南](apps/desktop/README.md)安装依赖、准备词典和翻译模型，再运行 `apps/desktop/run.bat`。桌面版会自动启动本地服务。
- **Android** 按[安卓版指南](apps/android/README.md)准备 JDK 和 Android SDK，在 `apps/android` 下运行 `./build.ps1 -Prepare` 生成测试 APK。可以单独构建安卓版。
- **独立调用** [翻译服务](services/backend/README.md)提供 HTTP API。[英文 OCR](packages/ocr/README.md)也支持命令行识别。两者都可以单独使用。

## 目录

| 目录 | 内容 |
| --- | --- |
| [apps/desktop](apps/desktop/) | Windows 入口、Qt 界面、系统热键、语音朗读和桌面测试 |
| [apps/android](apps/android/) | 原生 Java 应用、独立推理进程、资源与 APK 构建脚本 |
| [services/backend](services/backend/) | FastAPI 服务、查词、神经翻译、转写和模型准备脚本 |
| [packages/ocr](packages/ocr/) | 桌面英文识别模块及独立命令行工具 |

## 隐私和贡献

桌面服务默认监听 `127.0.0.1:8000`。如果改用远程服务，提交给该服务的文本或音频会离开本机。Android 截图、无障碍和剪贴板的使用范围见[权限说明](apps/android/README.md#可选权限和数据处理)。

仓库只提供源码、界面资源、测试样图和构建说明。请将模型、录音、个人配置和签名密钥留在本机。提交改动前，请按对应目录的说明运行测试。报告问题时请附上平台、版本、复现步骤和已去除个人信息的报错。

## 许可

etra 原创代码采用 [MIT 许可](LICENSE)。随附的第三方材料、单独下载的依赖及模型按各自许可使用，详见[第三方说明](THIRD_PARTY_NOTICES.md)。
