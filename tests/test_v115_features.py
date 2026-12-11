"""v1.1.5 回归：修复「点击控制后旧缓存回写 UI」竞态。

v1.1.4 诊断日志抓到根因（#000838-843）：
- 点击播放 → 内核 pause 立即变 False，observe 即时把 icon 切成 pause（正确）；
- 但后台采样缓存仍是 200ms 前的 paused=True；
- 500ms 兜底定时器读到旧缓存 → set_playing(False) → icon 被切回 play（错误）；
- 200ms 采样刷新缓存 → 信号 → 又切回 pause。
结果 30ms 内图标连切 3 次，表现为「点了没反应 / 按钮乱跳」。

修复：
1. MpvPlayer._patch_snapshot() 在控制动作成功后立即把新值写进缓存（加锁）；
2. 500ms 兜底 _sync_progress_from_state() 只同步时间/进度，不再重设按钮状态。
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _make_win():
    from app.ui.main_window import MainWindow
    _app()
    win = MainWindow()
    win._live = False
    win._stopped = False
    win._scrubbing_active = False
    return win


def test_version_is_115():
    assert APP_VERSION == "v1.1.5"
    assert APP_VERSION_TAG == "v1.1.5"


def test_patch_snapshot_updates_only_given_fields():
    """_patch_snapshot 只改传入字段，其余字段保持，且带锁。"""
    from app.core.mpv_player import MpvPlayer
    p = MpvPlayer()
    p._available = True
    p._snapshot = (10.0, 100.0, True, 50, False)

    p._patch_snapshot(paused=False, volume=73)

    assert p.cached_snapshot() == (10.0, 100.0, False, 73, False)
    p.shutdown()


def test_patch_snapshot_noop_when_no_snapshot():
    """缓存为空时 patch 不报错、不伪造缓存。"""
    from app.core.mpv_player import MpvPlayer
    p = MpvPlayer()
    p._available = True
    p._snapshot = None
    p._patch_snapshot(paused=False)
    assert p.cached_snapshot() is None
    p.shutdown()


def test_play_pause_patches_cache_immediately(monkeypatch):
    """播放/暂停点击后，缓存的 paused 必须立即是新值（不等 200ms 采样）。"""
    from app.core.mpv_player import MpvPlayer
    p = MpvPlayer()
    p._available = True
    p._snapshot = (10.0, 100.0, True, 50, False)

    class FakeMpv:
        pause = True  # 点击前暂停中
    p._mpv = FakeMpv()
    monkeypatch.setattr(p, "property", lambda name, default=None: True)

    p.play_pause()

    assert p._mpv.pause is False
    assert p.cached_snapshot()[2] is False, "点击后缓存 paused 必须立即为 False，杜绝旧缓存回写"
    p._mpv = None
    p.shutdown()


def test_pause_patches_cache_immediately():
    """pause(value) 后缓存立即同步为 value。"""
    from app.core.mpv_player import MpvPlayer
    p = MpvPlayer()
    p._available = True
    p._snapshot = (10.0, 100.0, False, 50, False)

    class FakeMpv:
        pause = False
    p._mpv = FakeMpv()

    p.pause(True)

    assert p.cached_snapshot is not None
    assert p.cached_snapshot()[2] is True
    p._mpv = None
    p.shutdown()


def test_volume_and_mute_patch_cache_immediately(monkeypatch):
    """音量/静音点击后，缓存的 volume/muted 必须立即是新值。"""
    from app.core.mpv_player import MpvPlayer
    p = MpvPlayer()
    p._available = True
    p._snapshot = (10.0, 100.0, False, 60, False)

    class FakeMpv:
        volume = 60.0
        mute = False
    p._mpv = FakeMpv()
    monkeypatch.setattr(p, "property", lambda name, default=None: 60)

    p.set_volume(35)
    assert p.cached_snapshot()[3] == 35, "音量点击后缓存 volume 必须立即为 35"

    p.set_mute(True)
    assert p.cached_snapshot()[4] is True, "静音点击后缓存 muted 必须立即为 True"

    p._mpv = None
    p.shutdown()


def test_fallback_sync_does_not_touch_buttons(monkeypatch):
    """500ms 兜底只读时间/进度，绝不回写播放/静音/音量按钮（抖动放大器）。"""
    win = _make_win()
    monkeypatch.setattr(win, "_has_media", lambda: True)
    # 缓存 paused=True，但用户刚点击播放后按钮已是 pause（播放中）
    monkeypatch.setattr(
        win.player, "cached_snapshot", lambda: (42.5, 100.0, True, 20, True)
    )
    calls = {"volume": 0, "playing": 0}
    monkeypatch.setattr(
        win.control, "set_volume", lambda v, m: calls.__setitem__("volume", calls["volume"] + 1)
    )
    monkeypatch.setattr(
        win.control, "set_playing", lambda p: calls.__setitem__("playing", calls["playing"] + 1)
    )

    win._sync_progress_from_state()

    assert win.progress.value() == 425, "兜底仍须同步进度"
    assert calls["volume"] == 0, "兜底不得回写音量/静音按钮"
    assert calls["playing"] == 0, "兜底不得回写播放按钮（这是抖动的根源）"
    win.player.shutdown()


def test_force_raise_controls_repaints_all_interactive_layers(monkeypatch):
    """托盘恢复后强制抬升并重绘进度条/控制栏/标题栏，修复 mpv wid 层遮挡冻结。"""
    win = _make_win()
    monkeypatch.setattr(win, "isVisible", lambda: True)
    raised = []
    repainted = []
    targets = (win.title_bar, win.progress, win.control, win.osd)
    for widget in targets:
        monkeypatch.setattr(widget, "raise_", lambda w=widget: raised.append(w))
        monkeypatch.setattr(widget, "repaint", lambda w=widget: repainted.append(w))
    central = win.centralWidget()
    central_repainted = []
    monkeypatch.setattr(central, "repaint", lambda: central_repainted.append(True))

    win._force_raise_controls()

    assert all(w in raised for w in targets), "进度条与控制栏必须抬到视频层之上"
    assert all(w in repainted for w in targets), "控件必须强制重绘以刷新视觉"
    assert central_repainted, "中央区域必须强制重绘以重新合成视频层之上的像素"
    win.player.shutdown()


def test_restore_from_tray_calls_force_raise(monkeypatch):
    """从托盘恢复必须触发强制抬升控制层。"""
    win = _make_win()
    win._stopped = False
    monkeypatch.setattr(win, "_has_media", lambda: True)
    monkeypatch.setattr(win, "show", lambda: None)
    monkeypatch.setattr(win, "showNormal", lambda: None)
    monkeypatch.setattr(win, "raise_", lambda: None)
    monkeypatch.setattr(win, "activateWindow", lambda: None)
    monkeypatch.setattr(win.player, "cached_snapshot", lambda: (10.0, 100.0, True, 100, False))
    called = []
    monkeypatch.setattr(win, "_force_raise_controls", lambda: called.append(True))

    win._restore_from_tray()

    assert called, "托盘恢复流程必须调用 _force_raise_controls"
    win.player.shutdown()


def test_rebuild_compositing_no_popup_dialog(monkeypatch):
    """托盘恢复刷新：不得弹任何对话框，核心是制造真实激活过渡 + 投递绘制。

    实测根因：托盘 hide/show 时窗口本来就是前台且 active=True，show() 不产生
    WM_ACTIVATE，Qt 控件绘制缓存停在上一次状态。打开设置/属性再关闭能恢复，
    靠的是 active → inactive → active 这一次过渡。因此用离屏透明辅助窗口
    制造同样的激活过渡，不能用可见弹窗骚扰用户。
    """
    win = _make_win()
    monkeypatch.setattr(win, "isVisible", lambda: True)
    events = []

    # 绝不创建 QDialog：弹窗会闪现在视频中间，用户明确否决该方案。
    class ForbiddenDialog:
        def __init__(self, *a, **k):
            raise AssertionError("不得创建任何弹窗对话框")

    delayed = []

    def fake_singleShot(ms, cb):
        if ms == 0:
            cb()
        else:
            delayed.append(ms)

    monkeypatch.setattr("app.ui.main_window.QDialog", ForbiddenDialog)
    monkeypatch.setattr("app.ui.main_window.QTimer.singleShot", fake_singleShot)
    monkeypatch.setattr("app.ui.main_window.QApplication.processEvents", lambda: events.append("processEvents"))

    updated = []
    for w in (win.title_bar, win.progress, win.control, win.osd, win.centralWidget()):
        monkeypatch.setattr(w, "update", lambda w=w: updated.append(w))

    activation = []
    monkeypatch.setattr(win, "_pulse_window_activation", lambda: activation.append(True))
    monkeypatch.setattr(win.player, "ensure_snapshot_thread", lambda: events.append("keepalive"))

    win._rebuild_compositing()
    # 0ms 脉冲已被 fake_singleShot 立即执行；350ms 被记录
    assert delayed == [350], "须在视频层 resize 后追加第二次刷新脉冲"
    win._refresh_after_tray()

    assert "QDialog" not in events, "不得创建任何弹窗对话框"
    assert activation, "必须制造真实激活过渡（真正的根因修复）"
    assert "keepalive" in events, "须保活采样线程，防止数据源永久死亡"
    assert all(w in updated for w in (win.title_bar, win.progress, win.control)), \
        "须对所有交互控件投递 paint 事件（处理积压重绘）"
    assert "processEvents" in events, "须 processEvents 处理积压事件"
    win.player.shutdown()


def test_restore_from_tray_rebuilds_compositing(monkeypatch):
    """托盘恢复流程必须调用 _rebuild_compositing（打开弹窗等效机制）。"""
    win = _make_win()
    win._stopped = False
    monkeypatch.setattr(win, "_has_media", lambda: True)
    monkeypatch.setattr(win, "show", lambda: None)
    monkeypatch.setattr(win, "showNormal", lambda: None)
    monkeypatch.setattr(win, "raise_", lambda: None)
    monkeypatch.setattr(win, "activateWindow", lambda: None)
    monkeypatch.setattr(win.player, "cached_snapshot", lambda: (10.0, 100.0, True, 100, False))
    monkeypatch.setattr(win, "_force_raise_controls", lambda: None)
    called = []
    monkeypatch.setattr(win, "_rebuild_compositing", lambda: called.append(True))

    win._restore_from_tray()

    assert called, "托盘恢复必须重建窗口合成层（复现属性弹窗 efficacy）"
    win.player.shutdown()


def test_ensure_snapshot_thread_restarts_when_dead(monkeypatch):
    """采样线程死亡后，ensure_snapshot_thread 必须重启（数据源保活）。

    诊断日志抓到「读属性异常 access violation → worker 退出」：采样线程崩溃后
    kernelSnapshot 停发，控件冻结。托盘恢复必须能把它拉起来。
    """
    from app.core.mpv_player import MpvPlayer

    class FakeThread:
        def __init__(self, alive):
            self._alive = alive

        def is_alive(self):
            return self._alive

    p = MpvPlayer()
    p._available = True
    p._snapshot_stop.clear()
    p._snapshot_thread = FakeThread(False)
    restarted = []
    monkeypatch.setattr(p, "_start_snapshot_thread", lambda: restarted.append(True))

    p.ensure_snapshot_thread()

    assert restarted, "线程已死亡时必须重启采样线程"
    p.shutdown()


def test_ensure_snapshot_thread_noop_when_alive(monkeypatch):
    """采样线程存活时不得重复启动。"""
    from app.core.mpv_player import MpvPlayer

    class FakeThread:
        def is_alive(self):
            return True

    p = MpvPlayer()
    p._available = True
    p._snapshot_stop.clear()
    p._snapshot_thread = FakeThread()
    restarted = []
    monkeypatch.setattr(p, "_start_snapshot_thread", lambda: restarted.append(True))

    p.ensure_snapshot_thread()

    assert not restarted, "线程存活时不得重复启动"
    p.shutdown()


def test_refresh_after_tray_keeps_snapshot_thread_alive(monkeypatch):
    """托盘恢复的重建脉冲须调用采样线程保活（逻辑层真修复）。"""
    win = _make_win()
    monkeypatch.setattr(win, "isVisible", lambda: True)
    kept = []
    monkeypatch.setattr(win.player, "ensure_snapshot_thread", lambda: kept.append(True))
    for w in (win.title_bar, win.progress, win.control, win.osd, win.centralWidget()):
        monkeypatch.setattr(w, "update", lambda: None)
    monkeypatch.setattr("app.ui.main_window.QApplication.processEvents", lambda: None)
    monkeypatch.setattr(win, "raise_", lambda: None)
    monkeypatch.setattr(win, "activateWindow", lambda: None)
    monkeypatch.setattr(win, "_force_raise_controls", lambda: None)
    monkeypatch.setattr(win, "_pulse_window_activation", lambda: None)

    win._refresh_after_tray()

    assert kept, "托盘恢复必须确保采样数据源存活"
    win.player.shutdown()


def test_restore_from_tray_reapplies_visual_state(monkeypatch):
    """托盘恢复必须重新应用主题/样式，等价设置确认后的视觉重建。"""
    win = _make_win()
    win._stopped = False
    monkeypatch.setattr(win, "_has_media", lambda: True)
    for name in ("show", "showNormal", "raise_", "activateWindow", "_force_foreground",
                 "_force_raise_controls", "_rebuild_compositing", "_rebuild_window_surface"):
        monkeypatch.setattr(win, name, lambda: None)
    monkeypatch.setattr(win.player, "cached_snapshot", lambda: None)
    called = []
    monkeypatch.setattr(win, "_restore_visual_state", lambda: called.append(True))

    win._restore_from_tray()

    assert called, "托盘恢复必须完整重建视觉状态，不能只改数据"
    win.player.shutdown()


def test_restore_visual_state_has_no_dialog(monkeypatch):
    """视觉恢复不得弹窗，只能重新应用外观、polish 样式并强制原生重绘。"""
    win = _make_win()
    called = []

    class ForbiddenDialog:
        def __init__(self, *args, **kwargs):
            raise AssertionError("托盘恢复不得创建任何弹窗")

    monkeypatch.setattr("app.ui.main_window.QDialog", ForbiddenDialog)
    monkeypatch.setattr(win, "apply_appearance", lambda: called.append("appearance"))
    monkeypatch.setattr(win, "_polish_widget_tree", lambda: called.append("polish"))
    monkeypatch.setattr(win, "_redraw_top_level_native", lambda: called.append("redraw"))

    win._restore_visual_state()

    assert called == ["appearance", "polish", "redraw"]
    win.player.shutdown()


def test_rebuild_window_surface_forces_real_resize(monkeypatch):
    """托盘恢复的根治动作：一次真实 ±1px resize 重建合成表面（像素诊断证实唯一有效）。

    单纯 RedrawWindow/raise/update 都只能刷新当时，下一次点击仍冻结；只有真实
    尺寸变更能持久恢复控件 update→屏幕合成 的链路。
    """
    from PySide6.QtCore import QRect

    win = _make_win()
    monkeypatch.setattr(win, "isVisible", lambda: True)
    monkeypatch.setattr(win, "isMaximized", lambda: False)
    monkeypatch.setattr(win, "_fullscreen", False)
    monkeypatch.setattr(win, "geometry", lambda: QRect(100, 100, 900, 600))
    sizes = []
    monkeypatch.setattr(win, "resize", lambda w, h: sizes.append((w, h)))
    monkeypatch.setattr("app.ui.main_window.QApplication.processEvents", lambda: None)

    win._rebuild_window_surface()

    assert sizes == [(899, 600), (900, 600)], "必须用一次真实尺寸变更再还原来重建窗口表面"
    win.player.shutdown()


def test_rebuild_window_surface_skips_maximized(monkeypatch):
    """最大化窗口不做 resize（对其无效且可能异常），已由 showMaximized 重建表面。"""
    win = _make_win()
    monkeypatch.setattr(win, "isVisible", lambda: True)
    monkeypatch.setattr(win, "isMaximized", lambda: True)
    sizes = []
    monkeypatch.setattr(win, "resize", lambda w, h: sizes.append((w, h)))

    win._rebuild_window_surface()

    assert sizes == [], "最大化窗口不应触发 resize"
    win.player.shutdown()
