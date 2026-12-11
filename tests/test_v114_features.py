"""v1.1.3 热修复回归：关闭进托盘再恢复后进度条/按钮/音量冻结。

根因：time-pos/pause/volume/mute 的 UI 更新都依赖 mpv observe 回调写入的
state 缓存；observe 在托盘切换/隔行 TS 重初始化后停摆时全部冻结。首版修复
在 GUI 线程同步读内核属性(500ms)又导致 UI 线程卡顿（按钮不响应）。最终方案：
后台线程采样内核快照 -> 信号回传 GUI，纯内存缓存供托盘恢复即时读取，既不
依赖 observe，也不阻塞 GUI 线程。另：托盘切换可能吞掉 sliderReleased 使拖拽
标志卡住，恢复时复位。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _make_win():
    from app.ui.main_window import MainWindow
    _app()
    win = MainWindow()
    win.settings.remember_position = False
    return win


def test_version_is_114():
    # 当前版本（v1.1.5 修复旧缓存回写竞态；诊断日志保留）
    assert APP_VERSION == APP_VERSION_TAG == "v1.1.5"


def test_sync_reads_kernel_when_observe_frozen(monkeypatch):
    """observe 停滞（state 冻结）时，兜底从内核属性直读推进进度条与时间文字。"""
    win = _make_win()
    win._live = False
    win._stopped = False
    win._scrubbing_active = False
    monkeypatch.setattr(win, "_has_media", lambda: True)
    from app.core.models import MediaState
    monkeypatch.setattr(win.player, "_state", MediaState(time_pos=5.0, duration=100.0))
    monkeypatch.setattr(win.player, "cached_snapshot", lambda: (42.5, 100.0, False, 100, False))
    times = []
    monkeypatch.setattr(win.control, "set_time", lambda pos, dur, live=False: times.append((pos, dur)))

    win._sync_progress_from_state()

    assert win.progress.maximum() == 1000
    assert win.progress.value() == 425, "进度条应跟随内核 42.5s"
    assert times and abs(times[-1][0] - 42.5) < 1e-6, "时间文字也应从内核同步"
    win.player.shutdown()


def test_kernel_snapshot_syncs_all_controls(monkeypatch):
    """后台内核快照到达时，进度/时间/播放/静音/音量全部同步（不依赖 observe）。"""
    win = _make_win()
    win._live = False
    win._stopped = False
    win._scrubbing_active = False
    monkeypatch.setattr(win, "_has_media", lambda: True)

    # 内核快照：54.3s/120s，暂停中，音量 37，已静音
    win._apply_kernel_snapshot(54.3, 120.0, True, 37, True)

    assert win.progress.maximum() == 1200
    assert win.progress.value() == 543
    assert "54:" in win.control.time_label.text() or "00:54" in win.control.time_label.text()
    assert win.control.play_btn._icon_name == "play", "暂停时播放按钮应显示 play"
    assert win.control.mute_btn._icon_name == "mute", "静音时图标应为 mute"
    assert win.control.volume_slider.value() == 37
    win.player.shutdown()


def test_sync_noop_without_media(monkeypatch):
    """无媒体时兜底不写进度条。"""
    win = _make_win()
    monkeypatch.setattr(win, "_has_media", lambda: False)
    before = win.progress.value()
    win._sync_progress_from_state()
    assert win.progress.value() == before
    win.player.shutdown()


def test_restore_from_tray_resets_stuck_scrub_and_syncs(monkeypatch):
    """从托盘恢复时复位卡住的拖拽标志，并立即从内核同步一次进度条。"""
    win = _make_win()
    win._scrubbing_active = True           # 模拟 sliderReleased 被 hide() 吞掉后卡住
    win.progress._dragging = True
    win._stopped = False
    monkeypatch.setattr(win, "_has_media", lambda: True)
    monkeypatch.setattr(win, "show", lambda: None)
    monkeypatch.setattr(win, "showNormal", lambda: None)
    monkeypatch.setattr(win, "raise_", lambda: None)
    monkeypatch.setattr(win, "activateWindow", lambda: None)
    monkeypatch.setattr(win.player, "cached_snapshot", lambda: (66.0, 100.0, False, 100, False))

    win._restore_from_tray()

    assert win._scrubbing_active is False, "恢复后拖拽标志必须复位"
    assert win.progress._dragging is False, "SeekSlider 拖拽标志必须复位"
    assert win.progress.maximum() == 1000
    assert win.progress.value() == 660, "恢复当场进度条应跟上内核真实位置"
    win.player.shutdown()
