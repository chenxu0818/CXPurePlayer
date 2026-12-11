"""v1.1.3 回归：托盘暂停、托盘 tooltip 显示视频名、进度条兜底同步。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_version_is_113():
    assert APP_VERSION == "v1.1.3"
    assert APP_VERSION_TAG == "v1.1.3"


def _make_win():
    from app.ui.main_window import MainWindow
    app = _app()
    win = MainWindow()
    win.settings.remember_position = False
    return app, win


def test_tray_tooltip_shows_media_name_and_restores():
    app, win = _make_win()
    # 无媒体时显示应用名
    win._current_path = ""
    win._stopped = False
    win._update_tray_tooltip()
    from app.core.i18n import tr
    assert win._tray.toolTip() == tr("应用名称")

    # 打开视频后 tooltip 显示文件名
    win._current_path = "D:/videos/测试影片.mp4"
    win._stopped = False
    try:
        win.title_bar.media_name.setText("测试影片.mp4")
    except Exception:
        pass
    win._update_tray_tooltip()
    assert "测试影片.mp4" in win._tray.toolTip()

    # 停止后恢复应用名
    win._stopped = True
    win._update_tray_tooltip()
    assert win._tray.toolTip() == tr("应用名称")
    win.player.shutdown()


def test_current_media_name_empty_when_stopped():
    app, win = _make_win()
    win._current_path = "D:/videos/foo.mp4"
    win._stopped = True
    assert win._current_media_name() == ""
    win._stopped = False
    assert win._current_media_name() == "foo.mp4"
    win.player.shutdown()


def test_close_to_tray_pauses_playing_video(monkeypatch):
    """关闭进托盘时，若 mpv 正在播放（pause=False）则暂停。"""
    from PySide6.QtGui import QCloseEvent
    app, win = _make_win()

    calls = {"paused": []}
    monkeypatch.setattr(win.player, "property", lambda name, default=None: False if name == "pause" else default)
    monkeypatch.setattr(win.player, "pause", lambda value: calls["paused"].append(value))
    monkeypatch.setattr(win.settings, "close_action", "minimize")
    monkeypatch.setattr(win._tray, "isVisible", lambda: True)
    monkeypatch.setattr(win, "_has_media", lambda: True)
    monkeypatch.setattr(win, "hide", lambda: None)
    monkeypatch.setattr(win, "_update_status", lambda *a, **k: None)

    event = QCloseEvent()
    win.closeEvent(event)
    assert calls["paused"] == [True], "应在进入托盘时暂停播放"
    assert event.isAccepted() is False, "最小化到托盘时 closeEvent 应被 ignore"
    win.player.shutdown()


def test_close_to_tray_no_pause_when_already_paused(monkeypatch):
    """已暂停时关闭进托盘，不重复发送暂停。"""
    from PySide6.QtGui import QCloseEvent
    app, win = _make_win()

    calls = {"paused": []}
    monkeypatch.setattr(win.player, "property", lambda name, default=None: True if name == "pause" else default)
    monkeypatch.setattr(win.player, "pause", lambda value: calls["paused"].append(value))
    monkeypatch.setattr(win.settings, "close_action", "minimize")
    monkeypatch.setattr(win._tray, "isVisible", lambda: True)
    monkeypatch.setattr(win, "_update_status", lambda *a, **k: None)
    monkeypatch.setattr(win, "hide", lambda: None)

    event = QCloseEvent()
    win.closeEvent(event)
    assert calls["paused"] == [], "已暂停时不应再次暂停"
    win.player.shutdown()


def test_apply_progress_maps_position_to_slider():
    app, win = _make_win()
    win._live = False
    win._scrubbing_active = False
    win._apply_progress(50.0, 100.0)
    assert win.progress.maximum() == 1000
    assert win.progress.value() == 500
    win.player.shutdown()


def test_sync_progress_from_state_updates_slider(monkeypatch):
    """兜底定时器：observe 回调停滞时，从 state 同步进度条。"""
    app, win = _make_win()
    win._live = False
    win._scrubbing_active = False
    win._stopped = False
    monkeypatch.setattr(win, "_has_media", lambda: True)
    from app.core.models import MediaState
    monkeypatch.setattr(win.player, "_state", MediaState(time_pos=30.0, duration=120.0))
    win._sync_progress_from_state()
    assert win.progress.maximum() == 1200
    assert win.progress.value() == 300
    win.player.shutdown()


def test_live_locks_progress_at_start():
    app, win = _make_win()
    win._live = True
    win._scrubbing_active = False
    win._apply_progress(500.0, 1000.0)
    assert win.progress.maximum() == 1
    assert win.progress.value() == 0
    win.player.shutdown()
