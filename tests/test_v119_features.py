# -*- coding: utf-8 -*-
"""v1.1.9 回归测试：

1. 诊断日志开关（默认关闭），set_enabled 即时生效；
2. 诊断日志单文件超过 10MB 自动轮转为 .1.log；
3. 设置界面三对字段两两同行各占 50%，标签贴合文字、组件紧挨标签并填充剩余宽度且内容左对齐；
4. 属性报告补全 General/Audio/Text 缺失字段，原字段不动。
"""
import os
import tempfile

import pytest

from app.version import APP_VERSION, APP_VERSION_TAG


def test_version_is_119():
    assert APP_VERSION == "v1.2.0"
    assert APP_VERSION_TAG == "v1.2.0"


# ---------- 1. 诊断日志开关 ----------

def test_diagnostics_default_off_and_toggle(tmp_path, monkeypatch):
    import app.core.diagnostics as diag

    old = diag.is_enabled()
    try:
        diag.set_enabled(False)
        assert diag.is_enabled() is False
        diag.set_enabled(True)
        assert diag.is_enabled() is True
        diag.set_enabled(False)
        assert diag.is_enabled() is False
    finally:
        diag.set_enabled(old)


def test_diag_disabled_writes_nothing(monkeypatch):
    """关闭时 diag() 不产生任何日志行。"""
    import logging
    import app.core.diagnostics as diag

    class Capture(logging.Handler):
        def __init__(self):
            super().__init__()
            self.lines = []

        def emit(self, record):
            self.lines.append(record.getMessage())

    cap = Capture()
    old_logger = diag._diag_logger
    old_enabled = diag.is_enabled()
    try:
        diag.set_enabled(False)
        probe = logging.getLogger("diag_probe")
        probe.propagate = False
        probe.setLevel(logging.INFO)
        probe.addHandler(cap)
        diag._diag_logger = probe
        diag.diag("tag", "should-not-appear")
        diag.diag_every("tag", "should-not-appear-every")
        assert cap.lines == []

        diag.set_enabled(True)
        diag.diag("tag", "now-appears")
        assert any("now-appears" in line for line in cap.lines)
    finally:
        diag.set_enabled(old_enabled)
        diag._diag_logger = old_logger


def test_settings_diagnostics_default_false():
    from app.core.settings import AppSettings

    s = AppSettings()
    assert s.DEFAULTS["diagnostics_enabled"] is False
    assert s.diagnostics_enabled is False


# ---------- 2. 10MB 轮转 ----------

def test_daily_handler_rotates_at_max_bytes(tmp_path, monkeypatch):
    import logging
    import app.core.logger as logger_mod

    monkeypatch.setattr(logger_mod, "_LOG_DIR", str(tmp_path))
    handler = logger_mod._DailyFileHandler("-diagnose", max_bytes=200)
    log = logging.getLogger("rotate_probe")
    log.propagate = False
    log.setLevel(logging.INFO)
    for h in list(log.handlers):
        log.removeHandler(h)
    log.addHandler(handler)

    for i in range(40):
        log.info("line %03d %s", i, "x" * 40)

    handler.flush()
    files = sorted(os.listdir(tmp_path))
    base = [f for f in files if f.endswith("-diagnose.log")]
    rotated = [f for f in files if "-diagnose." in f and f.endswith(".log") and f not in base]
    assert base, "应保留主日志文件"
    assert rotated, "超过上限应产生轮转文件"
    assert all(f.endswith(".log") for f in files), "轮转文件必须以 .log 结尾以便清理"
    # 单个文件不应超过上限太多（一行最多几十字节）
    for f in files:
        assert os.path.getsize(os.path.join(tmp_path, f)) < 400


# ---------- 3. 设置界面布局 ----------

def test_settings_pairs_same_row(app, metrics):
    from app.ui.settings_dialog import SettingsDialog
    from PySide6.QtWidgets import (
        QComboBox, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout,
    )

    dlg = SettingsDialog.__new__(SettingsDialog)
    dlg.settings = __import__("app.core.settings", fromlist=["AppSettings"]).AppSettings()
    dlg.metrics = metrics
    # 只构造布局所需的 pair helper，不跑完整 _build（避免文件对话框等副作用）
    widgets = (QComboBox(), QComboBox())
    row = dlg._pair("A", widgets[0], "B", widgets[1])
    assert isinstance(row, QHBoxLayout)
    assert row.count() == 2
    expected_label_width = SettingsDialog._label_width()
    for index, label in enumerate(("A", "B")):
        cell = row.itemAt(index).layout()
        assert isinstance(cell, QHBoxLayout), "标签和控件必须在同一水平布局中"
        assert not isinstance(cell, QVBoxLayout)
        caption = cell.itemAt(0).widget()
        item = cell.itemAt(1).widget()
        assert isinstance(caption, QLabel)
        assert caption.text() == label
        assert item is widgets[index]
        # 短标签撑到 4 字基准（不塌陷），长标签按自身文字宽度，均固定不被拉伸。
        assert caption.width() >= expected_label_width
        assert caption.width() == caption.minimumWidth() == caption.maximumWidth()
        assert item.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
        assert cell.count() == 2, "标签后不允许插入占位，组件必须吃掉剩余宽度"
        assert all(
            cell.itemAt(i).layout() is None for i in range(cell.count())
        ), "字段单元格内不允许再嵌套上下两行布局"
    # 两个子布局以 stretch=1 加入（各占 50%）：从源码断言，避免 Qt 无 stretch getter
    import inspect
    src = inspect.getsource(SettingsDialog._pair)
    assert src.count("row.addLayout(self._labeled(") == 2
    assert src.count(", 1)") == 2
    labeled_src = inspect.getsource(SettingsDialog._labeled)
    assert "cell.addWidget(widget, 1)" in labeled_src
    assert "addStretch" not in labeled_src
    assert "setFixedWidth(max(self._label_width()" in labeled_src
    assert "sizeHint().width()" in labeled_src, "长标签需按自身文字宽度，避免被裁切"


def test_settings_grid_columns_aligned(app, metrics):
    """四列栅格：左右标签同宽、% 与主题同列、适配当前屏幕与星空科技同列。"""
    from PySide6.QtCore import QPoint

    from app.core.settings import AppSettings
    from app.ui.settings_dialog import SettingsDialog

    dlg = SettingsDialog(AppSettings(), metrics)
    dlg.show()  # 触发布局计算，否则 offscreen 下坐标仍为默认值
    from PySide6.QtWidgets import QApplication as _QA
    _QA.instance().processEvents()
    labels = {}
    from PySide6.QtWidgets import QLabel
    for lab in dlg.findChildren(QLabel):
        labels.setdefault(lab.text(), lab)

    theme_label = labels["主题"]
    percent_label = labels["%"]
    lang_label = labels["界面语言"]
    # 主题、% 与界面语言标签同为短标签，撑到 4 字基准，保证右列组件左边缘对齐。
    assert theme_label.width() == lang_label.width() == dlg._label_width()
    assert percent_label.width() == lang_label.width()
    assert theme_label.width() == theme_label.maximumWidth()  # 不被拉伸
    left_x = lang_label.mapTo(dlg, QPoint(0, 0)).x()
    right_x = theme_label.mapTo(dlg, QPoint(0, 0)).x()
    assert percent_label.mapTo(dlg, QPoint(0, 0)).x() == right_x
    assert left_x < right_x

    # 右列组件左边缘：星空科技 == 适配当前屏幕（同一列）。
    theme_x = dlg.theme.mapTo(dlg, QPoint(0, 0)).x()
    refit_x = dlg.refit_btn.mapTo(dlg, QPoint(0, 0)).x()
    assert theme_x == refit_x, (theme_x, refit_x)
    # 手动/125 在左半格，位于右列标签起点之前。
    assert dlg.scale_mode.mapTo(dlg, QPoint(0, 0)).x() < right_x
    assert dlg.scale_value.mapTo(dlg, QPoint(0, 0)).x() < right_x

    # 手动 + 125 填满左半格组件宽度，与「简体中文」下拉框同宽：
    # 左边缘对齐简体中文左边缘，右边缘对齐简体中文右边缘，中间不留白。
    lang_x = dlg.language.mapTo(dlg, QPoint(0, 0)).x()
    lang_right = lang_x + dlg.language.width()
    mode_x = dlg.scale_mode.mapTo(dlg, QPoint(0, 0)).x()
    value_right = (
        dlg.scale_value.mapTo(dlg, QPoint(0, 0)).x() + dlg.scale_value.width()
    )
    assert mode_x == lang_x, (mode_x, lang_x)
    assert abs(value_right - lang_right) <= 2, (value_right, lang_right)
    # 两个控件都不再固定宽度，改为可伸缩。
    from PySide6.QtWidgets import QSizePolicy
    assert dlg.scale_mode.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
    assert dlg.scale_value.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding


def test_english_settings_labels_aligned(app, metrics):
    """英文界面标签用短词对齐（像素级对齐由真机截图验证，offscreen 字体度量不可信）。

    本测试断言可跨平台的语义：英文词条都是短词、form 标签被固定为基准宽、
    reset 按钮用短词不再截断。真正的 52px 对齐由真机 stellar 主题截图证明。
    """
    from app.core.i18n import TRANSLATIONS, init_i18n, tr
    from app.core.settings import AppSettings
    from app.ui.settings_dialog import SettingsDialog
    from PySide6.QtWidgets import QFormLayout, QLabel

    en = TRANSLATIONS["en"]
    # 成对 + form 标签英文全部换成短词（<= 8 字符），不再有 Snapshot Format /
    # Recording Directory / Close behavior 这类超长词把列撑歪。
    for key in ("界面语言", "快进步长", "截图格式", "录制目录", "封装格式",
                "重试间隔", "日志有效期", "关闭配置", "恢复默认"):
        assert len(en[key]) <= 8, (key, en[key])
    assert en["界面语言"] == "Lang."
    assert en["截图格式"] == "Snaps"
    assert en["重试间隔"] == "Delay"
    assert en["关闭配置"] == "On exit"
    assert en["日志有效期"] == "Log life"
    assert en["恢复默认"] == "Reset"
    # 每个改动值必须唯一，否则语言切换时 source_text() 反查会命中错误键
    for key in ("界面语言", "快进步长", "截图格式", "录制目录", "封装格式",
                "重试间隔", "日志有效期", "关闭配置", "恢复默认"):
        assert [k for k, v in en.items() if v == en[key]] == [key], (key, en[key])

    s = AppSettings(); s.language = "en"
    init_i18n("en")
    dlg = SettingsDialog(s, metrics)
    dlg.show()
    from PySide6.QtWidgets import QApplication as _QA
    _QA.instance().processEvents()
    base = dlg._label_width()

    # form 标签（录制目录/封装格式/关闭配置）都被 setFixedWidth 到统一基准宽，
    # 保证任意语言下 field 起点对齐成对组件；固定宽度跨平台可验证。
    form = dlg.layout().itemAt(0).layout()
    for r in range(form.rowCount()):
        lab = form.itemAt(r, QFormLayout.ItemRole.LabelRole)
        if lab and isinstance(lab.widget(), QLabel) and lab.widget().text():
            assert lab.widget().width() == lab.widget().maximumWidth() == base
    # 底部重置按钮英文短词，不在固定宽里被截断
    assert dlg.reset_btn.text() == "Reset"
    dlg.close()
    init_i18n(s.language)  # 恢复，避免影响后续测试


def test_settings_has_diagnostics_checkbox(app, metrics):
    from app.ui.settings_dialog import SettingsDialog

    dlg = SettingsDialog(__import__("app.core.settings", fromlist=["AppSettings"]).AppSettings(), metrics)
    assert hasattr(dlg, "diagnostics")
    assert dlg.diagnostics.isChecked() is False


def test_settings_pair_widgets_text_left(app, metrics):
    from PySide6.QtCore import Qt

    from app.core.settings import AppSettings
    from app.ui.settings_dialog import SettingsDialog

    dlg = SettingsDialog(AppSettings(), metrics)
    combos = (dlg.language, dlg.theme, dlg.seek_step, dlg.screenshot_format)
    spins = (dlg.retry, dlg.log_retention)
    for combo in combos:
        assert "text-align: left" in combo.styleSheet()
    for spin in spins:
        assert spin.alignment() & Qt.AlignmentFlag.AlignLeft


# ---------- 4. 属性信息补全 ----------

def test_properties_missing_fields_now_present():
    from app.core.info_format import clean_mediainfo_report

    report = """General
Unique ID : 123 (0x7B)
Complete name : D:\\movie.mkv
Format : Matroska
Format version : Version 4
File size : 6.70 GiB
Duration : 1 h 48 min
Overall bit rate : 8 814 kb/s
Frame rate : 23.976 FPS
Movie name : Detective Conan
Encoded date : 2026-12-02 02:40:01 UTC
Writing application : mkvmerge v104.0
Writing library : libebml v1.4.7
Cover : Yes
Attachments : cover.jpg

Video
ID : 1
Format : AVC
Width : 1 920 pixels
Height : 1 080 pixels

Audio
ID : 2
ID in the original source medium : 4352 (0x1100)
Format : AC-3
Channel(s) : 6 channels
Service kind : Complete Main
Original source medium : Blu-ray

Text #1
ID : 3
Format : PGS
Muxing mode : zlib
ID in the original source medium : 4353 (0x1101)
Language : Japanese
"""
    out = clean_mediainfo_report(report)
    # General 新增字段
    assert "Format version" in out and "Version 4" in out
    assert "Movie name" in out and "Detective Conan" in out
    assert "Cover" in out and "Yes" in out
    assert "Attachments" in out and "cover.jpg" in out
    # Audio 新增字段
    assert "ID in the original source medium" in out
    assert "4352 (0x1100)" in out
    assert "Original source medium" in out and "Blu-ray" in out
    # Text 新增字段
    assert "Muxing mode" in out and "zlib" in out
    # 原字段仍在（不动）
    assert "Unique ID" in out
    assert "Complete name" in out
    assert "Writing library" in out
    assert "Service kind" in out
