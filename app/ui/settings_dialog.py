"""设置对话框：语言、主题、UI 缩放、快进步长、录制目录与封装。"""

from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSizePolicy, QSpinBox, QVBoxLayout,
    QWidget,
)

from ..core import autostart
from ..core.diagnostics import set_enabled as set_diagnostics_enabled
from ..core.i18n import LANGUAGES, tr
from ..core.settings import default_record_dir, is_writable_dir, normalise_path
from ..core.theme import THEME_CHOICES
from ..core.ui_scale import detect_auto_scale
from .dialog_utils import centered_buttons, compact_button, get_existing_directory, lock_dialog_size
from .widget_utils import auto_retranslate, set_window_icon, translate_standard_buttons

# 成对字段标签统一占 4 个中文字符宽：短标签（主题、%）也撑到这个宽度，
# 保证左右两列组件的左边缘严格对齐。宽度用字体度量实测，不写死像素。
_PAIR_LABEL_REFERENCE = "界面语言"


class SettingsDialog(QDialog):
    applied = Signal()

    def __init__(self, settings, metrics, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.metrics = metrics
        self.setWindowTitle(tr("设置"))
        set_window_icon(self)
        self.setMinimumWidth(metrics.s(460))
        self._build()
        lock_dialog_size(self)

    @staticmethod
    def _label_width() -> int:
        """4 个中文字符的实测宽度（含 QLabel 边距），作为短标签的统一基准宽度。"""
        # QLabel 默认继承应用字体（真机由 metrics.apply_font 设置），不依赖实例初始化。
        return QLabel(_PAIR_LABEL_REFERENCE).sizeHint().width()

    def _labeled(self, label: str, widget, m) -> QHBoxLayout:
        """一个「标签 + 组件横向同一行」的单元格；标签固定宽度，组件填充剩余。"""
        cell = QHBoxLayout()
        cell.setContentsMargins(0, 0, 0, 0)
        cell.setSpacing(m.s(6))
        caption = QLabel(label)
        # 标签固定宽度：短标签撑到 4 字基准（主题、%），长标签按自身宽度，均不被拉伸。
        # 这样同一列的标签左边缘和宽度一致，其后的组件左边缘严格对齐。
        caption.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        caption.setFixedWidth(max(self._label_width(), QLabel(label).sizeHint().width()))
        widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        cell.addWidget(caption)
        cell.addWidget(widget, 1)
        return cell

    def _pair(self, label1: str, widget1, label2: str, widget2) -> QHBoxLayout:
        """两个字段各占 50% 宽度；每组内部标签和控件也保持同一行。"""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addLayout(self._labeled(label1, widget1, self.metrics), 1)
        row.addLayout(self._labeled(label2, widget2, self.metrics), 1)
        return row

    def _build(self) -> None:
        m = self.metrics
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.language = QComboBox()
        for code, name in LANGUAGES:
            self.language.addItem(name, code)
        language_index = next(
            (i for i, (code, _name) in enumerate(LANGUAGES) if code == self.settings.language), 0
        )
        self.language.setCurrentIndex(language_index)

        self.theme = QComboBox()
        # 主题名经 tr() 显示，切换语言时 auto_retranslate 会按 item_source 反查源文案同步
        for code, name in THEME_CHOICES:
            self.theme.addItem(tr(name), code)
        for index, (code, name) in enumerate(THEME_CHOICES):
            self.theme.setProperty(f"item_source_{index}", name)
        index = next((i for i, (c, _) in enumerate(THEME_CHOICES) if c == self.settings.theme), 0)
        self.theme.setCurrentIndex(index)
        # v1.1.9：界面语言 + 主题同一行，各占 50%。
        form.addRow(self._pair(tr("界面语言"), self.language, tr("主题"), self.theme))

        self.scale_mode = QComboBox()
        self.scale_mode.addItem(tr("自动"), "auto")
        self.scale_mode.addItem(tr("手动"), "manual")
        self.scale_mode.setCurrentIndex(0 if self.settings.ui_scale_mode == "auto" else 1)
        # 手动 + 125 两个控件平分左半格组件宽度（与「简体中文」下拉框同宽），
        # 因此不用固定宽度，改为可伸缩，各占 50%，right 边缘与简体中文对齐。
        self.scale_mode.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.scale_value = QSpinBox()
        self.scale_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scale_value.setRange(80, 200)
        self.scale_value.setSingleStep(10)
        self.scale_value.setValue(self.settings.ui_scale)
        self.scale_value.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.scale_value.setEnabled(self.settings.ui_scale_mode == "manual")
        self.scale_mode.currentIndexChanged.connect(
            lambda: self.scale_value.setEnabled(self.scale_mode.currentData() == "manual")
        )
        # width=None：不锁死按钮宽度，使其与左半格容器同为可伸缩，保证两格严格 50/50。
        self.refit_btn = compact_button(QPushButton(tr("适配当前屏幕")), m, width=None)
        self.refit_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.refit_btn.clicked.connect(self._on_refit)
        # 缩放比例行同样按两列排布：左半格 = 缩放比例 + [手动, 125]，
        # 右半格 = % + 适配当前屏幕。% 因此与「主题/截图格式/日志有效期」同列左对齐，
        # 按钮与「星空科技/png/5天」同列左对齐。
        scale_controls = QWidget()
        scale_inner = QHBoxLayout(scale_controls)
        scale_inner.setContentsMargins(0, 0, 0, 0)
        scale_inner.setSpacing(m.s(6))
        # 两者各带 stretch=1，平分整行（简体中文同宽），中间不再留白。
        scale_inner.addWidget(self.scale_mode, 1)
        scale_inner.addWidget(self.scale_value, 1)
        form.addRow(self._pair(
            tr("缩放比例"), scale_controls, "%", self.refit_btn
        ))

        self.seek_step = QComboBox()
        for value in (5, 10, 30, 60):
            self.seek_step.addItem(tr(f"{value} 秒"), value)
        self.seek_step.setCurrentIndex(
            [5, 10, 30, 60].index(self.settings.seek_step)
        )

        self.screenshot_format = QComboBox()
        self.screenshot_format.addItems(["png", "jpg", "webp", "bmp"])
        self.screenshot_format.setCurrentText(self.settings.screenshot_format)
        # 六个成组组件的框内文字统一靠左（下拉框默认即左对齐，显式声明防主题覆盖）。
        for combo in (self.language, self.theme, self.seek_step, self.screenshot_format):
            combo.setStyleSheet(combo.styleSheet() + "\nQComboBox { text-align: left; }")
        # v1.1.9：快进步长 + 截图格式同一行，各占 50%。
        form.addRow(self._pair(
            tr("快进步长"), self.seek_step, tr("截图格式"), self.screenshot_format
        ))

        self.record_dir = QLineEdit(self.settings.record_dir)
        pick = compact_button(QPushButton(tr("浏览")), m)
        pick.clicked.connect(self._pick_record_dir)
        dir_row = QHBoxLayout()
        dir_row.addWidget(self.record_dir, 1)
        dir_row.addWidget(pick)
        form.addRow(tr("录制目录"), dir_row)

        self.record_format = QComboBox()
        for value, label in (
            ("source", tr("同源")), ("ts", "TS"), ("mp4", "MP4"),
            ("mkv", "MKV"),
        ):
            self.record_format.addItem(label, value)
        index = next(
            (i for i in range(self.record_format.count()) if self.record_format.itemData(i) == self.settings.record_format),
            0,
        )
        self.record_format.setCurrentIndex(index)
        # v1.2.0：封装格式 + 关闭配置同一行，各占 50%（关闭配置原在勾选框之后，现移到此处）。
        self.close_action = QComboBox()
        self.close_action.addItem(tr("最小化到托盘"), "minimize")
        self.close_action.addItem(tr("退出程序"), "quit")
        self.close_action.setProperty("item_source_0", "最小化到托盘")
        self.close_action.setProperty("item_source_1", "退出程序")
        close_index = 1 if self.settings.close_action == "quit" else 0
        self.close_action.setCurrentIndex(close_index)
        form.addRow(self._pair(
            tr("封装格式"), self.record_format, tr("关闭配置"), self.close_action
        ))

        self.retry = QSpinBox()
        self.retry.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.retry.setRange(5, 300)
        self.retry.setValue(self.settings.record_retry_interval)

        self.log_retention = QSpinBox()
        self.log_retention.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.log_retention.setRange(1, 365)
        self.log_retention.setSuffix(f" {tr('天')}")
        self.log_retention.setValue(self.settings.log_retention_days)
        # v1.1.9：重试间隔 + 日志有效期同一行，各占 50%。
        form.addRow(self._pair(
            tr("重试间隔"), self.retry, tr("日志有效期"), self.log_retention
        ))

        # v1.1.9：诊断日志开关，默认关闭；与「记住播放位置」等并列。
        self.diagnostics = QCheckBox(tr("启用诊断日志"))
        self.diagnostics.setChecked(bool(self.settings.diagnostics_enabled))
        self.diagnostics.setToolTip(tr("诊断日志说明"))
        form.addRow("", self.diagnostics)

        self.remember = QCheckBox(tr("记住播放位置"))
        self.remember.setChecked(bool(self.settings.remember_position))
        form.addRow("", self.remember)

        self.autostart = QCheckBox(tr("开机自启动"))
        self.autostart.setChecked(autostart.is_enabled() if autostart.is_supported() else False)
        self.autostart.setVisible(autostart.is_supported())
        form.addRow("", self.autostart)

        # 中文界面下 form 标签列宽恰好是 4 字基准（52px），field 起点与成对组件对齐；
        # 英文标签缩短后若按最长英文（如 "Rec. dir" 46px）算列宽会变窄、起点不齐。
        # 统一把 form 的 LabelRole 固定为 4 字基准宽，保证任意语言 field 起点一致。
        for row in range(form.rowCount()):
            label_item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if label_item is not None and label_item.widget() is not None:
                label_item.widget().setFixedWidth(self._label_width())

        layout.addLayout(form)
        self.ok_btn = compact_button(QPushButton(tr("确定")), m)
        self.ok_btn.setObjectName("primaryButton")
        self.ok_btn.clicked.connect(self._on_ok)
        self.cancel_btn = compact_button(QPushButton(tr("取消")), m)
        self.cancel_btn.clicked.connect(self.reject)
        self.reset_btn = compact_button(QPushButton(tr("恢复默认")), m, width=80)
        self.reset_btn.clicked.connect(self._on_reset)
        layout.addLayout(centered_buttons(self.ok_btn, self.cancel_btn, self.reset_btn))

    def _pick_record_dir(self) -> None:
        path = get_existing_directory(
            self, tr("录制目录"), self.record_dir.text(), self.metrics
        )
        if path:
            self.record_dir.setText(path)

    def _on_refit(self) -> None:
        self.scale_value.setValue(int(round(detect_auto_scale() * 100)))

    def _on_reset(self) -> None:
        """把当前对话框里的所有设置恢复为出厂默认值（需点确定生效）。"""
        defaults = self.settings.DEFAULTS
        self.language.setCurrentIndex(next(
            (i for i, (code, _name) in enumerate(LANGUAGES) if code == defaults["language"]), 0
        ))
        self.theme.setCurrentIndex(
            max(0, next((i for i, (c, _) in enumerate(THEME_CHOICES) if c == defaults["theme"]), 0))
        )
        self.scale_mode.setCurrentIndex(0 if defaults["ui_scale_mode"] == "auto" else 1)
        self.scale_value.setValue(int(defaults["ui_scale"]))
        self.scale_value.setEnabled(self.scale_mode.currentData() == "manual")
        self.seek_step.setCurrentIndex([5, 10, 30, 60].index(int(defaults["seek_step"])))
        self.screenshot_format.setCurrentText(defaults["screenshot_format"])
        # 录制目录恢复为实际默认目录（<APP_ROOT>/record），而非空字符串。
        self.record_dir.setText(default_record_dir())
        self.record_format.setCurrentIndex(0)
        for i in range(self.record_format.count()):
            if self.record_format.itemData(i) == defaults["record_format"]:
                self.record_format.setCurrentIndex(i)
                break
        self.retry.setValue(int(defaults["record_retry_interval"]))
        self.log_retention.setValue(int(defaults["log_retention_days"]))
        self.diagnostics.setChecked(bool(defaults["diagnostics_enabled"]))
        self.remember.setChecked(bool(defaults["remember_position"]))
        self.autostart.setChecked(False)
        self.autostart.setVisible(autostart.is_supported())
        self.close_action.setCurrentIndex(0)

    def _on_ok(self) -> None:
        raw_dir = normalise_path(self.record_dir.text().strip())
        if raw_dir and not is_writable_dir(raw_dir):
            QMessageBox.warning(self, tr("提示"), tr("录制目录不可写"))
            return
        self.settings.language = self.language.currentData()
        self.settings.theme = self.theme.currentData()
        self.settings.ui_scale_mode = self.scale_mode.currentData()
        self.settings.ui_scale = self.scale_value.value()
        self.settings.seek_step = int(self.seek_step.currentData())
        self.settings.screenshot_format = self.screenshot_format.currentText()
        self.settings.record_dir = raw_dir or self.settings.record_dir
        self.settings.record_format = self.record_format.currentData()
        self.settings.record_retry_interval = self.retry.value()
        self.settings.log_retention_days = self.log_retention.value()
        self.settings.diagnostics_enabled = self.diagnostics.isChecked()
        # 立即生效，无需重启程序。
        set_diagnostics_enabled(self.settings.diagnostics_enabled)
        self.settings.remember_position = self.remember.isChecked()
        self.settings.close_action = self.close_action.currentData()
        error = autostart.set_enabled(self.autostart.isChecked()) if autostart.is_supported() else ""
        if error:
            QMessageBox.warning(self, tr("提示"), f"{tr('设置开机自启动失败')}：{error}")
        self.applied.emit()
        self.accept()

    def retranslate(self) -> None:
        auto_retranslate(self)
        self.log_retention.setSuffix(f" {tr('天')}")
        translate_standard_buttons(self)
