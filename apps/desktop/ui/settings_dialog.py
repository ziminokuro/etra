"""设置对话框。"""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QTabWidget,
    QWidget,
)

from config import (
    DEFAULT_API_KEY,
    DEFAULT_ENLIBERY_DIR,
    DEFAULT_ENLIBERY_PY,
    DEFAULT_SERVER_URL,
    DEFAULT_TTS_MODELS_DIR,
)
from services.win32_input import parse_combo
from ui.model_page import ModelPage
from ui.voice_editor import VoiceManagerDialog
from ui.widgets import PathPicker


class SettingsDialog(QDialog):
    applied = Signal()
    voice_changed = Signal()
    profiles_changed = Signal()
    server_changed = Signal()

    def __init__(self, cfg, parent=None, *, server_manager=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("设置")
        self.setMinimumWidth(520)
        self._active_profile = self._selected_profile()
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        # ---- 翻译服务 ----
        svc = QGroupBox("本地翻译服务")
        self._server_url = QLineEdit(cfg.server_url)
        self._server_url.setPlaceholderText(DEFAULT_SERVER_URL)
        self._api_key = QLineEdit(cfg.api_key)
        self._api_key.setPlaceholderText(DEFAULT_API_KEY)
        self._api_key.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self._auto_start = QCheckBox("启动时自动启动本地服务（未运行时）")
        self._auto_start.setChecked(cfg.enlibery_auto_start)
        self._enlibery_dir = PathPicker(cfg.enlibery_dir, directory=True, placeholder=DEFAULT_ENLIBERY_DIR)
        self._enlibery_py = PathPicker(cfg.enlibery_python, placeholder=DEFAULT_ENLIBERY_PY)
        f = QFormLayout(svc)
        f.addRow("服务地址", self._server_url)
        f.addRow("API Key", self._api_key)
        f.addRow("", self._auto_start)
        f.addRow("后端目录", self._enlibery_dir)
        f.addRow("后端 Python", self._enlibery_py)

        # ---- 快捷键 ----
        cap = QGroupBox("全局热键")
        self._cap_hotkey = QLineEdit(cfg.capture_hotkey)
        self._cap_hotkey.setPlaceholderText("f7")
        f = QFormLayout(cap)
        f.addRow("截图热键", self._cap_hotkey)
        self._hotkey = QLineEdit(cfg.tts_hotkey)
        self._hotkey.setPlaceholderText("f8")
        f.addRow("朗读热键", self._hotkey)
        f.addRow("", QLabel("可输入 F7、Ctrl+Shift+V 等组合，留空关闭该热键。"))

        # ---- 语音朗读 ----
        voice = QGroupBox("语音朗读 (GSV-TTS-Lite)")
        self._models_dir = PathPicker(cfg.tts_models_dir, directory=True, placeholder=DEFAULT_TTS_MODELS_DIR)
        voice_row = QHBoxLayout()
        self._voice_combo = QComboBox()
        self._voice_mgr_btn = QPushButton("音色管理...")
        self._voice_mgr_btn.clicked.connect(self._open_voice_manager)
        voice_row.addWidget(self._voice_combo, 1)
        voice_row.addWidget(self._voice_mgr_btn)
        self._use_bert = QCheckBox("使用 BERT 提升韵律（需联网下载 chinese-roberta 模型）")
        self._use_bert.setChecked(cfg.tts_use_bert)
        self._lang = QComboBox()
        for k, v in [("auto", "自动检测"), ("en", "英语"), ("zh", "中文"), ("ja", "日语")]:
            self._lang.addItem(v, k)
        idx = self._lang.findData(cfg.tts_language)
        self._lang.setCurrentIndex(max(0, idx))
        voice_hint = QLabel("首次使用请在「音色管理」中添加有权使用的参考录音")
        voice_hint.setWordWrap(True)
        voice_hint.setStyleSheet("color: #888888; font-size: 11px;")
        f = QFormLayout(voice)
        f.addRow("模型目录", self._models_dir)
        self._gpt_path = PathPicker(
            cfg.tts_gpt_path,
            placeholder="留空 = 模型目录 s1v3.ckpt",
            file_filter="GPT 权重 (*.ckpt *.pth)",
        )
        self._sovits_path = PathPicker(
            cfg.tts_sovits_path,
            placeholder="留空 = 模型目录 s2Gv2ProPlus.pth",
            file_filter="SoVITS 权重 (*.pth)",
        )
        f.addRow("GPT 模型文件", self._gpt_path)
        f.addRow("SoVITS 模型文件", self._sovits_path)
        model_hint = QLabel("模型文件留空时用模型目录里的默认文件；换自训练/下载的权重可直接指定文件路径")
        model_hint.setWordWrap(True)
        model_hint.setStyleSheet("color: #888888; font-size: 11px;")
        f.addRow("", model_hint)
        f.addRow("当前音色", voice_row)
        f.addRow("", voice_hint)
        f.addRow("", self._use_bert)
        f.addRow("朗读语言", self._lang)
        self._refresh_voice_combo()

        # ---- OCR ----
        ocr_box = QGroupBox("图片识别 (OCR)")
        self._min_score = QDoubleSpinBox()
        self._min_score.setRange(0, 1)
        self._min_score.setSingleStep(0.05)
        self._min_score.setValue(cfg.ocr_min_score)
        self._ocr_cuda = QCheckBox("使用 GPU（需安装 CUDA 版 onnxruntime）")
        self._ocr_cuda.setChecked(cfg.ocr_use_cuda)
        f = QFormLayout(ocr_box)
        f.addRow("置信度阈值", self._min_score)
        f.addRow("", self._ocr_cuda)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        tabs = QTabWidget()
        self._tabs = tabs
        for title, groups in (("常规", (cap, ocr_box)), ("语音朗读", (voice,)), ("翻译服务", (svc,))):
            page = QWidget()
            layout = QVBoxLayout(page)
            for group in groups:
                layout.addWidget(group)
            layout.addStretch()
            tabs.addTab(page, title)
        self.models = ModelPage(cfg, server_manager)
        tabs.insertTab(1, self.models, "翻译模型")
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.models.changed.connect(lambda changed: save.setText("保存并切换" if changed else "保存"))
        self.models.checking.connect(tabs.setDisabled)
        self.models.checking.connect(save.setDisabled)
        self.models.checking.connect(lambda busy: cancel.setDisabled(busy and self.models.switching))
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)
        self.resize(676, 486)

    def reject(self):
        if not self.models.switching:
            super().reject()

    # ---- 音色下拉 ----
    def _refresh_voice_combo(self):
        self._voice_combo.clear()
        self._voice_combo.addItem("本地示例音色", "")
        for p in self.cfg.voice_profiles:
            name = p.get("name", "")
            if name:
                self._voice_combo.addItem(name, name)
        idx = self._voice_combo.findData(self.cfg.current_voice)
        self._voice_combo.setCurrentIndex(max(0, idx))

    def _selected_profile(self):
        name = self.cfg.current_voice
        return next((p for p in self.cfg.voice_profiles if p.get("name") == name), None)

    def _profiles_saved(self):
        selected = self._voice_combo.currentData()
        self._refresh_voice_combo()
        idx = self._voice_combo.findData(selected)
        if idx >= 0:
            self._voice_combo.setCurrentIndex(idx)
        self.profiles_changed.emit()
        profile = self._selected_profile()
        if profile != self._active_profile:
            self._active_profile = profile
            self.voice_changed.emit()

    def _open_voice_manager(self):
        dlg = VoiceManagerDialog(self.cfg, self)
        dlg.changed.connect(self._profiles_saved)
        dlg.exec()
        dlg.deleteLater()

    def _save(self):
        if self.models.busy:
            return
        c = self.cfg
        address = self._server_url.text().strip() or DEFAULT_SERVER_URL
        url = QUrl(address)
        if not url.isValid() or not url.host() or url.scheme() not in ("http", "https"):
            QMessageBox.warning(self, "服务地址无效", f"请填写完整的服务地址，例如 {DEFAULT_SERVER_URL}")
            return
        for label, combo in (("截图热键", self._cap_hotkey.text()), ("朗读热键", self._hotkey.text())):
            if combo.strip() and parse_combo(combo) is None:
                QMessageBox.warning(
                    self, "热键无效",
                    f"{label}「{combo}」无法解析。\n支持示例：f7、ctrl+shift+v、alt+f2（组合键小写）",
                )
                return
        gpt = self._gpt_path.text()
        sovits = self._sovits_path.text()
        if gpt and not Path(gpt).is_file():
            QMessageBox.warning(self, "模型文件不存在", f"找不到 GPT 模型文件：\n{gpt}")
            return
        if sovits and not Path(sovits).is_file():
            QMessageBox.warning(self, "模型文件不存在", f"找不到 SoVITS 模型文件：\n{sovits}")
            return
        # 先完成所有校验，再一次性提交；仅使受影响的引擎失效。
        server = dict(server_url=address,
                      api_key=self._api_key.text(), enlibery_auto_start=self._auto_start.isChecked(),
                      enlibery_dir=self._enlibery_dir.text(), enlibery_python=self._enlibery_py.text())
        voice = dict(tts_models_dir=self._models_dir.text() or DEFAULT_TTS_MODELS_DIR,
                     tts_gpt_path=gpt, tts_sovits_path=sovits,
                     current_voice=self._voice_combo.currentData() or "", tts_use_bert=self._use_bert.isChecked())
        other = dict(capture_hotkey=self._cap_hotkey.text().strip(), tts_hotkey=self._hotkey.text().strip(),
                     tts_language=self._lang.currentData(), ocr_min_score=self._min_score.value(),
                     ocr_use_cuda=self._ocr_cuda.isChecked())
        changes = {k: v for k, v in (server | voice | other).items() if getattr(c, k) != v}

        def commit():
            for key, value in changes.items():
                setattr(c, key, value)
            if changes.keys() & voice.keys():
                self.voice_changed.emit()
            self.applied.emit()
            if changes.keys() & server.keys():
                self.server_changed.emit()
            self.accept()

        if self.models.is_changed():
            self._tabs.setCurrentWidget(self.models)
            if changes.keys() & server.keys():
                self.models.fail("请分开修改翻译服务与模型。先恢复其中一项，再保存。")
                return
            self.models.validate(commit)
        else:
            commit()
