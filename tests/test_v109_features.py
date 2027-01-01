"""v1.0.9 回归：右键速度/录制任务、浮动播放列表开关与宽度、MPEG2 音轨识别。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QAbstractButton

from app.core.media_info import codec_label
from app.core.mediainfo_probe import _codec_name
from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    app = QApplication.instance() or QApplication([])
    return app


def test_version_is_109():
    assert APP_VERSION == "v1.2.3"
    assert APP_VERSION_TAG == "v1.2.3"


def test_mpeg_audio_layer2_is_mp2_not_mp3():
    # 用户片源 CCTV8 HDTV MP2：MediaInfo 报 format=MPEG Audio / Layer 2 / codec_id=3。
    assert _codec_name({
        "format": "MPEG Audio", "format_profile": "Layer 2", "codec_id": "3",
    }) == "mp2"
    assert _codec_name({
        "format": "MPEG Audio", "format_profile": "Layer 3", "codec_id": "3",
    }) == "mp3"
    # 控制栏与 Tab OSD 共用的标签不能把 MP2 显示成 MP3。
    assert codec_label("mp2") == "MPEG2 Audio"
    assert codec_label("mp3") == "MP3"


def test_context_menu_has_speed_and_record_tasks():
    app = _app()
    from app.ui.main_window import MainWindow

    win = MainWindow()
    menu = win._build_context_menu()
    texts = [action.text() for action in menu.actions()]
    labels = [action.menu().title() for action in menu.actions() if action.menu()]
    assert "录制任务" in texts, texts
    assert "播放速度" in labels, labels
    speed_menu = next(a.menu() for a in menu.actions() if a.menu() and a.menu().title() == "播放速度")
    speed_texts = [a.text() for a in speed_menu.actions()]
    assert "1.0x" in speed_texts and "2.0x" in speed_texts, speed_texts
    win.close()


def test_float_dock_close_button_resets_state():
    """抽屉点 X 关闭后，_playlist_visible 必须复位，再点一次即可重新显示。"""
    app = _app()
    from app.ui.main_window import MainWindow

    win = MainWindow()
    win.showNormal()
    app.processEvents()
    win._set_playlist_visible(True)
    app.processEvents()
    assert win.dock.isVisible() and win._playlist_visible

    button = win.dock.findChild(QAbstractButton, "qt_dockwidget_closebutton")
    assert button is not None
    button.click()
    app.processEvents()
    assert not win.dock.isVisible()
    assert win._playlist_visible is False, "关闭后内部状态未复位"
    assert not win.control.list_btn.isChecked()

    # 再次点击控制栏列表按钮应一次显示
    win._toggle_playlist_dock()
    app.processEvents()
    assert win.dock.isVisible() and win._playlist_visible
    win.close()


def test_float_and_fullscreen_dock_width_consistent():
    """普通窗口与全屏两种模式下播放列表宽度均为 300。"""
    app = _app()
    from app.ui.main_window import MainWindow

    win = MainWindow()
    win.showNormal()
    app.processEvents()
    win._set_playlist_visible(True)
    app.processEvents()
    normal_w = win.dock.width()

    win._toggle_fullscreen()
    app.processEvents()
    win._set_playlist_visible(True)
    app.processEvents()
    full_w = win.dock.width()
    # 两种模式都固定 300；仅当窗口窄于 300 时才收窄。
    assert normal_w == win.metrics.s(300)
    assert full_w == win.metrics.s(300)
    assert normal_w == win.dock.sizeHint().width()
    win.close()
