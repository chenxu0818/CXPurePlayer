"""录制质量检查：分析时间戳空洞、汇总 ffmpeg 错误，判定「部分录制」。

ffmpeg 整流录制（``-c copy``）不解码、不纠错，源 HLS 的坏片/过期分片会被
直接跳过，在输出文件里留下 5s/10s 的时间戳空洞。播放器（libmpv）会自动
重置时间轴跳过这些空洞，所以看起来流畅，但文件数据确实缺失。

本模块提供：
- ``GAP_THRESHOLD`` 等阈值常量；
- ``timestamp_gaps()``：从 ffprobe 的 packet 时间戳里统计空洞；
- ``inspect_recording()``：ffprobe 扫描全部流，返回质量报告；
- ``summarize_ffmpeg_log()``：从 ffmpeg stderr 日志里提取关键错误摘要。

实现与文档对齐（v1.2.4 起）：
- 时间戳空洞只对**视频流 v:0** 的 packet 时间戳统计；``timestamp_gaps()``
  会先把时间戳升序排序再比较相邻间隔，因此只能发现正向空洞，不能发现
  时间戳回退。
- 全部音视频流的时长通过 ``ffprobe -show_entries stream=duration`` 读取，
  仅用于 ``stream_spread`` 多轨时长错位检测（如某条音轨中途停止写入，
  比视频短十几分钟）；并不逐流扫描 packet 空洞。
- ``inspect_recording()`` 可接收计划录制时长，用 ``shortfall`` /
  ``has_shortfall`` 检出分片过期导致的整体时长短缺（如计划 60 分钟实际
  55 分钟）。
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import Iterable, List, Optional

from .logger import log_error, log_warning
from .media_info import ffprobe_path
from .settings import subprocess_env

# 超过该秒数的时间戳跳跃视为一个空洞（HLS 分片多为 5s，正常帧间隔 <0.1s）。
GAP_THRESHOLD = 1.0
# 判定「部分录制」：累计缺失 >= 10s 且缺失占比 >= 2%，或单个空洞 >= 15s。
MIN_MISSING_SECONDS = 10.0
MIN_MISSING_RATIO = 0.02
SINGLE_GAP_SECONDS = 15.0
# v1.1.8：多轨时长错位判定——最长轨与最短轨相差超过该秒数即视为异常。
# 正常录制各轨长度差在 1~2s（编码延迟），IPTV 双音轨中途掉轨会差十几分钟。
MAX_STREAM_SPREAD_SECONDS = 30.0
# 相对计划时长的短缺判定：同时满足绝对值与占比阈值才算异常，避免几分钟的
# 短录制因起止边界误差被误报。
MIN_SHORTFALL_SECONDS = 20.0
MIN_SHORTFALL_RATIO = 0.02

# ffmpeg stderr 中需要写进录制日志的关键错误（源流故障线索）。
_ERROR_PATTERNS = (
    "expired from playlists",
    "skipping",
    "packet corrupt",
    "corrupt input packet",
    "pes packet size mismatch",
    "non-existing pps",
    "non monotonically",
    "invalid data found",
    "error while decoding",
    "no frame",
    "failed to open segment",
    "connection reset",
    "input/output error",
)
_MAX_LOG_LINES = 20


@dataclass
class GapInfo:
    """单个时间戳空洞。"""

    start: float
    end: float

    @property
    def length(self) -> float:
        return self.end - self.start


@dataclass
class QualityReport:
    """录制质量报告。"""

    path: str = ""
    duration: float = 0.0        # 文件实际时间跨度（秒）
    packet_count: int = 0
    gaps: List[GapInfo] = field(default_factory=list)
    # v1.1.8：逐流时长（键为 "v:0" / "a:0" / "a:1" ...）。
    stream_durations: dict[str, float] = field(default_factory=dict)
    planned_duration: float = 0.0  # 计划录制时长（秒），0 表示未知

    @property
    def missing_seconds(self) -> float:
        return round(sum(gap.length for gap in self.gaps), 3)

    @property
    def max_gap(self) -> float:
        return round(max((gap.length for gap in self.gaps), default=0.0), 3)

    @property
    def missing_ratio(self) -> float:
        if self.duration <= 0:
            return 0.0
        return self.missing_seconds / self.duration

    @property
    def stream_spread(self) -> float:
        """最长轨与最短轨的时长差（秒）；不足两条流时为 0。"""
        values = list(self.stream_durations.values())
        if len(values) < 2:
            return 0.0
        return round(max(values) - min(values), 3)

    @property
    def shortfall(self) -> float:
        """实际时长相对计划的短缺（秒）；计划未知或为负返回 0。"""
        if self.planned_duration <= 0:
            return 0.0
        return round(max(0.0, self.planned_duration - self.duration), 3)

    @property
    def has_stream_mismatch(self) -> bool:
        return self.stream_spread >= MAX_STREAM_SPREAD_SECONDS

    @property
    def has_shortfall(self) -> bool:
        return (
            self.shortfall >= MIN_SHORTFALL_SECONDS
            and self.shortfall / max(self.planned_duration, 1.0) >= MIN_SHORTFALL_RATIO
        )

    @property
    def is_partial(self) -> bool:
        if self.gaps:
            if self.max_gap >= SINGLE_GAP_SECONDS:
                return True
            if (
                self.missing_seconds >= MIN_MISSING_SECONDS
                and self.missing_ratio >= MIN_MISSING_RATIO
            ):
                return True
        # v1.1.8：音轨错位 / 整体短缺独立触发「部分录制」。
        if self.has_stream_mismatch or self.has_shortfall:
            return True
        return False

    def summary(self) -> str:
        """简短中文描述，用于任务 error 字段与日志。"""
        parts: list[str] = []
        if self.gaps:
            parts.append(
                f"时间戳空洞 {len(self.gaps)} 处，最大 {self.max_gap:.1f}s，"
                f"累计缺失 {self.missing_seconds:.1f}s（占 {self.missing_ratio * 100:.1f}%）"
            )
        if self.has_stream_mismatch:
            detail = "，".join(
                f"{key}={value:.0f}s" for key, value in self.stream_durations.items()
            )
            parts.append(
                f"音轨时长错位 {self.stream_spread:.0f}s（{detail}）"
            )
        if self.has_shortfall:
            parts.append(
                f"录制时长不足 {self.shortfall:.0f}s"
                f"（计划 {self.planned_duration:.0f}s 实际 {self.duration:.0f}s）"
            )
        return "；".join(parts)


def timestamp_gaps(timestamps: Iterable[float], threshold: float = GAP_THRESHOLD) -> List[GapInfo]:
    """从 packet 时间戳中找出正向空洞。

    ``timestamps`` 允许未排序（ffprobe 输出按流交织），函数内部先按数值升序
    排序再比较相邻间隔，因此只统计正向间隔超过阈值的空洞，不检测时间戳回退。
    无效值（None / 非数字）会被忽略。
    """
    values: List[float] = []
    for raw in timestamps:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        values.append(value)
    values.sort()
    gaps: List[GapInfo] = []
    for previous, current in zip(values, values[1:]):
        if current - previous > threshold:
            gaps.append(GapInfo(start=round(previous, 6), end=round(current, 6)))
    return gaps


def _stream_durations(path: str, binary: str, timeout: int) -> dict[str, float]:
    """用 ffprobe -show_format 的 stream 段读取每条流的 duration。

    比逐包扫描便宜得多；返回形如 {"v:0": 3324.6, "a:0": 3164.7, "a:1": 2232.5}。
    duration 缺失（N/A）的流跳过，避免误判。
    """
    command = [
        binary, "-v", "error",
        "-show_entries", "stream=index,codec_type,duration:stream_tags",
        "-of", "json", path,
    ]
    durations: dict[str, float] = {}
    try:
        result = subprocess.run(
            command,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=subprocess_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return durations
    if result.returncode != 0:
        return durations
    try:
        import json
        payload = json.loads(result.stdout or "{}")
    except (ValueError, TypeError):
        return durations
    video_index = audio_index = 0
    for stream in payload.get("streams", []):
        codec_type = stream.get("codec_type", "")
        if codec_type == "video":
            key = f"v:{video_index}"; video_index += 1
        elif codec_type == "audio":
            key = f"a:{audio_index}"; audio_index += 1
        else:
            continue
        try:
            value = float(stream.get("duration"))
        except (TypeError, ValueError):
            continue
        if value > 0:
            durations[key] = round(value, 3)
    return durations


def inspect_recording(
    path: str, timeout: int = 300, planned_duration: float = 0.0
) -> QualityReport:
    """用 ffprobe 扫描视频流 v:0 的时间戳空洞与全部流时长，检测空洞/错位/短缺。

    扫描在录制线程或独立 QThread 中调用，文件通常在数十 MB 到数 GB；
    ``-show_packets`` 只解复用不解码，成本远低于全量解码。空洞只来自视频流
    v:0 的正向 packet 间隔；其余流仅读取容器时长用于多轨错位检测。

    ``planned_duration`` 为计划录制秒数（任务 start_time~end_time），传入后
    可检出分片过期导致的整体时长短缺；0 表示未知（旧调用者行为不变）。

    失败（找不到 ffprobe / 文件不存在 / 命令超时）时返回空报告且不标记异常，
    避免因为探测工具缺失把正常录制误判为部分录制。
    """
    report = QualityReport(path=path, planned_duration=float(planned_duration or 0))
    if not path or not os.path.isfile(path):
        return report
    binary = ffprobe_path()
    if not binary:
        log_warning("录制质量检查跳过：未找到 ffprobe", record=True)
        return report

    # v1.1.8：逐流 duration（检测音轨错位）。这一步失败不影响后续空洞扫描。
    report.stream_durations = _stream_durations(path, binary, timeout)

    command = [
        binary, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "packet=pts_time,dts_time",
        "-of", "csv=p=0", path,
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=subprocess_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log_error(f"录制质量检查失败 {path}: {exc}", record=True)
        return report
    if result.returncode != 0:
        log_error(
            f"录制质量检查失败 {path}: {(result.stderr or '').strip()[:200]}",
            record=True,
        )
        return report

    timestamps: List[float] = []
    for line in (result.stdout or "").splitlines():
        # 每行形如 "2.234378,2.154378" 或单个 "2.234378,"；取第一个非空字段。
        for token in line.split(","):
            token = token.strip()
            if not token:
                continue
            try:
                timestamps.append(float(token))
            except ValueError:
                continue
            break
    report.packet_count = len(timestamps)
    if len(timestamps) >= 2:
        report.duration = round(max(timestamps) - min(timestamps), 3)
    report.gaps = timestamp_gaps(timestamps)
    return report


def summarize_ffmpeg_log(log_path: str, max_lines: int = _MAX_LOG_LINES) -> str:
    """读取 ffmpeg stderr 日志，返回关键错误摘要（去重、计数）。"""
    if not log_path or not os.path.isfile(log_path):
        return ""
    counts: dict[str, int] = {}
    samples: List[str] = []
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                lowered = text.lower()
                matched = None
                for pattern in _ERROR_PATTERNS:
                    if pattern in lowered:
                        matched = pattern
                        break
                if matched is None:
                    continue
                counts[matched] = counts.get(matched, 0) + 1
                if len(samples) < max_lines:
                    samples.append(text[:240])
    except OSError as exc:
        log_error(f"读取 ffmpeg 录制日志失败 {log_path}: {exc}", record=True)
        return ""
    if not counts:
        return ""
    parts = [f"{key}×{count}" for key, count in counts.items()]
    return "；".join(parts) + " | 示例：" + " / ".join(samples[:3])
