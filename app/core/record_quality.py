"""录制质量检查：分析时间戳空洞、汇总 ffmpeg 错误，判定「部分录制」。

ffmpeg 整流录制（``-c copy``）不解码、不纠错，源 HLS 的坏片/过期分片会被
直接跳过，在输出文件里留下 5s/10s 的时间戳空洞。播放器（libmpv）会自动
重置时间轴跳过这些空洞，所以看起来流畅，但文件数据确实缺失。

本模块提供：
- ``GAP_THRESHOLD`` 等阈值常量；
- ``timestamp_gaps()``：从 ffprobe 的 packet 时间戳里统计空洞；
- ``inspect_recording()``：ffprobe 扫描视频流，返回质量报告；
- ``summarize_ffmpeg_log()``：从 ffmpeg stderr 日志里提取关键错误摘要。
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
    def is_partial(self) -> bool:
        if not self.gaps:
            return False
        if self.max_gap >= SINGLE_GAP_SECONDS:
            return True
        return (
            self.missing_seconds >= MIN_MISSING_SECONDS
            and self.missing_ratio >= MIN_MISSING_RATIO
        )

    def summary(self) -> str:
        """简短中文描述，用于任务 error 字段与日志。"""
        if not self.gaps:
            return ""
        return (
            f"时间戳空洞 {len(self.gaps)} 处，最大 {self.max_gap:.1f}s，"
            f"累计缺失 {self.missing_seconds:.1f}s（占 {self.missing_ratio * 100:.1f}%）"
        )


def timestamp_gaps(timestamps: Iterable[float], threshold: float = GAP_THRESHOLD) -> List[GapInfo]:
    """从已排序的 packet 时间戳中找出空洞。

    ``timestamps`` 允许未排序（ffprobe 输出按流交织），函数内部按数值排序后
    比较相邻间隔。无效值（None / 非数字）会被忽略。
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


def inspect_recording(path: str, timeout: int = 300) -> QualityReport:
    """用 ffprobe 扫描视频流时间戳，检测空洞。

    扫描在录制线程或独立 QThread 中调用，文件通常在数十 MB 到数 GB；
    ``-show_packets`` 只解复用不解码，成本远低于全量解码。

    失败（找不到 ffprobe / 文件不存在 / 命令超时）时返回空报告且不标记异常，
    避免因为探测工具缺失把正常录制误判为部分录制。
    """
    report = QualityReport(path=path)
    if not path or not os.path.isfile(path):
        return report
    binary = ffprobe_path()
    if not binary:
        log_warning("录制质量检查跳过：未找到 ffprobe", record=True)
        return report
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
