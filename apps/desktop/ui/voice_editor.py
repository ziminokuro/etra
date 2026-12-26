"""音色管理：命名音色配置的 新建/编辑/删除。

一个配置 = 音色参考音频（1 或多段，各带权重，决定声音像谁）
          + 风格参考音频及其文本（决定语气/情感）。
"""
import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ui.widgets import AUDIO_FILTER, PathPicker


class VoiceEditorDialog(QDialog):
    """新建/编辑单个命名音色配置。成功后 self.profile 为 dict。"""

    def __init__(self, cfg, profile_name: str | None = None, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.profile: dict | None = None
        self._original_name = profile_name  # 编辑对象的原名；改名时不能撞上别的音色
        self._is_edit = bool(profile_name)
        self.setWindowTitle("编辑音色" if self._is_edit else "新建音色")
        self.setMinimumWidth(560)

        # 名称
        self._name = QLineEdit(profile_name or "")
        self._name.setPlaceholderText("给这个音色起个名字，如：yuki / 我自己的声音")

        # 音色参考音频表
        self._table = QTableWidget(0, 2)
        self._table.setHorizontalHeaderLabels(["音色参考音频路径", "权重"])
        self._table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self._table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Fixed
        )
        self._table.setColumnWidth(1, 90)
        self._table.verticalHeader().setVisible(False)

        add_btn = QPushButton("添加音频...")
        add_btn.clicked.connect(self._add_files)
        rm_btn = QPushButton("移除")
        rm_btn.setToolTip("移除选中的音频行；未选中时移除最后一行")
        rm_btn.clicked.connect(self._remove_rows)
        tbl_btns = QHBoxLayout()
        tbl_btns.addWidget(add_btn)
        tbl_btns.addWidget(rm_btn)
        tbl_btns.addStretch(1)

        spk_box = QGroupBox("音色参考音频（决定声音像谁，可多段混合）")
        v = QVBoxLayout(spk_box)
        v.addWidget(self._table)
        v.addLayout(tbl_btns)

        # 风格参考
        self._prompt_pick = PathPicker(file_filter=AUDIO_FILTER, placeholder="选择一段 3-10 秒的干净语音")
        self._prompt_text = QPlainTextEdit()
        self._prompt_text.setPlaceholderText("风格参考音频对应的文字内容（必须与音频一致，语言自动检测）")
        self._prompt_text.setMaximumHeight(70)

        style_box = QGroupBox("风格参考音频（决定语气/情感）")
        f = QFormLayout(style_box)
        f.addRow("音频文件", self._prompt_pick)
        f.addRow("对应文本", self._prompt_text)

        # 提示/校验
        self._warn = QLabel()
        self._warn.setStyleSheet("color: #c0392b;")
        self._warn.setWordWrap(True)
        hint = QLabel(
            "提示：参考音频用 3-10 秒、单人、干净的语音效果最好；"
            "读英文时也可用英文参考音频。风格文本需与音频完全一致。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #888888; font-size: 11px;")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._try_save)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("名称"))
        lay.addWidget(self._name)
        lay.addWidget(spk_box)
        lay.addWidget(style_box)
        lay.addWidget(self._warn)
        lay.addWidget(hint)
        lay.addWidget(buttons)

        # 编辑模式：回填
        if profile_name:
            for p in cfg.voice_profiles:
                if p.get("name") == profile_name:
                    for path, weight in (p.get("spk") or {}).items():
                        self._add_row(path, float(weight))
                    self._prompt_pick.set_text(p.get("prompt", ""))
                    self._prompt_text.setPlainText(p.get("prompt_text", ""))
                    break

    # ---- 表操作 ----
    def _add_row(self, path: str = "", weight: float = 1.0):
        row = self._table.rowCount()
        self._table.insertRow(row)
        item = QTableWidgetItem(path)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self._table.setItem(row, 0, item)
        spin = QDoubleSpinBox()
        spin.setRange(0.1, 10.0)
        spin.setSingleStep(0.1)
        spin.setValue(weight)
        self._table.setCellWidget(row, 1, spin)
        self._table.setRowHeight(row, 28)

    def _remove_rows(self):
        """倒序删除，避免删行后后面的行号前移。"""
        rows = sorted({idx.row() for idx in self._table.selectedIndexes()}, reverse=True)
        if not rows and self._table.rowCount():
            rows = [self._table.rowCount() - 1]
        for row in rows:
            self._table.removeRow(row)

    def _add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择音色参考音频", "", AUDIO_FILTER)
        for p in paths:
            self._add_row(p, 1.0)

    # ---- 校验与保存 ----
    def _try_save(self):
        name = self._name.text().strip()
        if not name:
            self._warn.setText("请填写音色名称")
            return
        if any(p.get("name") == name for p in self.cfg.voice_profiles if name != self._original_name):
            self._warn.setText(f"已存在同名音色「{name}」")
            return
        spk = {}
        for row in range(self._table.rowCount()):
            item = self._table.item(row, 0)
            path = item.text().strip() if item else ""
            if not path:
                continue
            spin = self._table.cellWidget(row, 1)
            spk[path] = spin.value() if spin else 1.0
        prompt = self._prompt_pick.text()
        text = self._prompt_text.toPlainText().strip()
        if not spk:
            self._warn.setText("请至少添加一段音色参考音频")
            return
        if not prompt or not text:
            self._warn.setText("请提供风格参考音频和它对应的文本")
            return
        for path in list(spk) + [prompt]:
            if not os.path.isfile(path):
                self._warn.setText(f"文件不存在：{path}")
                return
        self.profile = {
            "name": name,
            "spk": spk,
            "prompt": prompt,
            "prompt_text": text,
        }
        self.accept()


class VoiceManagerDialog(QDialog):
    """音色列表管理：新建 / 编辑 / 删除。修改立即写入配置。"""

    changed = Signal()

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("音色管理")
        self.setMinimumSize(420, 380)

        self._list = QListWidget()
        new_btn = QPushButton("新建音色...")
        new_btn.clicked.connect(self._new)
        edit_btn = QPushButton("编辑选中...")
        edit_btn.clicked.connect(self._edit)
        del_btn = QPushButton("删除选中")
        del_btn.clicked.connect(self._delete)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)

        btns = QVBoxLayout()
        btns.addWidget(new_btn)
        btns.addWidget(edit_btn)
        btns.addWidget(del_btn)
        btns.addStretch(1)
        btns.addWidget(close_btn)

        lay = QHBoxLayout(self)
        lay.addWidget(self._list, 1)
        lay.addLayout(btns)
        self._refresh()

    def _refresh(self):
        self._list.clear()
        for name in self._names():
            self._list.addItem(name)
        cur = self.cfg.current_voice
        items = self._list.findItems(cur, Qt.MatchFlag.MatchExactly)
        if items:
            self._list.setCurrentItem(items[0])

    def _names(self) -> list[str]:
        return [p.get("name", "") for p in self.cfg.voice_profiles if p.get("name")]

    def _save_profiles(self, profiles):
        self.cfg.set_voice_profiles(profiles)
        self._refresh()
        self.changed.emit()

    def _current_name(self) -> str | None:
        item = self._list.currentItem()
        return item.text() if item else None

    def _new(self):
        dlg = VoiceEditorDialog(self.cfg, parent=self)
        if dlg.exec() and dlg.profile:
            profiles = self.cfg.voice_profiles
            profiles.append(dlg.profile)
            self._save_profiles(profiles)
        dlg.deleteLater()

    def _edit(self):
        name = self._current_name()
        if not name:
            return
        dlg = VoiceEditorDialog(self.cfg, profile_name=name, parent=self)
        if dlg.exec() and dlg.profile:
            profiles = [
                dlg.profile if p.get("name") == name else p
                for p in self.cfg.voice_profiles
            ]
            if self.cfg.current_voice == name:
                self.cfg.current_voice = dlg.profile["name"]
            self._save_profiles(profiles)
        dlg.deleteLater()

    def _delete(self):
        name = self._current_name()
        if not name:
            return
        ret = QMessageBox.question(
            self, "删除音色", f"确定删除音色「{name}」吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ret != QMessageBox.StandardButton.Yes:
            return
        profiles = [p for p in self.cfg.voice_profiles if p.get("name") != name]
        if self.cfg.current_voice == name:
            self.cfg.current_voice = ""
        self._save_profiles(profiles)
