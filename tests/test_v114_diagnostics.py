"""v1.1.4 诊断日志回归：独立诊断日志文件、心跳、控制链路打点、菜单入口、三语文案。"""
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
    assert APP_VERSION == APP_VERSION_TAG == "v1.2.3"


def test_diagnose_log_file_created_and_written():
    """诊断日志写入独立文件 log/yyyy-MM-dd-diagnose.log（默认关闭，需显式开启）。"""
    from datetime import datetime
    from app.core.settings import user_data_root
    from app.core import diagnostics
    from app.core.diagnostics import diag, diag_header

    diagnostics.set_enabled(True)
    try:
        diag_header("v1.1.4-test")
        diag("测试", "诊断日志写入校验")
    finally:
        diagnostics.set_enabled(False)
    path = os.path.join(
        user_data_root(), "log", f"{datetime.now():%Y-%m-%d}-diagnose.log"
    )
    assert os.path.exists(path)
    with open(path, encoding="utf-8") as fh:
        content = fh.read()
    assert "诊断日志写入校验" in content


def test_diag_every_throttles():
    """diag_every 同一 key 在间隔内只记一条。"""
    from app.core import diagnostics

    key = "test_throttle_unique_key"
    diagnostics._last.pop(key, None)
    diagnostics.set_enabled(True)
    calls = []
    import app.core.diagnostics as d
    original = d.diag
    d.diag = lambda tag, msg: calls.append(msg)
    try:
        for _ in range(5):
            d.diag_every("t", "msg", 60.0, key=key)
    finally:
        d.diag = original
        d.set_enabled(False)
    assert len(calls) == 1


def test_heartbeat_emits_snapshot_without_ipc(monkeypatch):
    """心跳只读内存缓存，输出采样线程存活与控件状态，不做同步内核 IPC。"""
    win = _make_win()
    monkeypatch.setattr(win, "_has_media", lambda: True)
    # cached_snapshot() 要求内核 available；快照存在时心跳应能拼出 pos/paused 文本
    monkeypatch.setattr(win.player, "_available", True)
    monkeypatch.setattr(win.player, "_snapshot", (12.5, 100.0, False, 80, False))
    monkeypatch.setattr(win.player, "_diag_ticks", 10, raising=False)
    monkeypatch.setattr(win.player, "_diag_errors", 0, raising=False)

    import app.ui.main_window as mw
    captured = []
    original = mw.diag
    mw.diag = lambda tag, msg: captured.append((tag, msg))
    try:
        win._diag_heartbeat()
    finally:
        mw.diag = original
    assert any(tag == "心跳" for tag, _ in captured)
    assert any("pos=12.50" in msg for _, msg in captured)
    assert any("ticks=10" in msg for _, msg in captured)


def test_heartbeat_timer_exists():
    win = _make_win()
    assert hasattr(win, "_diag_heartbeat_timer")
    assert win._diag_heartbeat_timer.interval() == 2000
    assert win._diag_heartbeat_timer.isActive()


def test_help_menu_has_diagnose_log_entry():
    win = _make_win()
    help_menu = None
    for act in win._menubar.actions():
        if "帮助" in act.text():
            help_menu = act.menu()
            break
    assert help_menu is not None
    assert any("诊断日志" in a.text() for a in help_menu.actions())


def test_i18n_diagnose_log_key():
    from app.core.i18n import TRANSLATIONS
    for lang in ("zh_CN", "zh_TW", "en"):
        table = TRANSLATIONS[lang]
        assert "诊断日志" in table, f"{lang} 缺少诊断日志键"
        assert table["诊断日志"]


def test_kernel_control_logged(monkeypatch):
    """内核 play_pause / set_mute / set_volume 打点，记录内核前后值。"""
    from app.core import mpv_player as mp
    from app.core.models import MediaState
    player = mp.MpvPlayer()
    player._available = True

    class FakeMpv:
        pause = False
        volume = 100
        mute = False

    player._mpv = FakeMpv()
    captured = []
    original = mp.diag
    mp.diag = lambda tag, msg: captured.append((tag, msg))
    try:
        player.play_pause()
        assert player._mpv.pause is True
        player.set_mute(True)
        assert player._mpv.mute is True
        player.set_volume(33)
        assert player._mpv.volume == 33
    finally:
        mp.diag = original
        player.shutdown()
    tags = [tag for tag, _ in captured]
    assert "内核.play_pause" in tags
    assert "内核.set_mute" in tags
    assert "内核.set_volume" in tags
