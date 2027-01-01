"""v1.2.3 高优先级缺陷修复回归测试。

覆盖：
1. 缓存清理只扫描 <TEMP>/CXPurePlayer 专属目录（不扫 TEMP 根，排除当前 _MEIPASS）。
2. 退出清理 _finalize_exit 各步骤独立容错；退出确认取消/保持录制语义。
3. 更新链路：下载地址白名单、SHA256SUMS 解析、下载校验与大小上限。
4. 截图格式设置贯通（png/jpg/webp/bmp），对话框默认后缀跟随设置。
5. 外挂轨道使用 mpv 真实 track id，并读取 external / external-filename。
6. 录制重试守卫、关闭/取消写尾与 shutdown(stop_recordings=False)。
7. 频道/任务 JSON 容错与保存失败清理临时文件；录制对话框损坏 weekdays 不崩溃。
8. 截图对话框在后台线程运行中关闭不崩溃（线程收尾保护）。
"""
from __future__ import annotations

import hashlib
import json
import os
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# ---------------------------------------------------------------------------
# 1. 缓存清理只扫专属目录
# ---------------------------------------------------------------------------
def test_cleanup_only_scans_dedicated_dir(tmp_path, monkeypatch):
    import tempfile as _tempfile

    from app.core import cleanup

    monkeypatch.setattr(_tempfile, "gettempdir", lambda: str(tmp_path))
    assert not hasattr(cleanup, "legacy_temp_root")

    dedicated = tmp_path / "CXPurePlayer"
    dedicated.mkdir()
    (dedicated / "cxp_shot.png").write_bytes(b"a")
    (dedicated / "cx_old_v101.tmp").write_bytes(b"b")
    (dedicated / "other.txt").write_bytes(b"c")
    (dedicated / "cxvc-filmstrip").mkdir()
    (dedicated / "cx-video-cutter-cache").mkdir()
    # 历史 _MEI 解压目录（含本项目 libmpv）应纳入
    mei_old = dedicated / "_MEI111"
    (mei_old / "bin").mkdir(parents=True)
    (mei_old / "bin" / "libmpv-2.dll").write_bytes(b"dll")
    (mei_old / "cx_inner.txt").write_bytes(b"inner")
    # 当前运行中的 _MEIPASS 必须排除（防止删掉正在使用的解压目录）
    mei_current = dedicated / "_MEI222"
    (mei_current / "bin").mkdir(parents=True)
    (mei_current / "bin" / "libmpv-2.dll").write_bytes(b"dll")
    monkeypatch.setattr(cleanup.sys, "_MEIPASS", str(mei_current), raising=False)

    # TEMP 根下的 cx* / _MEI* 均不再纳入（只扫专属目录）
    (tmp_path / "cx_other_tool.tmp").write_bytes(b"x")
    (tmp_path / "cx_thirdparty_dir").mkdir()
    mei_root = tmp_path / "_MEI999"
    (mei_root / "bin").mkdir(parents=True)
    (mei_root / "bin" / "libmpv-2.dll").write_bytes(b"dll")

    entries = cleanup.cache_entries()
    names = {e.name for e in entries}
    assert names == {"cxp_shot.png", "cx_old_v101.tmp", "_MEI111"}, names
    assert all(os.path.dirname(e.path) == str(dedicated) for e in entries)
    # 目录只列一条，不展开内部文件
    assert not any("cx_inner.txt" in e.name for e in entries)


# ---------------------------------------------------------------------------
# 2. 退出清理容错
# ---------------------------------------------------------------------------
class _Boom:
    def __init__(self, name, calls):
        self.name = name
        self.calls = calls

    def __call__(self, *args, **kwargs):
        self.calls.append((self.name, args, kwargs))
        raise RuntimeError(f"{self.name} boom")

    def __getattr__(self, item):
        raise RuntimeError(f"{self.name}.{item} boom")


def test_finalize_exit_continues_after_errors_and_forwards_flag():
    from app.ui.main_window import MainWindow

    calls = []

    class _Tray:
        def hide(self):
            calls.append("tray.hide")
            raise RuntimeError("tray boom")

    class _Recorder:
        def shutdown(self, stop_recordings=True):
            calls.append(("recorder.shutdown", stop_recordings))
            raise RuntimeError("recorder boom")

    class _Player:
        def shutdown(self):
            calls.append("player.shutdown")
            raise RuntimeError("player boom")

    fake = types.SimpleNamespace(
        _exit_finalized=False,
        _tray=_Tray(),
        recorder=_Recorder(),
        player=_Player(),
        _save_playback_position=lambda: calls.append("save_pos") or (_ for _ in ()).throw(
            RuntimeError("save boom")
        ),
        _quit_app=lambda: calls.append("quit_app"),
    )
    MainWindow._finalize_exit(fake, stop_recordings=False)
    assert fake._exit_finalized is True
    assert "save_pos" in calls
    assert ("recorder.shutdown", False) in calls
    assert "player.shutdown" in calls
    assert calls[-1] == "quit_app"

    # 二次调用幂等：不再重复清理
    before = len(calls)
    MainWindow._finalize_exit(fake)
    assert len(calls) == before


# ---------------------------------------------------------------------------
# 3. 更新校验
# ---------------------------------------------------------------------------
def test_update_download_url_trusted_hosts():
    from app.core.update_checker import is_trusted_download_url

    good = [
        "https://github.com/chenxu0818/CXPurePlayer/releases/download/v1.2.3/a.exe",
        "https://objects.githubusercontent.com/github-production-release-asset/x",
        "https://release-assets.githubusercontent.com/x",
        "https://api.github.com/repos/x/y/releases/assets/1",
    ]
    for url in good:
        assert is_trusted_download_url(url), url

    bad = [
        "http://github.com/a/b.exe",
        "https://evil.example.com/a.exe",
        "https://github.com.evil.com/a.exe",
        "https://github.com@evil.com/a.exe",
        "https://evil.com/?u=https://github.com/a",
        "file:///C:/Windows/System32/cmd.exe",
        "javascript:alert(1)",
        "",
        None,
        "https://raw.githubusercontent.com/a.exe",
    ]
    for url in bad:
        assert not is_trusted_download_url(url), url


def test_update_asset_names_and_checksum_parse():
    from app.core.update_checker import (
        _safe_asset_name, checksum_asset, parse_checksum, windows_asset,
    )

    assert _safe_asset_name("CXPurePlayer-v1.2.3-win-x64.exe") == (
        "CXPurePlayer-v1.2.3-win-x64.exe"
    )
    for bad in ("", "..", ".", "a/b.exe", "a\\b.exe", "..\\a.exe", "c:a.exe"):
        assert _safe_asset_name(bad) == "", bad

    digest = "a" * 64
    data = {
        "assets": [
            {"name": "../evil-win-x64.exe", "browser_download_url": "https://evil/e.exe"},
            {"name": "CXPurePlayer-v1.2.3-win-x64.exe",
             "browser_download_url": "https://github.com/x/e.exe"},
            {"name": "SHA256SUMS.txt",
             "browser_download_url": "https://github.com/x/SHA256SUMS.txt"},
        ]
    }
    url, name = windows_asset(data)
    assert name == "CXPurePlayer-v1.2.3-win-x64.exe"
    assert url == "https://github.com/x/e.exe"
    sha_url, sha_name = checksum_asset(data)
    assert sha_name == "SHA256SUMS.txt" and sha_url.endswith("SHA256SUMS.txt")

    manifest = (
        "# comment\n"
        f"{'B' * 64}  other.exe\n"
        f"{digest.upper()}  CXPurePlayer-v1.2.3-win-x64.exe\n"
        "not-a-hash  CXPurePlayer-v1.2.3-win-x64.exe\n"
    )
    assert parse_checksum(manifest, "cxpureplayer-v1.2.3-win-x64.exe") == digest
    assert parse_checksum(manifest, "missing.exe") == ""
    assert parse_checksum(f"{digest}  *CXPurePlayer-v1.2.3-win-x64.exe",
                          "CXPurePlayer-v1.2.3-win-x64.exe") == digest
    # 仅一行裸哈希可回退匹配
    assert parse_checksum(digest + "\n", "any.exe") == digest
    assert parse_checksum(f"{digest}\n{'c' * 64}\n", "any.exe") == ""


class _FakeResponse:
    def __init__(self, data: bytes, length: int | None = None):
        self._data = data
        self._pos = 0
        self.headers = {
            "Content-Length": str(len(data) if length is None else length)
        }

    def read(self, size: int = -1) -> bytes:
        if self._pos >= len(self._data):
            return b""
        chunk = self._data[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _run_downloader(monkeypatch, url, target, expected_sha, data, length=None):
    from app.core.update_checker import UpdateDownloader

    monkeypatch.setattr(
        UpdateDownloader, "_open",
        lambda self, use_proxy: _FakeResponse(data, length),
    )
    ok, failed, progress, logs = [], [], [], []
    dl = UpdateDownloader(url, target, expected_sha)
    dl.finished_ok.connect(ok.append)
    dl.failed.connect(failed.append)
    dl.progress.connect(progress.append)
    dl.run()
    return ok, failed, progress, logs


def test_downloader_rejects_untrusted_missing_hash_and_checksum(tmp_path, app, monkeypatch):
    from app.core.update_checker import MAX_DOWNLOAD_BYTES

    target = str(tmp_path / "new.exe")
    data = b"hello world"
    good_sha = hashlib.sha256(data).hexdigest()

    # 非可信地址
    ok, failed, _p, _l = _run_downloader(
        monkeypatch, "http://evil.example.com/e.exe", target, good_sha, data
    )
    assert not ok and failed and "不可信" in failed[-1]
    assert not os.path.exists(target)

    # 缺少校验值
    ok, failed, _p, _l = _run_downloader(
        monkeypatch, "https://github.com/x/e.exe", target, "", data
    )
    assert not ok and failed and "SHA256" in failed[-1]

    # 校验不匹配：删除 .part，不落目标文件
    ok, failed, _p, _l = _run_downloader(
        monkeypatch, "https://github.com/x/e.exe", target, "0" * 64, data
    )
    assert not ok and failed and "校验失败" in failed[-1]
    assert not os.path.exists(target) and not os.path.exists(target + ".part")

    # 大小超限（头部声明）
    ok, failed, _p, _l = _run_downloader(
        monkeypatch, "https://github.com/x/e.exe", target, good_sha, data,
        length=MAX_DOWNLOAD_BYTES + 1,
    )
    assert not ok and failed and "超出" in failed[-1]
    assert not os.path.exists(target + ".part")

    # 正常下载并校验通过
    ok, failed, progress, _l = _run_downloader(
        monkeypatch, "https://github.com/x/e.exe", target, good_sha, data
    )
    assert ok and not failed
    assert open(target, "rb").read() == data
    assert not os.path.exists(target + ".part")
    assert progress and progress[-1] == 100


def test_update_checker_pipeline(monkeypatch, app):
    from app.core.update_checker import UpdateChecker

    digest = "d" * 64
    url = "https://github.com/chenxu0818/CXPurePlayer/releases/download/v9.9.9/e.exe"
    sha_url = "https://github.com/chenxu0818/CXPurePlayer/releases/download/v9.9.9/SHA256SUMS.txt"
    release = {
        "tag_name": "v9.9.9",
        "assets": [
            {"name": "CXPurePlayer-v9.9.9-win-x64.exe", "browser_download_url": url},
            {"name": "SHA256SUMS.txt", "browser_download_url": sha_url},
        ],
    }

    def make_release(**overrides):
        data = json.loads(json.dumps(release))
        data.update(overrides)
        return data

    # 正常流程：找到新版并带出校验值
    c = UpdateChecker()
    monkeypatch.setattr(c, "_fetch_json", lambda _u: make_release())
    monkeypatch.setattr(
        c, "_fetch_checksum_text",
        lambda _u: f"{digest}  CXPurePlayer-v9.9.9-win-x64.exe\n",
    )
    found, results = [], []
    c.found.connect(lambda *args: found.append(args))
    c.result.connect(lambda kind, text: results.append((kind, text)))
    c.run()
    assert found == [("v9.9.9", url, "CXPurePlayer-v9.9.9-win-x64.exe", digest)]
    assert results and results[-1][0] == "warning"

    # 缺少校验清单资产 → 报错且不提示下载
    c2 = UpdateChecker()
    bad_release = make_release(assets=[
        {"name": "CXPurePlayer-v9.9.9-win-x64.exe", "browser_download_url": url}
    ])
    monkeypatch.setattr(c2, "_fetch_json", lambda _u: bad_release)
    found2, results2 = [], []
    c2.found.connect(lambda *args: found2.append(args))
    c2.result.connect(lambda kind, text: results2.append((kind, text)))
    c2.run()
    assert not found2
    assert results2 and results2[-1][0] == "error" and "校验文件" in results2[-1][1]

    # 下载地址不可信 → 报错
    c3 = UpdateChecker()
    bad_url_release = {
        "tag_name": "v9.9.9",
        "assets": [
            {"name": "CXPurePlayer-v9.9.9-win-x64.exe",
             "browser_download_url": "http://evil.example.com/e.exe"},
            {"name": "SHA256SUMS.txt", "browser_download_url": sha_url},
        ],
    }
    monkeypatch.setattr(c3, "_fetch_json", lambda _u: bad_url_release)
    results3 = []
    c3.result.connect(lambda kind, text: results3.append((kind, text)))
    c3.run()
    assert results3 and results3[-1][0] == "error" and "不可信" in results3[-1][1]


# ---------------------------------------------------------------------------
# 4. 截图格式
# ---------------------------------------------------------------------------
def test_screenshot_format_helpers_and_real_save(tmp_path, app):
    from PySide6.QtGui import QColor, QImage

    from app.core.screenshot import (
        SUPPORTED_IMAGE_FORMATS, _convert_png, _save_image, format_from_path,
        normalize_format,
    )

    assert SUPPORTED_IMAGE_FORMATS == ("png", "jpg", "webp", "bmp")
    assert normalize_format("JPEG") == "jpg"
    assert normalize_format(".webp") == "webp"
    assert normalize_format("bmp") == "bmp"
    assert normalize_format("gif") == "png"
    assert normalize_format("", default="jpg") == "jpg"
    assert format_from_path("a/b/c.JPG") == "jpg"
    assert format_from_path("noext") == ""
    assert format_from_path("x.gif") == ""

    img = QImage(24, 18, QImage.Format.Format_RGB32)
    img.fill(QColor("#cc3344"))
    for fmt in SUPPORTED_IMAGE_FORMATS:
        out = tmp_path / f"img.{fmt}"
        assert _save_image(img, str(out), fmt), fmt
        assert out.exists() and out.stat().st_size > 0, fmt
        loaded = QImage(str(out))
        assert not loaded.isNull(), fmt
        assert loaded.width() == 24 and loaded.height() == 18, fmt

    png = tmp_path / "src.png"
    assert _save_image(img, str(png), "png")
    for fmt in SUPPORTED_IMAGE_FORMATS:
        target = tmp_path / f"conv.{fmt}"
        assert _convert_png(str(png), str(target), fmt), fmt
        assert target.exists() and target.stat().st_size > 0, fmt
        assert not QImage(str(target)).isNull(), fmt


def test_screenshot_dialog_default_suffix_follows_setting(app, metrics):
    from app.ui.screenshot_dialogs import ContinuousDialog, ThumbnailDialog

    class _FakePlayer:
        def __init__(self, path):
            self._path = path

        def property(self, name, default=None):
            return self._path if name == "path" else default

        def pause(self, value):
            pass

    player = _FakePlayer("D:/videos/测试影片.mp4")
    for fmt, suffix in (("png", ".png"), ("jpg", ".jpg"),
                        ("webp", ".webp"), ("bmp", ".bmp")):
        dlg = ThumbnailDialog(metrics, player, fmt=fmt)
        assert dlg.output_edit.text().endswith("_thumbnail" + suffix), fmt
        assert dlg._fmt == fmt
        dlg.close()
        dlg2 = ContinuousDialog(metrics, player, fmt=fmt)
        assert dlg2._fmt == fmt
        dlg2.close()
    # 未知格式归一为 png
    dlg = ThumbnailDialog(metrics, player, fmt="gif")
    assert dlg._fmt == "png" and dlg.output_edit.text().endswith(".png")
    dlg.close()


def test_snapshot_dialog_close_while_worker_running_does_not_crash(app, metrics):
    """后台任务仍在运行时点关闭/销毁对话框，不能再出现线程销毁崩溃。"""
    import time

    from app.ui.screenshot_dialogs import _BaseSnapshotDialog

    class _FakePlayer:
        def __init__(self):
            self.paused = False

        def property(self, name, default=None):
            return self.paused if name == "pause" else default

        def pause(self, value):
            self.paused = bool(value)

    def slow_task(progress, cancelled):
        for _ in range(20):
            if cancelled():
                break
            time.sleep(0.02)
        return True, "ok"

    player = _FakePlayer()
    dlg = _BaseSnapshotDialog(metrics, player)
    dlg._begin(slow_task)
    # 运行中请求关闭：应转为取消并保持窗口，不销毁运行中的线程
    dlg.reject()
    assert dlg._close_pending is True
    assert dlg._cancelled is True
    # 等待线程真正结束并处理队列，线程结束回调会静默关闭对话框
    dlg._worker.wait(3000)
    app.processEvents()
    assert dlg._worker is None
    assert not dlg.isVisible()
    assert player.paused is False


# ---------------------------------------------------------------------------
# 5. 外挂轨道
# ---------------------------------------------------------------------------
def test_mpv_track_list_external_flags_and_real_ids():
    from app.core.mpv_player import MpvPlayer

    player = MpvPlayer()
    try:
        captured = []
        player.tracksChanged.connect(captured.append)
        player._on_track_list("track-list", [
            {"type": "audio", "id": 1, "codec": "aac", "lang": "jpn", "title": "主音轨"},
            {"type": "audio", "id": 4, "codec": "mp3", "lang": "",
             "title": "ext.mp3", "external": True,
             "external-filename": "D:/sub/ext.mp3"},
            {"type": "sub", "id": 3, "codec": "subrip", "title": "外挂字幕",
             "external": True, "external-filename": "D:/sub/a.srt"},
            {"type": "video", "id": 2, "codec": "h264"},
        ])
        assert captured
        tracks = captured[-1]
        audio = tracks["audio"]
        assert [t.index for t in audio] == [1, 4]
        assert audio[0].external is False and audio[0].path == ""
        assert audio[1].external is True and audio[1].path == "D:/sub/ext.mp3"
        sub = tracks["sub"]
        assert sub[0].index == 3 and sub[0].external is True
        assert sub[0].path == "D:/sub/a.srt"

        # _track_ids / _wait_new_track_id 基于 mpv 真实 track-list
        listing = [
            {"type": "sub", "id": 1},
            {"type": "sub", "id": 5},
            {"type": "audio", "id": 2},
        ]
        player.property = lambda name, default=None: (
            listing if name == "track-list" else default
        )
        assert player._track_ids("sub") == {1, 5}
        assert player._track_ids("audio") == {2}
        assert player._track_ids("video") == set()
        assert player._wait_new_track_id("sub", {1}, timeout=0.2) == 5
        assert player._wait_new_track_id("sub", {1, 5}, timeout=0.05) == 0
        assert player._wait_new_track_id("sub", None, timeout=0.05) == 0
    finally:
        player.shutdown()


# ---------------------------------------------------------------------------
# 6. 录制重试守卫与关闭语义
# ---------------------------------------------------------------------------
class _Task:
    def __init__(self, tid, status, end_time=""):
        self.id = tid
        self.status = status
        self.end_time = end_time


def test_recorder_retry_launch_guards():
    from app.core.models import TaskStatus
    from app.core.recorder import Recorder

    task = _Task("t1", TaskStatus.RECORDING.value, "2099-01-01 10:00")
    fake = types.SimpleNamespace(
        _instances={},
        _tasks=[task],
        launched=[],
        find=lambda tid: task if tid == task.id else None,
        _launch=lambda t, retry=False: fake.launched.append((t.id, retry)),
    )

    # 等待中/已完成任务不再开录
    task.status = TaskStatus.WAITING.value
    Recorder._retry_launch(fake, "t1")
    assert fake.launched == []
    task.status = TaskStatus.COMPLETED.value
    Recorder._retry_launch(fake, "t1")
    assert fake.launched == []
    # 任务不存在
    Recorder._retry_launch(fake, "missing")
    assert fake.launched == []
    # 已存在实例
    task.status = TaskStatus.RECORDING.value
    fake._instances = {"t1": object()}
    Recorder._retry_launch(fake, "t1")
    assert fake.launched == []
    # 已过结束时间
    fake._instances = {}
    task.end_time = "2000-01-01 00:00"
    Recorder._retry_launch(fake, "t1")
    assert fake.launched == []
    # 正常重试
    task.end_time = "2099-01-01 10:00"
    Recorder._retry_launch(fake, "t1")
    assert fake.launched == [("t1", True)]


def test_recorder_launch_retry_requires_recording_status():
    from app.core.models import TaskStatus
    from app.core.recorder import Recorder

    fake = types.SimpleNamespace(_instances={})
    for status in (TaskStatus.WAITING.value, TaskStatus.COMPLETED.value):
        task = _Task("t2", status)
        # 应在访问其它属性前直接返回，不抛异常
        Recorder._launch(fake, task, retry=True)


def test_recorder_shutdown_keep_recording_only_terminates(monkeypatch):
    from app.core import recorder as rec_mod

    stopped = []

    class _FF:
        def stop(self, inst):
            stopped.append(inst)

    class _Instance:
        def __init__(self):
            self.stream_record = "D:/out.mkv"
            self.terminated = False

        def terminate(self):
            self.terminated = True

    monkeypatch.setattr(rec_mod.ffmpeg_recorder, "stop", lambda inst: stopped.append(inst))
    ff_inst, mpv_inst = object(), _Instance()
    fake = types.SimpleNamespace(
        _instances={"a": ff_inst, "b": mpv_inst},
        _backend={"a": "ffmpeg", "b": "mpv"},
        _retry_count={"a": 1, "b": 2},
        stop_timer=lambda: None,
        stop_task=lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应正常收尾")),
    )
    rec_mod.Recorder.shutdown(fake, stop_recordings=False)
    assert stopped == [ff_inst]
    assert mpv_inst.stream_record == ""
    assert mpv_inst.terminated is True
    assert fake._instances == {}
    assert fake._retry_count == {}

    # stop_recordings=True 时走正常收尾
    calls = []
    fake2 = types.SimpleNamespace(
        _instances={"a": object(), "b": object()},
        _backend={"a": "ffmpeg", "b": "mpv"},
        _retry_count={"a": 1},
        stop_timer=lambda: None,
        stop_task=lambda tid, user=True: calls.append((tid, user)),
    )
    rec_mod.Recorder.shutdown(fake2, stop_recordings=True)
    assert sorted(calls) == [("a", False), ("b", False)]
    assert fake2._retry_count == {}


# ---------------------------------------------------------------------------
# 7. 模型 / 存储容错 & 录制对话框
# ---------------------------------------------------------------------------
def test_channel_enabled_bool_and_validation():
    from app.core.models import Channel

    for raw in ("1", "true", "TRUE", "yes", "On", " true "):
        assert Channel.from_dict({"name": "a", "url": "u", "enabled": raw}).enabled is True
    for raw in ("0", "false", "", "no", "off", None):
        assert Channel.from_dict({"name": "a", "url": "u", "enabled": raw}).enabled is False
    assert Channel.from_dict({"name": "a", "url": "u", "enabled": 0}).enabled is False
    assert Channel.from_dict({"name": "a", "url": "u", "enabled": 1}).enabled is True
    with pytest.raises(ValueError):
        Channel.from_dict({"name": "  ", "url": ""})


def test_store_load_skips_corrupt_and_save_cleans_temp(tmp_path, monkeypatch):
    from app.core import iptv_store
    from app.core.models import Channel, RecordTask

    monkeypatch.setattr(iptv_store, "user_data_root", lambda: str(tmp_path))

    (tmp_path / "channels.json").write_text(json.dumps([
        Channel(name="CCTV1", url="http://example.com/1").to_dict(),
        "not-a-dict",
        {"name": "", "url": ""},
        {"name": "CCTV2", "url": "http://example.com/2", "enabled": "false"},
    ]), encoding="utf-8")
    channels = iptv_store.ChannelStore().load_channels()
    assert [c.name for c in channels] == ["CCTV1", "CCTV2"]
    assert channels[1].enabled is False

    good_task = RecordTask(id="ok1", channel="CCTV1", url="http://example.com/1").to_dict()
    (tmp_path / "recordings.json").write_text(json.dumps([
        good_task,
        123,
        {"id": "broken"},  # 缺少 channel -> from_dict 抛 TypeError，应跳过
    ]), encoding="utf-8")
    tasks = iptv_store.RecordStore().load_tasks()
    assert [t.id for t in tasks] == ["ok1"]

    # 非法 JSON -> 返回空列表不崩溃
    (tmp_path / "recordings.json").write_text("{not json", encoding="utf-8")
    assert iptv_store.RecordStore().load_tasks() == []

    # 保存失败：不留 .cxp_* 临时文件
    monkeypatch.setattr(iptv_store.json, "dump",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    store = iptv_store.ChannelStore()
    assert store.save([Channel(name="A", url="http://u").to_dict()]) is False
    leftovers = [n for n in os.listdir(tmp_path) if n.startswith(".cxp_")]
    assert leftovers == [], leftovers


def test_record_dialog_load_corrupted_weekdays(app, metrics):
    from PySide6.QtCore import QDate

    from app.core.i18n import init_i18n
    from app.core.models import Channel, RecordTask
    from app.core.settings import AppSettings
    from app.ui.record_dialog import RecordDialog

    init_i18n("zh_CN")
    task = RecordTask(
        id="t1", channel="CCTV1", content="新闻联播",
        start_time="2099-01-01 19:00", end_time="2099-01-01 19:30",
        frequency="weekly", weekdays="乱码,x,1,9,3,,abc",
    )
    channels = [Channel(name="CCTV1", url="http://example.com/1")]
    dlg = RecordDialog(AppSettings(), channels, metrics, task=task)
    checked = [i for i, box in enumerate(dlg.weekday_boxes) if box.isChecked()]
    assert checked == [1, 3], checked
    assert dlg.content.text() == "新闻联播"
    dlg.close()

    # 自定义日期中有损坏 token 也不能崩
    task2 = RecordTask(
        id="t2", channel="CCTV1",
        start_time="2099-01-01 19:00", end_time="2099-01-01 19:30",
        frequency="custom", custom_dates="bad,2099-02-01,,2099-13-40,2099-03-05",
    )
    dlg2 = RecordDialog(AppSettings(), channels, metrics, task=task2)
    dates = [d.toString("yyyy-MM-dd") for d in dlg2._custom_dates]
    assert dates == ["2099-02-01", "2099-03-05"], dates
    dlg2.close()


# ---------------------------------------------------------------------------
# 8. 退出确认 / 更新后退出链路
# ---------------------------------------------------------------------------
class _FakeEvent:
    def __init__(self):
        self.accepted = False
        self.ignored = False

    def accept(self):
        self.accepted = True

    def ignore(self):
        self.ignored = True


def test_close_event_recording_prompt_semantics(monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.core.models import TaskStatus
    import app.ui.main_window as mw

    task = types.SimpleNamespace(status=TaskStatus.RECORDING.value)
    asked = []
    monkeypatch.setattr(
        mw.QMessageBox, "question",
        lambda *a, **k: (asked.append((a, k)) or QMessageBox.StandardButton.Cancel),
    )

    def make_fake():
        fake = types.SimpleNamespace(
            _force_quit=True,
            _exit_finalized=False,
            settings=types.SimpleNamespace(close_action="exit"),
            _tray=types.SimpleNamespace(isVisible=lambda: False),
            recorder=types.SimpleNamespace(tasks=[task]),
            finalize_calls=[],
        )
        fake._finalize_exit = (
            lambda stop_recordings=True: fake.finalize_calls.append(stop_recordings)
        )
        return fake

    # 取消：不退出、不清理、事件被忽略
    fake = make_fake()
    ev = _FakeEvent()
    mw.MainWindow.closeEvent(fake, ev)
    assert ev.ignored and not ev.accepted
    assert fake._force_quit is False
    assert fake.finalize_calls == []
    args, kwargs = asked[-1]
    buttons = args[3]
    default = args[4] if len(args) > 4 else kwargs.get("defaultButton")
    assert buttons & QMessageBox.StandardButton.Cancel
    assert buttons & QMessageBox.StandardButton.Yes
    assert buttons & QMessageBox.StandardButton.No
    assert default == QMessageBox.StandardButton.Cancel

    # 是：停止录制并保存
    fake = make_fake()
    monkeypatch.setattr(mw.QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.Yes)
    ev = _FakeEvent()
    mw.MainWindow.closeEvent(fake, ev)
    assert ev.accepted and not ev.ignored
    assert fake.finalize_calls == [True]

    # 否：保持任务（停止采集但保留录制中状态），不保存为完成
    fake = make_fake()
    monkeypatch.setattr(mw.QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.No)
    ev = _FakeEvent()
    mw.MainWindow.closeEvent(fake, ev)
    assert ev.accepted and not ev.ignored
    assert fake.finalize_calls == [False]


def test_update_dialog_quit_chain_only_launches_when_finalized(monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    import app.ui.update_dialog as ud

    monkeypatch.setattr(ud.QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.Yes)
    launched = []
    monkeypatch.setattr(ud.QProcess, "startDetached",
                        lambda *a, **k: launched.append((a, k)) or True)

    class _Window:
        def __init__(self, accept):
            self._exit_finalized = False
            self._accept = accept
            self.calls = 0

        def _quit_from_tray(self):
            self.calls += 1
            if self._accept:
                self._exit_finalized = True

    def make_dialog(window):
        dlg = types.SimpleNamespace(
            status=types.SimpleNamespace(setText=lambda _t: None),
            parent=lambda: window,
        )
        return dlg

    # 退出清理已完成 -> 启动新版
    win = _Window(accept=True)
    ud.UpdateDialog._on_downloaded(make_dialog(win), "C:/app/new.exe")
    assert win.calls == 1 and len(launched) == 1
    args, kwargs = launched[0]
    assert args[0] == "C:/app/new.exe"
    assert args[2] == "C:/app" and kwargs.get("workingDirectory", "C:/app") == "C:/app"

    # 用户在退出确认中取消 -> 不启动新版
    launched.clear()
    win = _Window(accept=False)
    ud.UpdateDialog._on_downloaded(make_dialog(win), "C:/app/new.exe")
    assert win.calls == 1 and launched == []
