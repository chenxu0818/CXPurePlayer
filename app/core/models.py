"""数据模型：轨道、播放列表、媒体信息、IPTV 频道与录制任务。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


@dataclass
class TrackInfo:
    index: int
    track_type: str = "audio"  # audio / sub / video
    codec: str = ""
    language: str = ""
    title: str = ""
    external: bool = False
    path: str = ""

    def label(self) -> str:
        parts = [f"{self.index}"]
        if self.language:
            parts.append(self.language)
        if self.codec:
            parts.append(self.codec.upper())
        if self.title:
            parts.append(self.title)
        if self.external:
            parts.append("外部")
        return " - ".join(parts)


@dataclass
class PlaylistItem:
    path: str
    name: str = ""
    duration: float = 0.0
    missing: bool = False
    live: bool = False
    channel: Optional["Channel"] = None


@dataclass
class StreamInfo:
    index: int = 0
    codec_type: str = ""
    codec_name: str = ""
    codec_long_name: str = ""
    width: int = 0
    height: int = 0
    r_frame_rate: str = ""
    sample_rate: str = ""
    channels: int = 0
    bit_rate: str = ""
    pix_fmt: str = ""
    language: str = ""
    title: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StreamInfo":
        tags = data.get("tags") or {}
        return cls(
            index=int(data.get("index", 0)),
            codec_type=str(data.get("codec_type", "")),
            codec_name=str(data.get("codec_name", "")),
            codec_long_name=str(data.get("codec_long_name", "")),
            width=int(data.get("width", 0) or 0),
            height=int(data.get("height", 0) or 0),
            r_frame_rate=str(data.get("r_frame_rate", "")),
            sample_rate=str(data.get("sample_rate", "")),
            channels=int(data.get("channels", 0) or 0),
            bit_rate=str(data.get("bit_rate", "")),
            pix_fmt=str(data.get("pix_fmt", "")),
            language=str(tags.get("language", "")),
            title=str(tags.get("title", "")),
        )


@dataclass
class MediaInfo:
    path: str = ""
    name: str = ""
    size: int = 0
    format_name: str = ""
    duration: float = 0.0
    bit_rate: str = ""
    created: str = ""
    modified: str = ""
    streams: List[StreamInfo] = field(default_factory=list)
    chapters: List[Dict[str, Any]] = field(default_factory=list)
    live: bool = False
    limited: bool = False
    overall_bitrate: str = ""
    bitrate_mode: str = ""
    video_bitrate: str = ""
    frame_rate: str = ""
    # 视频扫描方式：逐行 / 隔行（上场优先 / 下场优先）
    scan_type: str = ""
    # libmpv 额外属性：容器元数据、解码视频参数与内嵌附件（封面图等）
    metadata: Dict[str, Any] = field(default_factory=dict)
    video_params: Dict[str, Any] = field(default_factory=dict)
    attachments: List[Dict[str, Any]] = field(default_factory=list)
    raw_format: Dict[str, Any] = field(default_factory=dict)
    # MediaInfo 原生完整文本报告（属性窗口直接展示，避免字段缺漏）
    text_report: str = ""


class TaskStatus(str, Enum):
    WAITING = "等待中"
    RECORDING = "录制中"
    COMPLETED = "已完成"
    PARTIAL = "部分录制"
    CANCELLED = "已取消"
    FAILED = "失败"


# 录制频率取值（英文源文案，界面显示经 i18n 翻译）
FREQ_ONCE = "once"
FREQ_DAILY = "daily"
FREQ_WEEKLY = "weekly"
FREQ_CUSTOM = "custom"
FREQUENCIES = (FREQ_ONCE, FREQ_DAILY, FREQ_WEEKLY, FREQ_CUSTOM)


def frequency_label(freq: str) -> str:
    """频率英文 key -> 中文源文案（供记录与日志，界面用 tr 再翻译）。"""
    return {
        FREQ_ONCE: "单次",
        FREQ_DAILY: "每日",
        FREQ_WEEKLY: "每周",
        FREQ_CUSTOM: "自定义",
    }.get(freq, "单次")


_ALLOWED_STREAM_SCHEMES = frozenset({
    "http", "https", "rtmp", "rtmps", "rtsp", "rtsps", "rtp", "udp",
    "igmp", "mms", "mmsh", "mmst", "srt", "file",
})


def valid_stream_url(url: str) -> bool:
    """校验 IPTV 频道地址：协议在支持列表内，且有主机名（或 file 路径）。"""
    from urllib.parse import urlparse

    text = str(url or "").strip()
    if not text:
        return False
    try:
        parsed = urlparse(text)
    except ValueError:
        return False
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_STREAM_SCHEMES:
        return False
    if scheme == "file":
        return bool(parsed.path)
    return bool(parsed.netloc)


@dataclass
class Channel:
    name: str
    url: str
    group: str = "默认分组"
    logo: str = ""
    note: str = ""
    enabled: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Channel":
        name = str(data.get("name", "") or "")
        url = str(data.get("url", "") or "")
        if not name.strip() and not url.strip():
            raise ValueError("频道缺少名称与地址")
        enabled_raw = data.get("enabled", True)
        if isinstance(enabled_raw, str):
            enabled = enabled_raw.strip().lower() in ("1", "true", "yes", "on")
        else:
            enabled = bool(enabled_raw)
        return cls(
            name=name,
            url=url,
            group=str(data.get("group", "默认分组") or "默认分组"),
            logo=str(data.get("logo", "") or ""),
            note=str(data.get("note", "") or ""),
            enabled=enabled,
        )


@dataclass
class RecordTask:
    id: str
    channel: str
    url: str = ""
    content: str = ""
    start_time: str = ""  # yyyy-MM-dd HH:mm（单次=计划时刻；循环=下次具体发生时点）
    end_time: str = ""
    created_at: str = ""  # yyyy-MM-dd HH:mm:ss 任务创建时刻
    record_dir: str = ""
    record_format: str = "source"
    status: str = TaskStatus.WAITING.value
    output: str = ""
    error: str = ""
    started_ts: int = 0
    stopped_ts: int = 0
    size: int = 0
    actual_start: str = ""
    # 录制频率：once=单次 / daily=每日 / weekly=每周 / custom=自定义日期
    frequency: str = "once"
    # 每周重复的星期，逗号分隔 0-6（0=周一 … 6=周日），如 "0,2,4"
    weekdays: str = ""
    # 自定义日期，逗号分隔 yyyy-MM-dd，最多 5 个
    custom_dates: str = ""
    # 循环任务的每日开始/结束时刻 HH:mm（start_time/end_time 保存下次具体日期时间）
    time_start: str = ""
    time_end: str = ""
    # 循环任务已执行的次数（用于生成不重复的输出文件名与进度展示）
    run_index: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @staticmethod
    def _valid_hhmm(value: Any) -> bool:
        if not isinstance(value, str):
            return False
        parts = value.split(":")
        if len(parts) != 2:
            return False
        try:
            hour, minute = int(parts[0]), int(parts[1])
        except ValueError:
            return False
        return 0 <= hour <= 23 and 0 <= minute <= 59

    def restore_cycle_frequency(self) -> str:
        """修正被误记为 once 的循环任务频率，返回修正后的频率。

        循环任务的频率可能在异常写入中被记成 ``once``，表现为界面显示“单次”
        且 ``_reschedule`` 放弃重排（录制完一次就不再录）。这里依据仍在的循环
        规则还原真实频率。为避免误伤合法单次任务，仅采用强信号：

        - ``frequency`` 值本身损坏（缺失/空/未知）→ 一律按规则还原；
        - ``frequency == once`` 且 ``time_start``/``time_end`` **成对**有效
          （循环任务的硬特征，单次任务经对话框创建/编辑时二者一律清空），
          或 ``run_index > 0``（已执行过重排的强证据）→ 还原为循环频率；
        - 只有单个残留字段（如仅 ``time_start``）且 ``run_index == 0`` →
          视为合法单次任务，保持 ``once``。
        """
        if self.frequency not in FREQUENCIES:
            if self.custom_dates:
                self.frequency = FREQ_CUSTOM
            elif self.weekdays:
                self.frequency = FREQ_WEEKLY
            elif self._valid_hhmm(self.time_start):
                self.frequency = FREQ_DAILY
            else:
                self.frequency = FREQ_ONCE
        elif self.frequency == FREQ_ONCE:
            paired_hhmm = (self._valid_hhmm(self.time_start)
                           and self._valid_hhmm(self.time_end))
            looped = int(self.run_index or 0) > 0
            if self.custom_dates:
                self.frequency = FREQ_CUSTOM
            elif self.weekdays and (paired_hhmm or looped):
                self.frequency = FREQ_WEEKLY
            elif paired_hhmm:
                self.frequency = FREQ_DAILY
        return self.frequency

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RecordTask":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        task = cls(**{k: v for k, v in data.items() if k in known})
        task.restore_cycle_frequency()
        return task


@dataclass
class MediaState:
    path: str = ""
    title: str = ""
    time_pos: float = 0.0
    duration: float = 0.0
    speed: float = 1.0
    volume: int = 100
    muted: bool = False
    paused: bool = True
    live: bool = False
    video_codec: str = ""
    audio_codec: str = ""
    vo: str = ""
    ao: str = ""
    hwdec: str = ""
    drop_frames: int = 0
    cache: str = ""


def format_speed(value: float) -> str:
    """按实际选择值显示播放速度，避免 0.75 被四舍五入成 0.8。

    规则：整数值保留一位小数（1.0x / 2.0x），其余按有效数字原样输出
    （0.5x / 0.75x / 0.9x / 1.1x / 1.25x / 1.5x），与速度菜单文本一致。
    对 mpv 回调带来的微小浮点误差做吸附，保证显示稳定。
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = 1.0
    rounded = round(number)
    if abs(number - rounded) < 1e-6:
        return f"{rounded:.1f}x"
    return f"{number:g}x"
