"""v1.0.7 回归：右键截图菜单三语与选择框勾选样式。"""

from __future__ import annotations

import os
import re

from app.core.i18n import TRANSLATIONS, init_i18n, tr
from app.core.theme import build_stylesheet

CONTEXT_MENU_TEXTS = [
    "播放 / 暂停", "停止", "快退", "快进", "轨道", "音轨", "字幕",
    "次级字幕", "禁用音频", "关闭字幕", "关闭次级字幕",
    "添加外部音轨", "添加外部字幕", "添加外部次级字幕",
    "全屏", "播放列表", "属性信息", "截图",
    "单张截图", "缩略图", "连续截图",
]


def test_context_menu_texts_translated():
    for code in ("zh_TW", "en"):
        for text in CONTEXT_MENU_TEXTS:
            assert text in TRANSLATIONS[code], f"{code} 缺少右键菜单文案 {text!r}"
            assert TRANSLATIONS[code][text].strip(), f"{code} 译文为空: {text!r}"


def test_screenshot_submenu_follows_language():
    init_i18n("zh_CN")
    assert tr("截图") == "截图"
    init_i18n("zh_TW")
    assert tr("截图") == "截圖"
    init_i18n("en")
    assert tr("截图") == "Screenshot"
    assert tr("单张截图") == "Single Snapshot"
    assert tr("连续截图") == "Continuous Snapshots"
    init_i18n("zh_CN")


def test_checked_indicators_use_checkmark_not_fill():
    css = build_stylesheet("default")
    checked = re.search(
        r"QCheckBox::indicator:checked, QRadioButton::indicator:checked \{(.*?)\}",
        css, re.S,
    )
    assert checked and "background: @input@" not in checked.group(1)
    assert "background: #111722" in checked.group(1)  # 模板已替换
    for rule in ("QCheckBox::indicator:checked", "QRadioButton::indicator:checked"):
        match = re.search(re.escape(rule) + r" \{ image: url\('([^']+)'\); \}", css)
        assert match, f"缺少 {rule} 勾选图标规则"
        assert os.path.isfile(match.group(1)), f"勾选图标未生成: {match.group(1)}"
