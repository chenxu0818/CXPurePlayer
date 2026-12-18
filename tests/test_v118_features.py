"""v1.1.8 录制稳健性测试。

覆盖两类现场问题：
1. HLS 分片过期 / 网络抖动 -> build_ffmpeg_cmd 的稳健参数；
2. 音轨中途掉轨 / 整体时长短缺 -> QualityReport 的新判定。
"""
from __future__ import annotations

import pytest

from app.core import ffmpeg_recorder
from app.core.record_quality import (
    MAX_STREAM_SPREAD_SECONDS,
    MIN_SHORTFALL_SECONDS,
    GapInfo,
    QualityReport,
)
from app.version import APP_VERSION, APP_VERSION_TAG


# ---------- 版本 ----------
def test_version_is_118():
    assert APP_VERSION == "v1.2.0"
    assert APP_VERSION_TAG == "v1.2.0"


# ---------- ffmpeg 命令稳健参数 ----------
def test_build_cmd_adds_hls_robustness_params():
    cmd = ffmpeg_recorder.build_ffmpeg_cmd(
        "http://x/live/0001_1.m3u8?key=txiptv", "D:/tmp/rec.ts"
    )
    joined = " ".join(cmd)
    # 网络错误自动重连（仅 network error，不含 EOF）
    assert "-reconnect_on_network_error" in cmd and "1" in cmd
    assert "-reconnect_at_eof" not in cmd, "HLS 分片正常 EOF 不应触发重连"
    assert "-reconnect_delay_max" in cmd
    # HLS 源：从最新分片起录，减少过期分片
    assert "-live_start_index" in cmd and "0" in cmd
    # 时间戳规整
    assert "-fflags" in cmd and "+genpts+igndts" in cmd
    assert "-avoid_negative_ts" in cmd and "make_zero" in cmd
    assert "-max_muxing_queue_size" in cmd
    # 仍然保留整流复制全部音轨
    assert "-map" in cmd and "0" in cmd and "copy" in cmd
    assert "D:/tmp/rec.ts" in cmd


def test_build_cmd_non_hls_skips_live_start_index():
    cmd = ffmpeg_recorder.build_ffmpeg_cmd("http://x/live/stream.ts", "D:/tmp/rec.ts")
    assert "-live_start_index" not in cmd, "非 HLS 源不应传 HLS 私有选项"
    # 通用稳健参数仍应存在
    assert "+genpts+igndts" in cmd
    assert "make_zero" in cmd


def test_is_hls_source():
    assert ffmpeg_recorder.is_hls_source("http://x/a.m3u8?key=1")
    assert ffmpeg_recorder.is_hls_source("http://x/a.M3U8")
    assert not ffmpeg_recorder.is_hls_source("http://x/a.ts")
    assert not ffmpeg_recorder.is_hls_source("")


# ---------- 质量报告：音轨错位 ----------
def test_report_detects_stream_duration_mismatch():
    from app.core.record_quality import QualityReport

    report = QualityReport(
        path="x.ts", duration=3325.0,
        stream_durations={"v:0": 3324.6, "a:0": 3164.7, "a:1": 2232.5},
    )
    assert report.stream_spread > 1000
    assert report.has_stream_mismatch
    assert report.is_partial
    text = report.summary()
    assert "音轨时长错位" in text
    assert "a:1=2232s" in text


def test_report_normal_streams_not_partial():
    from app.core.record_quality import QualityReport

    report = QualityReport(
        path="x.ts", duration=3600.0,
        stream_durations={"v:0": 3600.0, "a:0": 3599.5, "a:1": 3599.6},
    )
    assert report.stream_spread < MAX_STREAM_SPREAD_SECONDS
    assert not report.has_stream_mismatch
    assert not report.is_partial


# ---------- 质量报告：时长短缺 ----------
def test_report_detects_shortfall():
    from app.core.record_quality import QualityReport

    # 计划 3600s 实际 3325s -> 短缺 275s
    report = QualityReport(path="x.ts", duration=3325.53, planned_duration=3600.0)
    assert report.shortfall == pytest.approx(275.0, abs=1.0)
    assert report.has_shortfall
    assert report.is_partial
    text = report.summary()
    assert "录制时长不足" in text
    assert "计划 3600s" in text


def test_report_short_positive_not_flagged():
    """计划未知或短缺很小时不误报。"""
    from app.core.record_quality import QualityReport

    assert not QualityReport(path="x.ts", duration=100.0).has_shortfall  # 计划未知
    small = QualityReport(path="x.ts", duration=3590.0, planned_duration=3600.0)
    assert small.shortfall < MIN_SHORTFALL_SECONDS
    assert not small.has_shortfall


# ---------- 组合：真实故障现场 ----------
def test_report_full_incident_scenario():
    """复现本次 CCTV1 文件：空洞 + 音轨错位 + 短缺同时出现。"""
    from app.core.record_quality import QualityReport

    report = QualityReport(
        path="x.ts", duration=3325.53, planned_duration=3600.0,
        gaps=[GapInfo(start=i * 250.0, end=i * 250.0 + 10.0) for i in range(13)],
        stream_durations={"v:0": 3324.6, "a:0": 3164.7, "a:1": 2232.5},
    )
    assert report.is_partial
    text = report.summary()
    assert "时间戳空洞" in text
    assert "音轨时长错位" in text
    assert "录制时长不足" in text
