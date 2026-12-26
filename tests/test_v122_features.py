"""v1.2.2 四项修复回归：

1. 进度条章节标记可见（高对比刻度，已播区与未播区都能与槽色区分）。
2. 所有缓存统一放在 <TEMP>/CXPurePlayer，不在 TEMP 根散落。
3. 连续截图 / 缩略图任务结束后，GUI 线程恢复播放（截图前在播放则继续播放）。
4. QSettings INI 的 'false' 字符串不再被 bool() 误判为 True（诊断日志/记住播放位置）。
"""
from __future__ import annotations

import os
import tempfile

from app.core import settings as settings_mod


def test_bool_settings_parse_lf_ini(monkeypatch):
    """LF 行尾 ini 中 diagnostics_enabled=false 必须读成 False（非 bool('false')）。"""
    with tempfile.TemporaryDirectory() as td:
        monkeypatch.setattr(settings_mod, "user_data_root", lambda: td)
        ini = os.path.join(td, "settings.ini")
        with open(ini, "w", encoding="utf-8", newline="") as f:
            f.write("[General]\ndiagnostics_enabled=false\nremember_position=false\n")
        s = settings_mod.AppSettings()
        assert s.diagnostics_enabled is False
        assert s.remember_position is False

        with open(ini, "w", encoding="utf-8", newline="") as f:
            f.write("[General]\ndiagnostics_enabled=true\nremember_position=1\n")
        s2 = settings_mod.AppSettings()
        assert s2.diagnostics_enabled is True
        assert s2.remember_position is True


def test_cache_dir_under_temp(monkeypatch):
    """主题 PNG / 截图临时帧全部落在 <TEMP>/CXPurePlayer 内。"""
    from app.core import cache_dir, cleanup
    from app.core import theme

    root = cache_dir.cache_root()
    assert os.path.basename(root) == cache_dir.CACHE_DIR_NAME
    assert os.path.dirname(os.path.abspath(root)) == os.path.abspath(tempfile.gettempdir())

    p = cache_dir.cache_file("cxp_starfield.png")
    assert os.path.dirname(p) == root
    with cache_dir.cache_tempdir("cxp_thumb_") as td:
        assert os.path.dirname(td) == root
        assert os.path.isdir(td)
    assert not os.path.exists(td)  # with 退出后自动清理

    star = theme._starfield_image()
    chk = theme._indicator_icon("check", "#ffffff", 16)
    icon = theme.stroke_icon("trash", "#ff5d73", 18)
    for path in (star, chk, icon):
        assert os.path.dirname(path) == root, path
        assert os.path.isfile(path), path

    assert cleanup.cache_root() == root


def test_chapter_marks_visible_on_played_and_unplayed(app):
    """章节刻度在已播区与未播区都与周围槽色不同，肉眼可辨。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QStyle, QStyleOptionSlider, QHBoxLayout, QWidget

    from app.core.i18n import init_i18n
    from app.core.settings import AppSettings
    from app.core.theme import apply_theme
    from app.core.ui_scale import Metrics
    from app.ui.main_window import SeekSlider

    init_i18n("zh_CN")
    settings = AppSettings()
    metrics = Metrics(settings)
    apply_theme(app, settings.theme, metrics)

    w = QWidget()
    w.setFixedSize(800, 80)
    box = QHBoxLayout(w)
    s = SeekSlider()
    s.setOrientation(Qt.Orientation.Horizontal)
    s.setRange(0, 1000)
    s.setValue(250)
    s.setFixedWidth(700)
    s.setFixedHeight(30)
    box.addWidget(s)
    s.set_chapters([{"start": t} for t in (100, 300, 500, 700, 900)], 1000)
    w.show()
    app.processEvents()

    img = s.grab().toImage()
    # grab() 在高 DPI 下按 devicePixelRatio 放大，像素坐标需换算。
    ratio_px = img.width() / s.width()
    opt = QStyleOptionSlider()
    s.initStyleOption(opt)
    groove = s.style().subControlRect(
        QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, s
    )
    handle = s.style().subControlRect(
        QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, s
    )
    span = groove.width() - handle.width()
    x0 = groove.left() + handle.width() // 2
    y = int(round(groove.center().y() * ratio_px))
    for start in s._chapter_starts:
        r = start / s._chapter_duration
        x = int(round((x0 + int(round(span * r))) * ratio_px))
        mark = img.pixelColor(x, y).name()
        around = img.pixelColor(x + int(round(8 * ratio_px)), y).name()
        assert mark != around, (start, mark, around)
    w.close()


def test_mediainfo_duration_seconds_and_chapter_scale(app):
    """MediaInfo 毫秒时长归一为秒，章节刻度才能按正确比例铺满进度条。"""
    from app.core.mediainfo_probe import parse_mediainfo

    class _FakeTrack:
        def __init__(self, data):
            self._data = data

        def to_data(self):
            return self._data

    class _FakeMedia:
        general_tracks = [_FakeTrack({"duration": 10355680, "file_size": 20121390619})]
        video_tracks = []
        audio_tracks = []
        text_tracks = []

    info = parse_mediainfo(_FakeMedia(), "dummy.mkv", base=None)
    assert info.duration == 10355.68

    # 用真实片源章节时间点（秒）+ 归一后的时长，刻度应分布在整条进度条上。
    from PySide6.QtCore import Qt
    from app.core.i18n import init_i18n
    from app.core.settings import AppSettings
    from app.core.theme import apply_theme
    from app.core.ui_scale import Metrics
    from app.ui.main_window import SeekSlider

    init_i18n("zh_CN")
    settings = AppSettings()
    apply_theme(app, settings.theme, Metrics(settings))
    s = SeekSlider()
    s.setOrientation(Qt.Orientation.Horizontal)
    s.setRange(0, 103557)
    s.setFixedWidth(1400)
    s.setFixedHeight(30)
    starts = [562.353, 1158.824, 1378.001, 1909.782, 2696.027,
              3181.095, 3553.967, 5000.0, 7500.0, 9500.0]
    s.set_chapters([{"start": t} for t in starts], info.duration)
    assert len(s._chapter_starts) == len(starts)
    assert s._chapter_starts[0] / s._chapter_duration < 0.1
    assert s._chapter_starts[-1] / s._chapter_duration > 0.9


def test_chapter_zero_start_and_tick_height(app):
    """首章 00:00:00.000 必须保留，刻度仅比进度槽上下各高 1px。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QStyle, QStyleOptionSlider, QHBoxLayout, QWidget

    from app.core.i18n import init_i18n
    from app.core.settings import AppSettings
    from app.core.theme import apply_theme, palette
    from app.core.ui_scale import Metrics
    from app.ui.main_window import SeekSlider

    init_i18n("zh_CN")
    settings = AppSettings()
    metrics = Metrics(settings)
    apply_theme(app, settings.theme, metrics)

    w = QWidget()
    w.setFixedSize(800, 80)
    box = QHBoxLayout(w)
    s = SeekSlider()
    s.setOrientation(Qt.Orientation.Horizontal)
    s.setRange(0, 1000)
    s.setValue(250)  # 避开 0 起点，防止滑块盖住首章标记
    s.setFixedWidth(700)
    s.setFixedHeight(30)
    box.addWidget(s)
    s.set_chapters([{"start": 0.0}, {"start": 100.0}, {"start": 500.0}], 1000)
    assert s._chapter_starts[0] == 0.0
    w.show()
    app.processEvents()

    img = s.grab().toImage()
    ratio_px = img.width() / s.width()
    opt = QStyleOptionSlider()
    s.initStyleOption(opt)
    groove = s.style().subControlRect(
        QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, s
    )
    handle = s.style().subControlRect(
        QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, s
    )
    span = groove.width() - handle.width()
    x0 = groove.left() + handle.width() // 2
    strong = palette()["text_strong"]
    expect_top = int(round((groove.top() - 1) * ratio_px))
    expect_bottom = int(round((groove.bottom() + 1) * ratio_px))
    for start in (0.0, 500.0):
        x = int(round((x0 + int(round(span * start / 1000.0))) * ratio_px))
        ys = [y for y in range(img.height())
              if img.pixelColor(x, y).name().lower() == strong.lower()]
        assert ys, (start, "no tick pixels")
        assert abs(min(ys) - expect_top) <= 2, (start, min(ys), expect_top)
        assert abs(max(ys) - expect_bottom) <= 2, (start, max(ys), expect_bottom)
        assert (max(ys) - min(ys)) <= (groove.height() + 2) * ratio_px + 2
    w.close()


class _FakePlayer:
    def __init__(self, paused=False):
        self.paused = paused
        self.calls = []

    def property(self, name, default=None):
        if name == "pause":
            return self.paused
        return default

    def pause(self, value):
        self.paused = bool(value)
        self.calls.append(bool(value))


def test_snapshot_dialog_restores_playback(app):
    """截图前在播放 -> 结束后继续播放；截图前已暂停 -> 保持暂停。"""
    from app.core.i18n import init_i18n
    from app.core.settings import AppSettings
    from app.core.ui_scale import Metrics
    from app.ui.screenshot_dialogs import _BaseSnapshotDialog

    init_i18n("zh_CN")
    metrics = Metrics(AppSettings())
    for initial in (False, True):
        player = _FakePlayer(paused=initial)
        dlg = _BaseSnapshotDialog(metrics, player)
        dlg._begin(lambda progress, cancelled: (True, "ok"))
        assert player.paused is True, "截图期间应暂停"
        dlg._end()
        assert player.paused is initial, (initial, player.calls)
        dlg.close()
