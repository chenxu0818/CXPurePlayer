"""v1.1.3 回归：托盘暂停、托盘 tooltip 显示视频名、进度条兜底同步。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_version_is_113():
    assert APP_VERSION == "v1.1.5"
    assert APP_VERSION_TAG == "v1.1.5"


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
    assert win._paused_by_tray is True, "进托盘造成的暂停必须记录，恢复时才能续播"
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
    assert win._paused_by_tray is False, "用户原本暂停的，恢复时不能擅自播放"
    win.player.shutdown()


def test_apply_progress_maps_position_to_slider():
    app, win = _make_win()
    win._live = False
    win._scrubbing_active = False
    win._apply_progress(50.0, 100.0)
    assert win.progress.maximum() == 1000
    assert win.progress.value() == 500
    win.player.shutdown()


def test_sync_progress_from_state_reads_kernel_not_observe_cache(monkeypatch):
    """兜底：observe 停摆、state 冻结时，仍从后台内核快照同步进度条。

    v1.1.3 热修复后改为读后台采样线程写入的 cached_snapshot()（纯内存、无阻塞），
    而非冻结的 state，也非在 GUI 线程做同步 IPC（曾导致按钮冻结）。
    """
    app, win = _make_win()
    win._live = False
    win._scrubbing_active = False
    win._stopped = False
    monkeypatch.setattr(win, "_has_media", lambda: True)
    from app.core.models import MediaState
    # observe 缓存冻结在 20s —— 模拟 observe 回调停摆后的 state
    monkeypatch.setattr(win.player, "_state", MediaState(time_pos=20.0, duration=120.0))
    # 后台快照已推进到 30s —— 画面正常播放的真实位置
    monkeypatch.setattr(win.player, "cached_snapshot", lambda: (30.0, 120.0, False, 100, False))
    win._sync_progress_from_state()
    assert win.progress.maximum() == 1200
    assert win.progress.value() == 300, "兜底必须读内核 30s，而非冻结的 state 20s"
    win.player.shutdown()


def test_live_locks_progress_at_start():
    app, win = _make_win()
    win._live = True
    win._scrubbing_active = False
    win._apply_progress(500.0, 1000.0)
    assert win.progress.maximum() == 1
    assert win.progress.value() == 0
    win.player.shutdown()


def _patch_restore_window_ops(monkeypatch, win):
    """托盘恢复测试：屏蔽原生窗口/定时器副作用，只验证状态恢复。"""
    for name in ("show", "showNormal", "showMaximized", "raise_", "activateWindow"):
        monkeypatch.setattr(win, name, lambda: None)
    monkeypatch.setattr(win, "_force_foreground", lambda: None)
    monkeypatch.setattr(win, "_force_raise_controls", lambda: None)
    monkeypatch.setattr(win, "_rebuild_compositing", lambda: None)
    monkeypatch.setattr(win, "_has_media", lambda: True)


def test_restore_from_tray_resumes_playback_paused_by_tray(monkeypatch):
    """进托盘造成的暂停，恢复时必须续播，并把进度/按钮/音量一次同步。"""
    app, win = _make_win()
    win._current_path = "D:/videos/test.mp4"
    win._stopped = False
    win._paused_by_tray = True
    _patch_restore_window_ops(monkeypatch, win)

    played = []
    monkeypatch.setattr(win.player, "pause", lambda value: played.append(value))
    monkeypatch.setattr(
        win.player, "cached_snapshot", lambda: (12.0, 100.0, True, 80, True)
    )

    win._restore_from_tray()

    assert played == [False], "恢复时必须撤销进托盘造成的暂停"
    assert win._paused_by_tray is False, "恢复后不得重复续播"
    assert win.control.play_btn._icon_name == "pause", "续播后按钮应显示暂停"
    assert win.control.mute_btn._icon_name == "mute", "静音状态应同步"
    assert win.control.volume_slider.value() == 80, "音量应同步"
    assert win.progress.value() == 120, "进度应同步到 12 秒"
    win.player.shutdown()


def test_restore_from_tray_keeps_user_pause(monkeypatch):
    """用户进托盘前本来就暂停，恢复时不能擅自播放。"""
    app, win = _make_win()
    win._current_path = "D:/videos/test.mp4"
    win._stopped = False
    win._paused_by_tray = False
    _patch_restore_window_ops(monkeypatch, win)

    played = []
    monkeypatch.setattr(win.player, "pause", lambda value: played.append(value))
    monkeypatch.setattr(
        win.player, "cached_snapshot", lambda: (12.0, 100.0, True, 80, False)
    )

    win._restore_from_tray()

    assert played == [], "用户手动暂停的状态不能被恢复流程改写"
    assert win.control.play_btn._icon_name == "play", "按钮应保持暂停态图标"
    win.player.shutdown()


def test_restore_from_tray_preserves_maximized_state(monkeypatch):
    """最大化窗口进托盘再恢复，不能无条件 showNormal()。"""
    app, win = _make_win()
    win._stopped = False
    _patch_restore_window_ops(monkeypatch, win)
    calls = []
    monkeypatch.setattr(win, "showMaximized", lambda: calls.append("maximized"))
    monkeypatch.setattr(win, "showNormal", lambda: calls.append("normal"))
    monkeypatch.setattr(win.player, "cached_snapshot", lambda: None)
    win._tray_restore_state = {"maximized": True, "geometry": None}

    win._restore_from_tray()

    assert calls == ["maximized"], "应恢复最大化窗口，而不是降为普通窗口"
    win.player.shutdown()
