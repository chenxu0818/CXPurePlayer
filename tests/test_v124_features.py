"""v1.2.4 中优先级缺陷修复回归测试。

覆盖：
1. IPTV 右键删除只删除被右键的频道。
2. OSD 切换媒体清空旧详情；静音/fps 文案本地化。
3. 直播时时间标签只显示 LIVE。
4. 媒体信息格式化：码率模式、帧率模式、压缩模式、重复 Format、未知像素格式。
5. 录制弹窗频率切换重算固定高度；自定义日期无未来日期拦截。
6. 录制任务校验：单次过去时间、录制目录可写、频道 URL 格式、update_task 校验。
7. 异步媒体信息竞态过滤（缓存 token/路径）+ 主窗口路径校验。
8. 语言配置非法不崩溃；录制消息与默认内容本地化。
9. 录制质检文档与实现对齐；ffmpeg 检测不启动子进程且缓存。
10. 目录读取异常不冒泡。
"""
from __future__ import annotations

import os
import shutil
import tempfile
import types
from datetime import date, datetime, timedelta

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# ---------------------------------------------------------------------------
# 12. IPTV 右键删除
# ---------------------------------------------------------------------------
def test_iptv_context_menu_deletes_clicked_channel(app, metrics, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.core.models import Channel
    from app.ui.iptv_panel import IptvPanel

    panel = IptvPanel(metrics)
    channels = [
        Channel(name="A", url="http://a", group="G"),
        Channel(name="B", url="http://b", group="G"),
    ]
    panel.set_channels(channels)
    app.processEvents()

    # 当前选中 A，但右键菜单针对 B：删除必须删 B，不能删当前选中的 A。
    for top in range(panel.tree.topLevelItemCount()):
        group = panel.tree.topLevelItem(top)
        for idx in range(group.childCount()):
            item = group.child(idx)
            if item.text(0).endswith("A"):
                panel.tree.setCurrentItem(item)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )

    menu = panel._channel_context_menu(channels[1])
    delete_action = next(a for a in menu.actions() if a.text() == "删除")
    delete_action.trigger()
    app.processEvents()

    names = [c.name for c in panel._channels]
    assert names == ["A"], f"应只删除被右键的 B，实际保留 {names}"
    panel.close()


# ---------------------------------------------------------------------------
# 13/14. OSD 旧详情残留与文案
# ---------------------------------------------------------------------------
def test_osd_clears_stale_details_and_localizes_text(app, metrics):
    from app.core.i18n import init_i18n
    from app.core.models import MediaState
    from app.ui.osd_overlay import OsdOverlay

    osd = OsdOverlay(metrics)
    state = MediaState(live=False, muted=False, volume=50)
    osd.set_info(state, "a.mp4", {"fps": "25.000"})
    assert osd._details.get("fps") == "25.000"
    osd.set_info(state, "b.mp4", {})
    assert osd._details == {}, "切换媒体传入空 dict 必须清空旧详情"
    joined = "\n".join(text for text, _header in osd._lines())
    assert "25.000" not in joined

    init_i18n("zh_CN")
    try:
        osd.set_info(state, "a.mp4", {"fps": "25.000"})
        zh = "\n".join(text for text, _header in osd._lines())
        assert "开启" in zh and "ON" not in zh
        assert "帧/秒" in zh and " fps" not in zh

        init_i18n("en")
        en = "\n".join(text for text, _header in osd._lines())
        assert "On" in en and "fps" in en
    finally:
        init_i18n("zh_CN")
    osd.close()


# ---------------------------------------------------------------------------
# 15. 直播时间标签
# ---------------------------------------------------------------------------
def test_control_bar_live_time_label_not_overwritten(app, metrics):
    from app.ui.control_bar import ControlBar

    bar = ControlBar(metrics)
    bar.set_has_media(True)
    bar.set_live(True)
    assert bar.time_label.text() == "● LIVE"
    bar.set_time(12.0, 0.0, True)
    assert bar.time_label.text() == "● LIVE", bar.time_label.text()
    bar.set_live(False)
    bar.set_time(65.0, 300.0)
    assert bar.time_label.text() == "01:05 / 05:00"


# ---------------------------------------------------------------------------
# 16. 媒体信息格式化
# ---------------------------------------------------------------------------
def _stream_format_lines(block: str) -> list[str]:
    keys = []
    for line in block.splitlines():
        if ":" in line:
            keys.append(line.split(":", 1)[0].strip())
    return keys


def test_info_format_rate_modes_and_no_false_guesses():
    from app.core.info_format import format_media_info
    from app.core.models import MediaInfo, StreamInfo

    info = MediaInfo(
        path="x.mkv", name="x.mkv", size=1000, duration=10.0, bitrate_mode="VBR",
        streams=[
            StreamInfo(
                codec_type="video", codec_name="h264", width=1280, height=720,
                r_frame_rate="25/1", pix_fmt="yuv420p", bit_rate="1000000", raw={},
            ),
            StreamInfo(
                codec_type="audio", codec_name="aac", channels=2,
                sample_rate="48000", bit_rate="128000",
                raw={"bit_rate_mode": "CBR"},
            ),
        ],
    )
    text = format_media_info(info)
    blocks = {b.splitlines()[0]: b for b in text.split("\n\n")}
    general = blocks["General"]
    video = blocks["Video"]
    audio = blocks["Audio"]

    assert "Overall bit rate mode" in general and "Variable" in general
    # 未探测到帧率模式时不得凭空写 Constant
    assert "Frame rate mode" not in video
    assert "Bit rate mode" in audio and "Constant" in audio
    # 同一节内 Format 只能出现一次（不得重复追加）
    audio_keys = _stream_format_lines(audio)
    assert audio_keys.count("Format") == 1, audio_keys
    # 有码率时也不能无依据写成 CBR（除非原始字段给出）
    assert "Overall bit rate mode" in general and "CBR" not in general

    # CBR -> Constant；空 -> 不显示
    info.bitrate_mode = "CBR"
    text2 = format_media_info(info)
    assert "Overall bit rate mode" in text2 and "Constant" in text2
    info.bitrate_mode = ""
    text3 = format_media_info(info)
    assert "Overall bit rate mode" not in text3

    # 帧率模式使用真实字段（VFR -> Variable）
    info.streams[0].raw = {"frame_rate_mode": "VFR"}
    video4 = format_media_info(info).split("\n\n")[1]
    assert "Frame rate mode" in video4 and "Variable" in video4

    # 压缩模式按编码判断：aac -> Lossy，flac -> Lossless
    assert "Compression mode" in audio and "Lossy" in audio
    info_lossless = MediaInfo(
        path="x.flac", name="x.flac",
        streams=[StreamInfo(codec_type="audio", codec_name="flac", channels=2,
                            sample_rate="44100", bit_rate="900000", raw={})],
    )
    lossless = format_media_info(info_lossless)
    assert "Compression mode" in lossless and "Lossless" in lossless
    # 音频未提供码率模式时不得硬写 Bit rate mode
    assert "Bit rate mode" not in lossless


def test_info_format_unknown_pixel_format_not_forced_8bit():
    from app.core.info_format import format_media_info
    from app.core.models import MediaInfo, StreamInfo

    unknown = MediaInfo(
        path="x.ts", name="x.ts", duration=10.0,
        streams=[StreamInfo(codec_type="video", codec_name="h264", width=1920,
                            height=1080, r_frame_rate="25/1", pix_fmt="weirdpix",
                            bit_rate="4000000", raw={})],
    )
    assert "Bit depth" not in format_media_info(unknown)

    # 完全没有像素格式信息时保留历史回退 8 bits（字段不消失）
    empty = MediaInfo(
        path="x.ts", name="x.ts", duration=10.0,
        streams=[StreamInfo(codec_type="video", codec_name="h264", width=1920,
                            height=1080, r_frame_rate="25/1", pix_fmt="",
                            bit_rate="4000000", raw={})],
    )
    assert "Bit depth" in format_media_info(empty) and "8 bits" in format_media_info(empty)


# ---------------------------------------------------------------------------
# 17. 录制弹窗尺寸重算
# ---------------------------------------------------------------------------
def test_record_dialog_refits_height_on_frequency_change(app, metrics):
    from app.core.models import Channel
    from app.core.settings import AppSettings
    from app.ui.record_dialog import RecordDialog

    dlg = RecordDialog(
        AppSettings(), [Channel(name="A", url="http://a", group="G")], metrics
    )
    dlg.show()
    app.processEvents()
    h_once = dlg.height()
    assert dlg.minimumHeight() == dlg.maximumHeight() == h_once

    dlg.freq_combo.setCurrentIndex(dlg.freq_combo.findData("custom"))
    app.processEvents()
    h_custom = dlg.height()
    assert h_custom > h_once, f"切到自定义日历应增高：{h_once} -> {h_custom}"
    assert dlg.minimumHeight() == dlg.maximumHeight() == h_custom
    # 日历整块位于弹窗内（不被截断）
    assert dlg.custom_widget.geometry().bottom() <= dlg.height()

    dlg.freq_combo.setCurrentIndex(dlg.freq_combo.findData("once"))
    app.processEvents()
    assert dlg.height() <= h_once + 5, f"切回单次应恢复高度：{dlg.height()} vs {h_once}"
    assert dlg.minimumHeight() == dlg.maximumHeight()
    dlg.close()


# ---------------------------------------------------------------------------
# 18. 自定义日期不生成过期任务
# ---------------------------------------------------------------------------
def test_next_future_custom_returns_none_for_past_dates():
    from PySide6.QtCore import QDate

    from app.ui.record_dialog import next_future_custom

    today = date.today()
    past = QDate.fromString((today - timedelta(days=2)).isoformat(), "yyyy-MM-dd")
    assert next_future_custom(today, [past], (9, 0), (10, 0)) is None
    assert next_future_custom(today, [], (9, 0), (10, 0)) is None
    future = QDate.currentDate().addDays(2)
    assert next_future_custom(today, [past, future], (9, 0), (10, 0)) == future.toPython()


def test_record_dialog_rejects_all_past_custom_dates(app, metrics, monkeypatch):
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import QMessageBox

    from app.core.models import Channel
    from app.core.settings import AppSettings
    from app.ui.record_dialog import RecordDialog

    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: warnings.append(str(a[-1])) or QMessageBox.StandardButton.Ok
    )
    dlg = RecordDialog(
        AppSettings(), [Channel(name="A", url="http://a", group="G")], metrics
    )
    dlg.freq_combo.setCurrentIndex(dlg.freq_combo.findData("custom"))
    dlg.time_start.setTime(dlg.time_start.time().fromString("09:00", "HH:mm"))
    dlg.time_end.setTime(dlg.time_end.time().fromString("10:00", "HH:mm"))
    dlg._custom_dates = [QDate.currentDate().addDays(-2)]
    dlg._on_ok()
    assert warnings and "未来日期" in warnings[-1]
    assert not hasattr(dlg, "values")
    dlg.close()


# ---------------------------------------------------------------------------
# 19. 录制任务校验与频道 URL 校验
# ---------------------------------------------------------------------------
def test_valid_stream_url():
    from app.core.models import valid_stream_url

    for good in (
        "http://example.com/a.m3u8", "https://example.com/live.ts",
        "rtmp://host/app/stream", "rtsp://host/live", "rtp://239.0.0.1:5000",
        "udp://@239.0.0.1:5000", "igmp://239.0.0.1:5000", "srt://host:9000",
    ):
        assert valid_stream_url(good), good
    for bad in ("", "abc", "http://", "//host/x", "javascript:alert(1)", "ftp://host/x"):
        assert not valid_stream_url(bad), bad


def test_iptv_add_channel_rejects_invalid_url(app, metrics, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.ui.dialog_utils import TextInputDialog
    from app.ui.iptv_panel import IptvPanel

    panel = IptvPanel(metrics)
    answers = iter([("Name", True), ("not-a-url", True)])
    monkeypatch.setattr(
        TextInputDialog, "get_text",
        classmethod(lambda cls, *a, **k: next(answers)),
    )
    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: warnings.append(str(a[-1])) or QMessageBox.StandardButton.Ok
    )
    panel._on_add_channel()
    assert warnings and "频道地址" in warnings[-1]
    assert panel._channels == []
    panel.close()


def test_record_dialog_rejects_past_once_start(app, metrics, monkeypatch):
    from PySide6.QtCore import QDateTime
    from PySide6.QtWidgets import QMessageBox

    from app.core.models import Channel
    from app.core.settings import AppSettings
    from app.ui.record_dialog import RecordDialog

    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: warnings.append(str(a[-1])) or QMessageBox.StandardButton.Ok
    )
    dlg = RecordDialog(
        AppSettings(), [Channel(name="A", url="http://a", group="G")], metrics
    )
    now = QDateTime.currentDateTime()
    dlg.start.setDateTime(now.addDays(-1))
    dlg.end.setDateTime(now.addDays(-1).addSecs(3600))
    dlg._on_ok()
    assert warnings and "开始时间不能早于当前时间" in warnings[-1]
    assert not hasattr(dlg, "values")
    dlg.close()


def test_record_dialog_rejects_unwritable_dir_and_persists_source_content(
    app, metrics, monkeypatch, tmp_path
):
    from PySide6.QtWidgets import QMessageBox

    from app.core.i18n import init_i18n
    from app.core.models import Channel
    from app.core.settings import AppSettings
    from app.ui.record_dialog import RecordDialog

    app_settings = AppSettings()
    channels = [Channel(name="A", url="http://a", group="G")]
    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: warnings.append(str(a[-1])) or QMessageBox.StandardButton.Ok
    )

    dlg = RecordDialog(app_settings, channels, metrics)
    blocker = tmp_path / "not_a_dir.txt"
    blocker.write_text("x", encoding="utf-8")
    dlg.directory.setText(str(blocker))
    dlg._on_ok()
    assert warnings and "录制目录不可写" in warnings[-1]
    assert not hasattr(dlg, "values")

    # 英文界面下默认内容应持久化为源文案「录制」，而不是 "Record"
    init_i18n("en")
    try:
        dlg2 = RecordDialog(app_settings, channels, metrics)
        from app.core.i18n import tr
        assert dlg2.content.text() == tr("录制")
        dlg2.directory.setText(str(tmp_path))
        dlg2._on_ok()
        assert getattr(dlg2, "values", None), "合法目录应通过校验"
        assert dlg2.values["content"] == "录制", dlg2.values["content"]
        dlg2.close()
    finally:
        init_i18n("zh_CN")
    dlg.close()


# ---------------------------------------------------------------------------
# 20. 异步媒体信息竞态
# ---------------------------------------------------------------------------
def test_mediainfo_cache_ignores_stale_results(app, monkeypatch):
    from app.core.media_info import MediaInfoCache
    from app.core.models import MediaInfo

    cache = MediaInfoCache()
    emitted: list = []
    cache.infoReady.connect(emitted.append)

    cache._requested_path = "D:/a.mp4"
    cache._generation = 5
    cache._on_finished(MediaInfo(path="D:/b.mp4"), token=5)  # 旧路径
    cache._on_finished(MediaInfo(path="D:/a.mp4"), token=4)  # 旧 token
    cache._on_bridge_finished(MediaInfo(path="D:/b.mp4"))    # 桥接旧路径
    assert emitted == []

    cache._on_finished(MediaInfo(path="D:/a.mp4"), token=5)
    assert len(emitted) == 1 and emitted[0].path == "D:/a.mp4"
    # 直接无 token 调用（测试/同步路径）仍兼容
    cache._on_finished(MediaInfo(path="D:/a.mp4"))
    assert len(emitted) == 2
    cache.clear()


def test_main_window_ignores_stale_info_ready(app):
    from app.core.models import MediaInfo
    from app.ui.main_window import MainWindow

    fake = types.SimpleNamespace(_current_path="D:/b.mp4")
    MainWindow._on_info_ready(fake, MediaInfo(path="D:/a.mp4"))
    assert not hasattr(fake, "_last_media_info"), "旧媒体信息不应覆盖当前界面"


# ---------------------------------------------------------------------------
# 21. 语言配置兜底
# ---------------------------------------------------------------------------
def test_language_config_fallback_and_settings_dialog_no_crash(app, metrics, monkeypatch):
    from app.core.settings import AppSettings
    from app.ui.settings_dialog import SettingsDialog

    fake = types.SimpleNamespace(get=lambda key, default=None: "klingon")
    assert AppSettings.language.fget(fake) == "zh_CN"
    fake_en = types.SimpleNamespace(get=lambda key, default=None: "en")
    assert AppSettings.language.fget(fake_en) == "en"

    monkeypatch.setattr(AppSettings, "language", property(lambda self: "unknown_lang"))
    dlg = SettingsDialog(AppSettings(), metrics)
    assert dlg.language.currentData() == "zh_CN"
    dlg.close()


# ---------------------------------------------------------------------------
# 22. build_info_from_mpv 不误判码率模式
# ---------------------------------------------------------------------------
def test_build_info_from_mpv_does_not_guess_bitrate_mode(tmp_path):
    from app.core.media_info import build_info_from_mpv

    sample = tmp_path / "sample.mp4"
    sample.write_bytes(b"0" * 100000)

    class _Player:
        def property(self, name, default=None):
            values = {
                "file-format": "mov,mp4,m4a,3gp,3g2,mj2",
                "duration": 10.0,
                "metadata": {},
                "video-params": {},
                "video-frame-info": {"interlaced": False},
                "video-bitrate": 0,
                "audio-bitrate": 0,
                "container-fps": 25.0,
                "chapter-list": [],
                "track-list": [
                    {"id": 1, "type": "video", "codec": "h264",
                     "demux-w": 1920, "demux-h": 1080, "demux-fps": 25},
                    {"id": 2, "type": "audio", "codec": "aac",
                     "demux-bitrate": "128000"},
                ],
            }
            return values.get(name, default)

    info = build_info_from_mpv(_Player(), str(sample))
    assert info.bitrate_mode == "", f"不应猜测码率模式：{info.bitrate_mode}"
    assert info.overall_bitrate


# ---------------------------------------------------------------------------
# 23/24. 录制消息本地化与 update_task 校验
# ---------------------------------------------------------------------------
def _fake_recorder(task, tmp_path, messages=None):
    from app.core.recorder import Recorder

    messages = messages if messages is not None else []
    rec = types.SimpleNamespace(
        _tasks=[task] if task else [],
        _instances={},
        _backend={},
        _retry_count={},
        _ffmpeg_logs={},
        _settings=types.SimpleNamespace(
            record_dir=str(tmp_path), record_format="source"
        ),
        message=types.SimpleNamespace(emit=messages.append),
        taskChanged=types.SimpleNamespace(emit=lambda *a: None),
        _save=lambda: None,
        _notify=lambda t: None,
        _monitor_ffmpeg=lambda t: None,
    )
    rec.find = lambda tid: next((t for t in rec._tasks if t.id == tid), None)
    rec._validate_fields = types.MethodType(Recorder._validate_fields, rec)
    return rec, messages


def test_recorder_messages_are_localized(monkeypatch, tmp_path):
    from app.core.i18n import init_i18n
    from app.core.models import Channel, RecordTask, TaskStatus
    from app.core import recorder as recorder_mod
    from app.core.recorder import Recorder

    monkeypatch.setattr(recorder_mod.QTimer, "singleShot", lambda *a, **k: None)
    monkeypatch.setattr(recorder_mod.ffmpeg_recorder, "has_ffmpeg", lambda: True)
    monkeypatch.setattr(recorder_mod.ffmpeg_recorder, "spawn", lambda *a, **k: object())
    init_i18n("en")
    try:
        rec, messages = _fake_recorder(None, tmp_path)
        task, error = Recorder.add_task(
            rec, Channel(name="CCTV", url="http://example.com/live.ts"),
            "录制", "2099-01-01 10:00", "2099-01-02 11:00", str(tmp_path), "source",
        )
        assert error == "" and task is not None
        assert rec._tasks == [task]
        assert messages[-1] == "Recording task created", messages

        task.start_time = "2099-01-01 10:00"
        task.end_time = "2099-01-01 11:00"
        task.status = TaskStatus.WAITING.value
        rec._tasks = [task]
        messages.clear()
        Recorder._launch(rec, task)
        assert task.status == TaskStatus.RECORDING.value
        assert messages and messages[-1] == "Recording started: CCTV", messages
    finally:
        init_i18n("zh_CN")


def test_update_task_validates_before_writing(tmp_path):
    from app.core.models import RecordTask, TaskStatus
    from app.core.recorder import Recorder

    task = RecordTask(
        id="t1", channel="C", url="http://x", content="old",
        start_time="2099-01-01 10:00", end_time="2099-01-01 11:00",
        record_dir=str(tmp_path), frequency="once",
        status=TaskStatus.WAITING.value,
    )
    rec, _ = _fake_recorder(task, tmp_path)
    blocker = tmp_path / "blocker.txt"
    blocker.write_text("x", encoding="utf-8")

    assert "晚于开始时间" in Recorder.update_task(
        rec, "t1", start_time="2099-01-01 12:00", end_time="2099-01-01 11:00"
    )
    assert "频率" in Recorder.update_task(rec, "t1", frequency="hourly")
    assert "星期" in Recorder.update_task(
        rec, "t1", frequency="weekly", weekdays="", time_start="09:00", time_end="10:00"
    )
    assert "录制目录不可写" in Recorder.update_task(rec, "t1", record_dir=str(blocker))
    # 校验失败时任何字段都不得被写入
    assert task.start_time == "2099-01-01 10:00"
    assert task.frequency == "once"
    assert task.record_dir == str(tmp_path)

    assert Recorder.update_task(
        rec, "t1", channel="C2", content="a/b:c", record_dir=str(tmp_path),
        frequency="daily", time_start="09:00", time_end="10:00",
        start_time="2099-01-01 09:00", end_time="2099-01-01 10:00",
    ) == ""
    assert task.channel == "C2"
    assert task.content == "a_b_c"
    assert task.frequency == "daily"


# ---------------------------------------------------------------------------
# 25. 质检文档与实现对齐
# ---------------------------------------------------------------------------
def test_record_quality_docs_match_implementation():
    from app.core import record_quality

    module_doc = record_quality.__doc__ or ""
    inspect_doc = record_quality.inspect_recording.__doc__ or ""
    gaps_doc = record_quality.timestamp_gaps.__doc__ or ""
    assert "只对**视频流 v:0**" in module_doc
    assert "并不逐流扫描 packet 空洞" in module_doc
    assert "v:0" in inspect_doc
    assert "不检测时间戳回退" in gaps_doc
    assert "扫描**全部流**，逐流统计" not in module_doc


# ---------------------------------------------------------------------------
# 26. ffmpeg 可用性检测不启动子进程且缓存
# ---------------------------------------------------------------------------
def test_has_ffmpeg_cached_without_subprocess(monkeypatch, tmp_path):
    from app.core import ffmpeg_recorder

    exe = tmp_path / "ffmpeg.exe"
    exe.write_bytes(b"fake")

    def _boom(*args, **kwargs):
        raise AssertionError("has_ffmpeg 不应启动子进程")

    monkeypatch.setattr(ffmpeg_recorder, "ffmpeg_path", lambda: str(exe))
    monkeypatch.setattr(ffmpeg_recorder, "subprocess", types.SimpleNamespace(run=_boom))
    monkeypatch.setattr(ffmpeg_recorder, "_HAS_FFMPEG_CACHE", None, raising=False)
    assert ffmpeg_recorder.has_ffmpeg() is True
    # 缓存命中：更换路径但不 refresh 仍返回缓存值
    monkeypatch.setattr(ffmpeg_recorder, "ffmpeg_path", lambda: str(tmp_path / "nope.exe"))
    assert ffmpeg_recorder.has_ffmpeg() is True
    assert ffmpeg_recorder.has_ffmpeg(refresh=True) is False


# ---------------------------------------------------------------------------
# 27. 目录读取异常不冒泡
# ---------------------------------------------------------------------------
def test_directory_read_errors_do_not_propagate(app, metrics, monkeypatch, tmp_path):
    from app.core.settings import AppSettings
    from app.ui import main_window as mw
    from app.ui.player_widget import PlayerWidget

    monkeypatch.setattr(os, "listdir", lambda path: (_ for _ in ()).throw(PermissionError("denied")))

    # 主窗口打开文件夹
    monkeypatch.setattr(mw, "get_existing_directory", lambda *a, **k: str(tmp_path))
    mw.MainWindow._open_folder(types.SimpleNamespace(metrics=None))

    # 视频区拖放目录
    widget = PlayerWidget(metrics)
    dropped: list = []
    widget.filesDropped.connect(dropped.append)
    event = types.SimpleNamespace(
        mimeData=lambda: types.SimpleNamespace(
            urls=lambda: [types.SimpleNamespace(toLocalFile=lambda: str(tmp_path))]
        )
    )
    widget.dropEvent(event)
    assert dropped == []
    widget.close()


# ---------------------------------------------------------------------------
# 已修改设置/历史测试外的附加保护：设置弹窗无效目录提示
# ---------------------------------------------------------------------------
def test_settings_dialog_rejects_unwritable_record_dir(app, metrics, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QDialog, QMessageBox

    from app.core.settings import AppSettings
    from app.ui.settings_dialog import SettingsDialog

    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: warnings.append(str(a[-1])) or QMessageBox.StandardButton.Ok
    )
    blocker = tmp_path / "not_dir.txt"
    blocker.write_text("x", encoding="utf-8")
    dlg = SettingsDialog(AppSettings(), metrics)
    dlg.record_dir.setText(str(blocker))
    dlg._on_ok()
    assert warnings and "录制目录不可写" in warnings[-1]
    assert dlg.result() != QDialog.DialogCode.Accepted
    dlg.close()
