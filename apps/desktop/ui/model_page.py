"""候选翻译模型只在正式试译成功后保存。"""
import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from services.server_manager import check_translation_model
from services.worker import run_task
from ui.widgets import PathPicker


class ModelPage(QWidget):
    changed = Signal(bool)
    checking = Signal(bool)

    def __init__(self, cfg, manager):
        super().__init__()
        self.manager = manager
        self.cfg = cfg
        root = Path(cfg.enlibery_dir)
        self.default = root / "models" / "opus-mt-en-zh-ct2"
        models = Path(os.getenv("LIBRARY_MODELS_DIR", "models"))
        self.inherited = root / os.getenv("LIBRARY_OPUS_DIR", str(models / self.default.name))
        self.original = Path(cfg.translation_model_dir) if cfg.translation_model_dir else self.inherited
        self.busy = self.switching = False

        active = QGroupBox("当前翻译模型")
        self.name = QLabel(self.original.name)
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setObjectName("heading")
        self.name.setWordWrap(True)
        self.device = QLabel("正在读取服务状态…")
        self.device.setObjectName("muted")
        self.device.setTextFormat(Qt.TextFormat.PlainText)
        self.device.setWordWrap(True)
        info = QVBoxLayout(active)
        info.addWidget(self.name)
        info.addWidget(self.device)

        group = QGroupBox("选择模型目录")
        form = QVBoxLayout(group)
        form.setSpacing(10)
        self.path = PathPicker(str(self.original), directory=True)
        self.path.changed.connect(self._edited)
        form.addWidget(self.path)
        hint = QLabel("请选择含 model.bin、词表和分词器的 CTranslate2 英译中目录。检测会在本机试译一句英文。")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        form.addWidget(hint)
        actions = QHBoxLayout()
        self.check = QPushButton("检测兼容性")
        self.check.setAutoDefault(False)
        self.check.clicked.connect(lambda: self.validate())
        self.restore = QPushButton("恢复默认模型")
        self.restore.setAutoDefault(False)
        self.restore.clicked.connect(lambda: self.path.set_text(str(self.default)))
        actions.addWidget(self.check)
        actions.addWidget(self.restore)
        actions.addStretch()
        form.addLayout(actions)
        self.result = QLabel()
        self.result.setTextFormat(Qt.TextFormat.PlainText)
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addWidget(self.result)
        layout = QVBoxLayout(self)
        layout.addWidget(active)
        layout.addWidget(group)
        layout.addStretch()
        self._edited()

    def showEvent(self, event):
        super().showEvent(event)
        if self.manager:
            run_task(self, self.manager.model_status, self._status, self.device.setText)
        else:
            self.device.setText("未连接本机托管服务。")

    def _status(self, info):
        self.name.setText(info["model"])
        device = info["device"].upper() if info["loaded"] else "首次翻译时加载"
        self.device.setText(f"英语 → 简体中文   ·   CTranslate2   ·   {device}" if info["ready"]
                            else "找不到当前模型，请重新选择目录。")

    def is_changed(self):
        return Path(self.path.text()) != self.original

    def _edited(self):
        changed = self.is_changed()
        self.changed.emit(changed)
        self.restore.setEnabled(Path(self.path.text()) != self.default)
        self.message("保存时自动检测，成功后立即切换。" if changed else "检测不会更改当前模型。")

    def message(self, text, color="#63748c"):
        self.result.setStyleSheet(f"color: {color}; font-size: 13px")
        self.result.setText(text[:260])

    def fail(self, message):
        self.message(f"未通过 · {message}", "#b73748")

    def validate(self, commit=None):
        if self.busy:
            return
        path = Path(self.path.text())
        if not path.is_absolute():
            self.fail("请选择完整的本机模型目录。")
            return
        python, backend = self.cfg.enlibery_python, self.cfg.enlibery_dir
        manager = self.manager
        if commit and manager is None:
            self.fail("当前服务不支持本机切换。")
            return
        setting = "" if path == self.inherited else str(path)
        self.busy = True
        self.switching = commit is not None
        self.checking.emit(True)
        self.message("正在检测并切换模型…" if commit else "正在本机加载模型并试译…")

        def work():
            info = check_translation_model(python, backend, str(path))
            if commit:
                return manager.switch_model(str(path), setting, info["device"] == "cuda")
            return info

        def done(info):
            if commit:
                self.cfg.translation_model_dir = setting
                commit()
            else:
                self.message(f"兼容 · {info['device'].upper()}     {info['source']} → {info['output']}", "#13765c")

        def finish():
            self.busy = self.switching = False
            self.checking.emit(False)

        run_task(self, work, done, self.fail, finish)
