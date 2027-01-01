"""截图执行器：单张、源图 NxM 缩略图、连续截图。不记忆保存目录。

全部截图均使用 mpv 输出的**源分辨率**画面，不做缩放；
输出格式遵循设置（png / jpg / webp / bmp），PNG 仍为无损直出，
其余格式由 Qt 对源分辨率 PNG 转码（JPG 质量 95），像素尺寸不变。
"""

from __future__ import annotations

import os
import re
import shutil
import time
from datetime import datetime
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication

from .cache_dir import cache_tempdir
from .logger import log_error, log_info, log_warning
from .ui_scale import ui_font_family

ProgressFn = Callable[[int, int, str], None]
CancelFn = Callable[[], bool]


def _video_stem(player) -> str:
    """当前媒体的文件名（不含扩展名），用于截图命名前缀。"""
    path = str(player.property("path", "") or "")
    stem = os.path.splitext(os.path.basename(path))[0]
    return "".join(c for c in stem if c not in '\\/:*?"<>|').strip() or "video"


def _with_video_prefix(output: str, player) -> str:
    """确保输出文件名以视频名为前缀。"""
    directory, base = os.path.split(output)
    stem = _video_stem(player)
    if not base.startswith(stem + "_"):
        base = f"{stem}_{base}"
    return os.path.join(directory, base) if directory else base


_TIMESTAMP_RE = re.compile(r"^\d{8}-\d{6}$")
_STAMP_FMT = "%Y%m%d-%H%M%S"


def _stamp() -> str:
    """截图时间戳（截图执行时刻），统一格式 YYYYMMDD-HHMMSS。"""
    return datetime.now().strftime(_STAMP_FMT)


def _with_timestamp(prefix: str) -> str:
    """在文件名前缀末尾加入时间戳；若已含时间戳则不重复添加。"""
    tail = prefix.rsplit("_", 1)[-1]
    if _TIMESTAMP_RE.match(tail):
        return prefix
    return f"{prefix}_{_stamp()}"


SUPPORTED_IMAGE_FORMATS = ("png", "jpg", "webp", "bmp")
_FORMAT_ALIASES = {"jpeg": "jpg"}
_QT_SAVE_FORMAT = {"png": "PNG", "jpg": "JPG", "webp": "WEBP", "bmp": "BMP"}


def normalize_format(fmt: str, default: str = "png") -> str:
    """截图输出格式归一化：jpeg -> jpg，未知格式回退 default。"""
    value = str(fmt or "").strip().lower().lstrip(".")
    value = _FORMAT_ALIASES.get(value, value)
    return value if value in SUPPORTED_IMAGE_FORMATS else default


def format_from_path(path: str) -> str:
    """从路径扩展名解析截图格式；无法识别返回空串。"""
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    ext = _FORMAT_ALIASES.get(ext, ext)
    return ext if ext in SUPPORTED_IMAGE_FORMATS else ""


def _save_image(image: QImage, path: str, fmt: str) -> bool:
    """按指定格式保存 QImage；JPG 使用 95 质量。"""
    fmt = normalize_format(fmt)
    if fmt == "jpg":
        return bool(image.save(path, _QT_SAVE_FORMAT[fmt], 95))
    return bool(image.save(path, _QT_SAVE_FORMAT[fmt]))


def _convert_png(png_path: str, target: str, fmt: str) -> bool:
    """把 mpv 输出的 PNG 源图转码为目标格式（保持源分辨率）。"""
    fmt = normalize_format(fmt)
    if fmt == "png":
        try:
            shutil.copyfile(png_path, target)
            return True
        except OSError:
            return False
    image = QImage(png_path)
    if image.isNull():
        return False
    return _save_image(image, target, fmt)


def _fmt_path(directory: str, prefix: str, index: int, fmt: str) -> str:
    ext = fmt.lower()
    stem = f"{prefix}_{index:04d}"
    base = os.path.join(directory, f"{stem}.{ext}")
    if not os.path.exists(base):
        return base
    n = 1
    while True:
        candidate = os.path.join(directory, f"{stem}_{n}.{ext}")
        if not os.path.exists(candidate):
            return candidate
        n += 1


def _pump(ms: int = 10) -> None:
    """让出执行权。后台线程里只 sleep，不触碰 GUI 事件循环。"""
    app = QApplication.instance()
    if app is not None and QThread.currentThread() == app.thread():
        app.processEvents()
    time.sleep(ms / 1000.0)


def _wait_seek(player, target: float, timeout: float = 2.0) -> float:
    """等待 seek 生效，避免截到旧帧。返回稳定后的实际时间位置。"""
    start = time.monotonic()
    actual = 0.0
    while time.monotonic() - start < timeout:
        _pump(10)
        try:
            actual = float(player.property("time-pos", 0) or 0)
        except Exception:
            actual = 0.0
        if abs(actual - target) <= 0.35:
            return actual
    _pump(30)
    log_warning(f"seek 未在 {timeout:.1f}s 内到位：目标 {target:.2f}s，实际 {actual:.2f}s")
    return actual


def _current_frame_interval(duration: float) -> float:
    """“当前时间点前后”取样时，按视频总时长决定相邻帧间隔（秒）。

    长片间隔大、短片间隔小：
      总时长 > 1h        -> 60s
      30min ~ 1h         -> 30s
      10min ~ 30min      -> 10s
      5min  ~ 10min      -> 5s
      < 5min             -> 1s
    """
    if duration > 3600:
        return 60.0
    if duration >= 1800:
        return 30.0
    if duration >= 600:
        return 10.0
    if duration >= 300:
        return 5.0
    return 1.0


def _frame_positions(
    duration: float, current: float, total: int, start_mode: str, window: float = 0.0
) -> List[float]:
    """参考缩略图找图逻辑：在取样范围内均匀取 total 个时间点。"""
    if duration <= 0:
        return [max(0.0, current)] * total
    if start_mode == "current":
        span = window if window > 0 else float(total)
        start = max(0.0, current - span)
        end = min(duration, current + span)
        if end - start < 1e-3:
            start, end = max(0.0, current - total), min(duration, current + total)
    else:  # all / begin：全片均匀
        start, end = 0.0, duration
    if end <= start:
        return [start] * total
    return [start + (end - start) * ((i + 0.5) / total) for i in range(total)]


def _file_hash(path: str) -> str:
    """截图内容哈希，用于识别 mpv 尚未刷新画面导致的重复帧。"""
    import hashlib

    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def _interval_positions(
    duration: float, current: float, count: int, interval: float,
    start_mode: str,
) -> List[float]:
    """按用户填写的间隔生成时间点，而不是把区间均分成 count 份。

    「当前时间」从当前位置向后取样；「从头开始」从 0 秒向后取样。
    相邻点过近时直接跳过，避免同一画面被反复截取。
    """
    start = max(0.0, current) if start_mode == "current" else 0.0
    if duration > 0:
        start = min(start, duration)
    positions: List[float] = []
    for index in range(max(1, count)):
        target = start + index * max(0.0, interval)
        if duration > 0 and target > duration:
            break
        if positions and target - positions[-1] < 0.5:
            continue
        positions.append(target)
    return positions or [start]


def _capture_source_frame(player, path: str, include_subtitles: bool) -> bool:
    """以源分辨率、PNG 无损截取一帧。

    mpv 的 screenshot-to-file 是异步落盘的：命令返回时文件可能尚未出现，
    因此这里轮询等待文件生成并写入完成，避免连续截图误判为失败。
    """
    # 先清理可能存在的旧/残留文件，避免误判上一次的落盘结果
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
    mode = "subtitles" if include_subtitles else "video"
    accepted = player.screenshot(path, include_subtitles)
    if not accepted:
        log_error(f"截图命令被拒绝：mode={mode} path={path}")
        return False
    deadline = time.monotonic() + 5.0
    last_size = -1
    stable = 0
    while time.monotonic() < deadline:
        _pump(20)
        try:
            if os.path.isfile(path):
                size = os.path.getsize(path)
                if size > 0 and size == last_size:
                    stable += 1
                    if stable >= 2:
                        return True
                else:
                    stable = 0
                last_size = size
        except OSError:
            pass
    return False


def _insert_timestamp(path: str, default_ext: str = "png") -> str:
    """在文件名（扩展名前）加入截图时间戳，已含则不重复；缺扩展名时补 default_ext。"""
    directory, base = os.path.split(path)
    stem, ext = os.path.splitext(base)
    if not _TIMESTAMP_RE.match(stem.rsplit("_", 1)[-1]):
        stem = f"{stem}_{_stamp()}"
    ext = ext or f".{default_ext}"
    candidate = os.path.join(directory, stem + ext)
    # 避免覆盖同名文件
    if not os.path.exists(candidate):
        return candidate
    n = 1
    while True:
        alt = os.path.join(directory, f"{stem}_{n}{ext}")
        if not os.path.exists(alt):
            return alt
        n += 1


def single_snapshot(player, path: str, include_subtitles: bool = True,
                    fmt: str = "") -> str:
    """单张源图截图，成功时返回实际保存路径（含时间戳），失败返回空串。

    输出格式优先取保存路径的扩展名（用户在保存对话框改了后缀就按后缀），
    路径没有可识别扩展名时使用 fmt（来自设置 screenshot_format）。
    """
    if not path:
        return ""
    path_fmt = format_from_path(path)
    chosen = path_fmt or normalize_format(fmt or "png")
    if not path_fmt:
        path = f"{path}.{chosen}"
    path = _insert_timestamp(path, chosen)
    if chosen == "png":
        ok = player.screenshot(path, include_subtitles)
    else:
        with cache_tempdir("cxp_shot_") as tmp:
            tmp_png = os.path.join(tmp, "frame.png")
            if _capture_source_frame(player, tmp_png, include_subtitles):
                ok = _convert_png(tmp_png, path, chosen)
            else:
                ok = False
    if ok:
        log_info(f"单张截图（源图）：{path}")
        return path
    log_error(f"单张截图失败：{path}")
    return ""


def build_thumbnail(
    player,
    output: str,
    columns: int,
    rows: int,
    frame_width: int,
    sample_range: str,
    fmt: str,
    progress: ProgressFn,
    cancelled: CancelFn,
    include_subtitles: bool = True,
) -> Tuple[bool, str]:
    """用源分辨率画面拼成 NxM 缩略图；输出文件名自动加视频名前缀。"""
    total = max(1, columns) * max(1, rows)
    duration = float(player.property("duration", 0) or 0)
    current = float(player.property("time-pos", 0) or 0)
    if duration <= 0:
        return False, "媒体时长未知，无法生成缩略图"

    output = _with_video_prefix(output, player)
    # 文件名统一加截图时间戳（若用户已填则保持）；格式优先取输出扩展名，其次取设置格式。
    fmt = normalize_format(fmt)
    out_dir, out_base = os.path.split(output)
    out_stem, out_ext = os.path.splitext(out_base)
    out_fmt = format_from_path(out_ext) or fmt
    if not format_from_path(out_ext):
        out_ext = f".{out_fmt}"
    output = os.path.join(out_dir, _with_timestamp(out_stem) + out_ext)
    # “当前时间点前后”：相邻帧间隔按视频总时长分档，长片间隔大、短片间隔小，
    # 既避免取样点挤在一起，也保证短视频仍有足够取样范围。
    window = 0.0
    if sample_range == "current":
        interval = _current_frame_interval(duration)
        window = min(float(total) * interval / 2.0, duration)
    positions = _frame_positions(duration, current, total, sample_range, window)

    # v1.2.2：默认 False（播放中）——后台线程读 pause 失败时若默认 True，
    # finally 会跳过恢复播放，造成「连续截图后播放时间不再变化」。
    was_paused = bool(player.property("pause", False))
    player.pause(True)
    frames: List[Tuple[str, float]] = []
    try:
        with cache_tempdir("cxp_thumb_") as tmp:
            for i, target in enumerate(positions):
                if cancelled():
                    return False, "已取消"
                player.seek(target, absolute=True)
                _wait_seek(player, target)
                frame_path = os.path.join(tmp, f"f{i:04d}.png")
                if _capture_source_frame(player, frame_path, include_subtitles):
                    frames.append((frame_path, target))
                progress(i + 1, total, "正在截取源图")
            if not frames:
                return False, "没有成功截取任何帧"

            sample = QImage(frames[0][0])
            if sample.isNull():
                return False, "读取源图失败"
            # 使用源图原始分辨率作为单元格，不做任何缩放
            fw, fh = sample.width(), sample.height()
            sheet = QImage(fw * columns, fh * rows, QImage.Format.Format_RGB32)
            sheet.fill(QColor("#000000"))
            painter = QPainter(sheet)
            font = QFont(ui_font_family(), max(12, int(fh * 0.05)))
            painter.setFont(font)
            label_h = max(26, int(fh * 0.09))
            for index, (frame_path, stamp) in enumerate(frames):
                col, row = index % columns, index // columns
                x, y = col * fw, row * fh
                frame = QImage(frame_path)
                if not frame.isNull():
                    if frame.width() == fw and frame.height() == fh:
                        painter.drawImage(x, y, frame)
                    else:
                        scaled = frame.scaled(fw, fh, Qt.AspectRatioMode.IgnoreAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation)
                        painter.drawImage(x, y, scaled)
                # 时间标签叠加在单元底部，不缩放源图
                stamp_i = int(stamp)
                text = f"{stamp_i // 3600:02d}:{(stamp_i % 3600) // 60:02d}:{stamp_i % 60:02d}"
                painter.fillRect(x, y + fh - label_h, fw, label_h, QColor(0, 0, 0, 150))
                painter.setPen(QColor("#dbeafe"))
                painter.drawText(x, y + fh - label_h, fw, label_h,
                                 Qt.AlignmentFlag.AlignCenter, text)
            painter.end()
            parent = os.path.dirname(output)
            if parent:
                os.makedirs(parent, exist_ok=True)
            # 按选定格式输出（png 无损 / jpg 质量 95 / webp / bmp）
            if not _save_image(sheet, output, out_fmt):
                return False, "保存缩略图失败"
            log_info(f"源图缩略图：{output}（{columns}x{rows}，{fw}x{fh}/格）")
            return True, output
    except Exception as exc:
        log_error(f"thumbnail failed: {exc}")
        return False, str(exc)
    finally:
        if not was_paused:
            player.pause(False)


def continuous_snapshots(
    player,
    directory: str,
    prefix: str,
    start_mode: str,
    interval_mode: str,
    interval: float,
    limit_count: int,
    fmt: str,
    progress: ProgressFn,
    cancelled: CancelFn,
    include_subtitles: bool = True,
) -> Tuple[int, int]:
    """连续源图截图：找图逻辑与缩略图一致（均匀取样 + 等待 seek）。

    返回 (成功数, 失败数)。每次操作只选择一次目录；文件名以视频名开头。
    """
    os.makedirs(directory, exist_ok=True)
    fmt = normalize_format(fmt)
    duration = float(player.property("duration", 0) or 0)
    current = float(player.property("time-pos", 0) or 0)
    maximum = max(1, int(limit_count)) if limit_count > 0 else 9999

    # 视频名前缀 + 用户自定义前缀
    video = _video_stem(player)
    prefix = f"{video}_{prefix}" if prefix and not prefix.startswith(video + "_") else (prefix or video)
    # 每批连续截图带同一个截图时间戳，避免与其它批次重名
    prefix = _with_timestamp(prefix)

    # 严格按用户填写的间隔取样；按帧时先换算成秒。
    step = max(0.0, float(interval))
    if interval_mode == "frame":
        try:
            fps = float(player.property("container-fps", 0) or 0)
        except (TypeError, ValueError):
            fps = 0.0
        step = step / fps if fps > 0 else 0.0
    if step <= 0:
        return 0, 1
    positions = _interval_positions(duration, current, maximum, step, start_mode)

    log_info(f"连续截图开始：{len(positions)} 张 -> {directory}")

    # v1.2.2：默认 False（播放中），读属性失败时也要恢复播放，不能永久停在暂停。
    was_paused = bool(player.property("pause", False))
    player.pause(True)
    ok_count, fail_count, taken = 0, 0, 0
    last_hash = ""
    try:
        with cache_tempdir("cxp_cont_") as tmp:
            for target in positions:
                if cancelled() or taken >= maximum:
                    break
                source = os.path.join(tmp, f"f{taken:04d}.png")
                digest = ""
                for attempt in range(2):
                    player.seek(target, absolute=True)
                    _wait_seek(player, target)
                    # time-pos 更新早于视频帧刷新，留一点时间让 mpv 渲染目标帧。
                    _pump(120 if attempt == 0 else 200)
                    if not _capture_source_frame(player, source, include_subtitles):
                        break
                    digest = _file_hash(source)
                    if digest and digest != last_hash:
                        break
                    if attempt == 0:
                        # 疑似截到上一帧：微调位置后重试，避免输出重复图片。
                        nudge = min(duration - target, 0.04) if duration else 0.04
                        target = target + max(0.0, nudge)
                if not digest or digest == last_hash:
                    fail_count += 1
                    taken += 1
                    progress(taken, maximum, "正在截取源图")
                    continue
                last_hash = digest
                final = _fmt_path(directory, prefix, taken + 1, fmt)
                # 临时目录通常在 C: 用户目录，导出目录可能在 D:/U 盘等其它卷，
                # os.replace 跨卷会抛 OSError，必须先复制/转码到目标卷再重命名。
                try:
                    if not _convert_png(source, final + ".part", fmt):
                        raise OSError(f"无法编码为 {fmt}")
                    os.replace(final + ".part", final)
                    ok_count += 1
                except OSError as exc:
                    fail_count += 1
                    log_error(f"连续截图保存失败：{final} 错误={exc}")
                    try:
                        if os.path.exists(final + ".part"):
                            os.remove(final + ".part")
                    except OSError:
                        pass
                taken += 1
                progress(taken, maximum, "正在截取源图")
        log_info(f"连续截图完成：成功 {ok_count} / 失败 {fail_count}")
        return ok_count, fail_count
    except Exception as exc:
        log_error(f"连续截图异常：{exc}")
        return ok_count, fail_count + 1
    finally:
        if not was_paused:
            player.pause(False)


class SnapshotWorker(QThread):
    """把截图任务放到后台线程，UI 只通过信号更新进度，避免拼接时卡顿。

    task 是一个可调用对象，签名为 task(progress_fn, cancelled_fn) -> (ok, message)。
    libmpv 的 command / 属性读取均为线程安全；此线程不触碰任何 QWidget。
    """

    progress = Signal(int, int, str)
    finished = Signal(bool, str)

    def __init__(self, task, parent=None) -> None:
        super().__init__(parent)
        self._task = task
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:  # noqa: N802
        def _progress(current: int, total: int, message: str) -> None:
            self.progress.emit(current, total, message)

        try:
            ok, message = self._task(_progress, lambda: self._cancelled)
        except Exception as exc:  # noqa: BLE001
            log_error(f"snapshot worker failed: {exc}")
            ok, message = False, str(exc)
        self.finished.emit(bool(ok), str(message or ""))
