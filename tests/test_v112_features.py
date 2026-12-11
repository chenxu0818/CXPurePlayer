"""v1.1.2 回归：ffmpeg 错误日志、时间戳空洞检测、部分录制标记。"""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core.models import TaskStatus
from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_version_is_112():
    assert APP_VERSION == "v1.1.3"
    assert APP_VERSION_TAG == "v1.1.3"


def test_timestamp_gaps_detects_hls_sized_holes():
    from app.core.record_quality import timestamp_gaps

    # 25fps 连续帧，中间插入 5s / 10s 两个空洞，末尾再加一个 0.04s 正常间隔。
    stamps = [i * 0.04 for i in range(0, 50)]
    stamps += [10.0 + i * 0.04 for i in range(0, 50)]   # 5s 空洞（2.0 -> 10.0）
    stamps += [20.0 + i * 0.04 for i in range(0, 50)]   # 10s 空洞（11.96 -> 20.0）
    gaps = timestamp_gaps(stamps)
    assert len(gaps) == 2, f"应检测到 2 个空洞，实际 {len(gaps)}: {gaps}"
    assert abs(gaps[0].length - 8.0) < 0.1, gaps[0]
    assert abs(gaps[1].length - 8.04) < 0.1, gaps[1]


def test_timestamp_gaps_ignores_normal_frame_intervals():
    from app.core.record_quality import timestamp_gaps

    stamps = [i * 0.04 for i in range(500)]
    assert timestamp_gaps(stamps) == []


def test_quality_report_partial_thresholds():
    from app.core.record_quality import GapInfo, QualityReport

    # 35 分钟录制里 85 个约 5s 空洞：累计 425s、占比 20% -> 部分录制。
    many = QualityReport(
        duration=1585.0,
        gaps=[GapInfo(start=i * 18.0, end=i * 18.0 + 5.0) for i in range(85)],
    )
    assert many.is_partial
    assert "时间戳空洞" in many.summary()

    # 单个 15s 空洞也应标记。
    single = QualityReport(duration=600.0, gaps=[GapInfo(start=100.0, end=116.0)])
    assert single.is_partial

    # 2s 空洞不算异常。
    small = QualityReport(duration=600.0, gaps=[GapInfo(start=100.0, end=102.0)])
    assert not small.is_partial

    # 无空洞不算异常。
    assert not QualityReport(duration=600.0).is_partial


def test_summarize_ffmpeg_log_extracts_source_errors():
    from app.core.record_quality import summarize_ffmpeg_log

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "ffmpeg.log")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("[hls] skipping 1 segments ahead, expired from playlists\n")
            fh.write("[mpegts] Packet corrupt (stream = 0, dts = 123)\n")
            fh.write("[mpegts] PES packet size mismatch\n")
            fh.write("[h264] Reinit context to 1920x1088\n")
        summary = summarize_ffmpeg_log(path)
        assert "expired from playlists" in summary
        assert "packet corrupt" in summary
        assert "pes packet size mismatch" in summary
        assert "Reinit" not in summary, "非关键行不应进入摘要"


def test_stderr_log_path_uses_log_dir():
    from app.core.ffmpeg_recorder import stderr_log_path
    from app.core.settings import user_data_root

    path = stderr_log_path(r"D:\dvb\test.ts", "abc123")
    assert path.startswith(os.path.join(user_data_root(), "log"))
    assert path.endswith(".log")
    assert "abc123" in path


def test_recorder_marks_partial_after_quality_check(monkeypatch):
    """stop_task 完成后异步扫描；这里直接驱动回调验证状态翻转。"""
    from app.core.models import RecordTask
    from app.core.recorder import Recorder
    from app.core.record_quality import GapInfo, QualityReport
    from app.core.settings import AppSettings

    _app()
    rec = Recorder(AppSettings())
    task = RecordTask(
        id="quality-test", channel="CCTV9", url="http://example.com/live.m3u8",
        status=TaskStatus.COMPLETED.value, output=r"D:\dvb\fake.ts",
        size=1024,
    )
    rec._tasks.append(task)
    report = QualityReport(
        path=task.output,
        duration=1585.0,
        gaps=[GapInfo(start=i * 18.0, end=i * 18.0 + 5.0) for i in range(85)],
    )
    rec._finish_quality_check(task, report)
    assert task.status == TaskStatus.PARTIAL.value
    assert "时间戳空洞" in task.error
    assert "部分录制" in task.status


def test_quality_check_thread_emits_report():
    """后台线程对无空洞文件返回空报告，不应误标部分录制。"""
    from PySide6.QtCore import QEventLoop, QTimer

    from app.core.recorder import _QualityCheckThread

    _app()
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "empty.ts")
        with open(path, "wb"):
            pass
        worker = _QualityCheckThread(path, "empty-test")
        received = []
        worker.result.connect(lambda tid, report: received.append((tid, report)))
        worker.start()
        loop = QEventLoop()
        QTimer.singleShot(3000, loop.quit)
        worker.finished.connect(loop.quit)
        loop.exec()
        assert received and received[0][0] == "empty-test"
        assert not received[0][1].is_partial
