"""MediaInfo 数据源：用 MediaInfo 库读取完整媒体信息。

属性窗口显示 MediaInfo 原生完整文本报告（不会缺字段）；Tab 播放信息浮层与
控制栏复用同一份结构化数据，避免两处信息不一致。网络直播无法由 MediaInfo
解析，仍走原来的 libmpv / ffprobe 路径。
"""

from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal

from .logger import log_error
from .models import MediaInfo, StreamInfo

try:
    from pymediainfo import MediaInfo as PyMediaInfo
except Exception:  # pragma: no cover - 未安装依赖时保持原有行为
    PyMediaInfo = None  # type: ignore[assignment]


MEDIAINFO_AVAILABLE = PyMediaInfo is not None

# MediaInfo 的 Format / Codec ID -> ffprobe 风格 codec_name，供 codec_label 使用
_CODEC_BY_ID = {
    "2": "mpeg2video", "3": "mp3", "15": "aac", "27": "h264", "32": "mpeg4",
    "129": "ac3", "130": "dvb_subtitle", "132": "dts", "135": "eac3",
    "144": "hdmv_pgs_subtitle", "173": "hevc", "175": "flac", "177": "truehd",
}
_CODEC_BY_FORMAT = {
    "avc": "h264", "h.264": "h264", "mpeg-4 avc": "h264",
    "hevc": "hevc", "h.265": "hevc", "mpeg video": "mpeg2video",
    "mpeg-4 visual": "mpeg4", "av1": "av1", "vp9": "vp9",
    "aac": "aac", "mpeg audio": "mp3", "ac-3": "ac3", "e-ac-3": "eac3",
    "dts": "dts", "truehd": "truehd", "flac": "flac", "opus": "opus",
    "vorbis": "vorbis", "subrip": "subrip", "ass": "ass", "ssa": "ssa",
    "webvtt": "webvtt", "dvb subtitle": "dvb_subtitle",
    "blu-ray presentation graphics": "hdmv_pgs_subtitle",
}


def _number(value, default=0):
    try:
        return float(str(value).replace(" ", "").replace(",", ""))
    except (TypeError, ValueError):
        return default


def _int(value, default=0) -> int:
    return int(_number(value, default))


def _codec_name(data: dict) -> str:
    fmt = str(data.get("format") or "").strip().lower()
    profile = str(data.get("format_profile") or "").lower()
    # MPEG Audio 必须先看 Layer：codec_id=3 与 format="MPEG Audio" 都涵盖
    # Layer 1/2/3，直接套 mp3 映射会把 MPEG2(MP2) 音轨显示成 MP3。
    # 该判断优先于 _CODEC_BY_ID / _CODEC_BY_FORMAT，否则是永不可达的死代码。
    if "mpeg audio" in fmt:
        if "layer 2" in profile or "layer ii" in profile:
            return "mp2"
        if "layer 1" in profile or "layer i" in profile:
            return "mp1"
        return "mp3"
    codec_id = str(data.get("codec_id") or "").strip()
    if codec_id in _CODEC_BY_ID:
        return _CODEC_BY_ID[codec_id]
    if fmt in _CODEC_BY_FORMAT:
        return _CODEC_BY_FORMAT[fmt]
    for key, value in _CODEC_BY_FORMAT.items():
        if key in fmt:
            return value
    return fmt


def _pix_fmt(data: dict) -> str:
    """MediaInfo 没有 FFmpeg 像素格式名，用色彩空间/色度抽样还原常用值。"""
    color = str(data.get("color_space") or "").lower()
    chroma = str(data.get("chroma_subsampling") or "")
    bits = _int(data.get("bit_depth"), 8) or 8
    if "yuv" in color:
        suffix = chroma.replace(":", "") or "420"
        deep = f"{bits}le" if bits > 8 else ""
        return f"yuv{suffix}p{deep}"
    if "rgb" in color:
        return f"rgb{bits * 3}le" if bits > 8 else "rgb24"
    return ""


def _stream(track, kind: str) -> StreamInfo:
    data = track.to_data()
    rate = data.get("frame_rate") or data.get("sampling_rate") or ""
    return StreamInfo(
        index=_int(data.get("track_id"), 0),
        codec_type=kind,
        codec_name=_codec_name(data),
        codec_long_name=str(data.get("format") or ""),
        width=_int(data.get("width")),
        height=_int(data.get("height")),
        r_frame_rate=str(rate or ""),
        sample_rate=str(data.get("sampling_rate") or ""),
        channels=_int(data.get("channel_s") or data.get("channels")),
        bit_rate=str(data.get("bit_rate") or ""),
        pix_fmt=_pix_fmt(data),
        language=str(data.get("language") or ""),
        title=str(data.get("title") or ""),
        raw=data,
    )


def _ffprobe_chapters(path: str) -> list:
    """libmpv chapter-list 为空时的章节兜底：只读取章节元数据，不解码媒体。"""
    import json
    import subprocess

    try:
        from .media_info import ffprobe_path, subprocess_env
    except Exception:
        return []
    binary = ffprobe_path()
    if not binary or not os.path.isfile(path):
        return []
    try:
        result = subprocess.run(
            [binary, "-v", "quiet", "-print_format", "json", "-show_chapters", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, env=subprocess_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            return []
        data = json.loads(result.stdout or "{}")
        chapters = []
        for index, chapter in enumerate(data.get("chapters") or []):
            tags = chapter.get("tags") or {}
            try:
                start = float(chapter.get("start_time", 0) or 0)
            except (TypeError, ValueError):
                continue
            chapters.append({
                "index": int(chapter.get("id", index) or index),
                "start": start,
                "title": str(tags.get("title", "")),
            })
        return chapters
    except Exception:
        return []


def parse_mediainfo(media, path: str, text_report: str = "", base: MediaInfo | None = None) -> MediaInfo:
    """把 pymediainfo 的解析结果转换成项目内 MediaInfo 数据模型。"""
    general_data = {}
    if media.general_tracks:
        general_data = media.general_tracks[0].to_data()
    video = media.video_tracks or []
    audio = media.audio_tracks or []
    subtitles = media.text_tracks or []
    # MediaInfo 的 General duration 单位是毫秒；项目内 MediaInfo.duration 统一用秒。
    # v1.2.2：此前直接塞毫秒（如 10355680），章节 start（秒，如 562.353）算出的
    # 比例只有 5e-5，进度条章节刻度全部挤在最左端不到 0.1px，肉眼完全不可见。
    duration_ms = _number(general_data.get("duration"))
    info = MediaInfo(
        path=path,
        name=os.path.basename(path),
        size=_int(general_data.get("file_size")),
        format_name=str(general_data.get("format") or ""),
        duration=duration_ms / 1000.0 if duration_ms else 0.0,
        bit_rate=str(general_data.get("bit_rate") or ""),
        created=str(general_data.get("written_date") or ""),
        raw_format=general_data,
    )
    info.text_report = text_report or ""
    info.overall_bitrate = str(general_data.get("overall_bit_rate") or "")
    info.bitrate_mode = str(general_data.get("overall_bit_rate_mode") or "")
    info.metadata = {
        str(k): str(v) for k, v in general_data.items()
        if k in ("encoded_application", "writing_application", "title", "comment")
        and v not in (None, "")
    }
    if general_data.get("frame_rate"):
        info.frame_rate = str(general_data["frame_rate"])
    for track in video:
        info.streams.append(_stream(track, "video"))
    for track in audio:
        info.streams.append(_stream(track, "audio"))
    for track in subtitles:
        info.streams.append(_stream(track, "sub"))
    if video:
        vdata = video[0].to_data()
        info.scan_type = str(vdata.get("scan_type") or "")
        info.video_params = {
            "pixelformat": _pix_fmt(vdata),
            "colormatrix": str(vdata.get("matrix_coefficients") or ""),
            "primaries": str(vdata.get("color_primaries") or ""),
            "gamma": str(vdata.get("transfer_characteristics") or ""),
        }
        info.video_bitrate = str(vdata.get("bit_rate") or "")
    # 章节/附件不是 MediaInfo 的强项，沿用 libmpv 已取到的结果。
    if base is not None:
        info.chapters = list(base.chapters)
        # v1.2.2：mpv 的 chapter-list 在探测瞬间可能尚未就绪；后台补一次
        # ffprobe -show_chapters 兜底，让进度条章节标记不会漏画。
        if not info.chapters:
            info.chapters = _ffprobe_chapters(path)
        info.attachments = list(base.attachments)
        if not info.duration:
            info.duration = base.duration
        if not info.size:
            info.size = base.size
        if not info.modified:
            info.modified = base.modified
    return info


def probe_mediainfo(path: str, base: MediaInfo | None = None) -> MediaInfo:
    """同步读取；只用于测试与无 Qt 事件循环的场景，UI 请用 MediaInfoWorker。"""
    if PyMediaInfo is None:
        raise RuntimeError("未安装 pymediainfo")
    text = str(PyMediaInfo.parse(path, output="Text") or "")
    parsed = PyMediaInfo.parse(path)
    return parse_mediainfo(parsed, path, text, base)


class MediaInfoWorker(QThread):
    """后台解析，避免大型文件卡住界面。"""

    finishedInfo = Signal(object)
    failed = Signal(str)

    def __init__(self, path: str, base: MediaInfo | None = None, parent=None) -> None:
        super().__init__(parent)
        self.path = path
        self.base = base
        self._stop = False

    def run(self) -> None:  # noqa: N802
        try:
            if PyMediaInfo is None:
                raise RuntimeError("未安装 pymediainfo")
            text = str(PyMediaInfo.parse(self.path, output="Text") or "")
            if self._stop:
                return
            parsed = PyMediaInfo.parse(self.path)
            if self._stop:
                return
            info = parse_mediainfo(parsed, self.path, text, self.base)
            self.finishedInfo.emit(info)
        except Exception as exc:
            log_error(f"MediaInfo failed for {self.path}: {exc}")
            self.failed.emit(str(exc))

    def cancel(self) -> None:
        self._stop = True


class MediaInfoBridge(QObject):
    """把 MediaInfo 解析接入现有 MediaInfoCache 的信号链。"""

    infoReady = Signal(object)
    failed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._worker: Optional[MediaInfoWorker] = None
        self._token = 0

    def start(self, path: str, base: MediaInfo | None = None) -> None:
        self.stop()
        self._token += 1
        token = self._token
        worker = MediaInfoWorker(path, base, self)
        # 用 token 拦截被 cancel 后仍可能补发的旧线程结果。
        worker.finishedInfo.connect(lambda info, tok=token: self._on_finished(info, tok))
        worker.failed.connect(self.failed.emit)
        self._worker = worker
        worker.start()

    def _on_finished(self, info: MediaInfo, token: Optional[int] = None) -> None:
        if token is not None and token != self._token:
            return
        self.infoReady.emit(info)

    def stop(self) -> None:
        self._token += 1
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            worker.wait(500)
        self._worker = None
