"""IPTV 定时录制：多任务并发、无界面 libmpv stream-record、停止/取消/重试。"""

from __future__ import annotations

import os
import re
import shutil
import time
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from PySide6.QtCore import QObject, QThread, Signal, QTimer

from . import ffmpeg_recorder, record_quality
from .i18n import tr
from .iptv_store import RecordStore, new_task_id
from .logger import log_error, log_info, record_logger
from .models import Channel, RecordTask, TaskStatus
from .settings import AppSettings, ensure_bin_path, normalise_path

_ILLEGAL = re.compile(r'[\\/:*?"<>|]')
_MIN_FREE_BYTES = 200 * 1024 * 1024


class _QualityCheckThread(QThread):
    """后台扫描录制文件时间戳空洞/音轨错位/时长短缺，结果通过信号回主线程。"""

    result = Signal(str, object)  # task_id, QualityReport

    def __init__(
        self, path: str, task_id: str, planned_duration: float = 0.0, parent=None
    ) -> None:
        super().__init__(parent)
        self.path = path
        self.task_id = task_id
        self.planned_duration = planned_duration

    def run(self) -> None:
        report = record_quality.inspect_recording(
            self.path, planned_duration=self.planned_duration
        )
        self.result.emit(self.task_id, report)


def sanitize(text: str) -> str:
    return _ILLEGAL.sub("_", (text or "").strip()).replace("\n", " ").replace("\r", " ")


def compact_time(value: str) -> str:
    """yyyy-MM-dd HH:mm -> yyyyMMddHHmm"""
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").strftime("%Y%m%d%H%M")
    except (TypeError, ValueError):
        return re.sub(r"\D", "", value or "")[:12].ljust(12, "0")


def parse_time(value: str) -> Optional[datetime]:
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return None


def parse_hhmm(value: str) -> Optional[Tuple[int, int]]:
    """HH:mm -> (hour, minute)。"""
    try:
        parts = str(value).split(":")
        hour, minute = int(parts[0]), int(parts[1])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
        return None
    except (ValueError, IndexError, TypeError):
        return None


def _at(day: date, hhmm: Tuple[int, int]) -> datetime:
    return datetime(day.year, day.month, day.day, hhmm[0], hhmm[1])


def _window(day: date, hs: Tuple[int, int], he: Tuple[int, int]) -> Tuple[datetime, datetime]:
    """某天的录制窗口；结束 <= 开始时视为跨午夜（次日结束）。"""
    start = _at(day, hs)
    end = _at(day, he)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def _selected_day(
    frequency: str,
    day: date,
    base: date,
    weekdays: str,
    custom_dates: str,
) -> bool:
    """日期 day 是否匹配循环规则。base 是规则生效起始日。"""
    if frequency == "daily":
        # 允许 base 前一天：跨午夜窗口可能从前一天开始、今天结束。
        return day >= base - timedelta(days=1)
    if frequency == "weekly":
        try:
            wanted = {int(x) for x in str(weekdays).split(",") if x.strip() != ""}
        except ValueError:
            return False
        return day.weekday() in wanted
    if frequency == "custom":
        selected = set()
        for token in str(custom_dates).split(","):
            token = token.strip()
            if not token:
                continue
            parsed = parse_time(token + " 00:00")
            if parsed is not None:
                selected.add(parsed.date())
        return day in selected
    return False


def next_occurrence(
    frequency: str,
    day: date,
    hhmm_start: Tuple[int, int],
    hhmm_end: Tuple[int, int],
    weekdays: str = "",
    custom_dates: str = "",
    after: Optional[datetime] = None,
) -> Optional[Tuple[datetime, datetime]]:
    """计算 >= after 的下一次录制窗口（开始、结束 datetime）。

    - once：按 day 的 hhmm 生成一次；若已过 after 则返回 None（单次不重排）。
    - daily：从 day 起逐日尝试，找到开始时刻 >= after 的那天。
    - weekly：在 weekdays（0=周一..6=周日）中找 >= after 的最近一个匹配日。
    - custom：从 custom_dates 中找开始时刻 >= after 的最近一个日期。
    """
    reference = after or datetime.now()
    if frequency == "once":
        start, end = _window(day, hhmm_start, hhmm_end)
        return (start, end) if start >= reference else None

    if frequency in ("daily", "weekly", "custom"):
        # 通常最多向后看 366 天；weekly/custom 用有限集合避免无规则时死循环。
        limit = 366 if frequency == "daily" else (14 if frequency == "weekly" else 0)
        if frequency == "custom":
            candidates: List[date] = []
            for token in str(custom_dates).split(","):
                token = token.strip()
                parsed = parse_time(token + " 00:00") if token else None
                if parsed is not None:
                    candidates.append(parsed.date())
            days = sorted(d for d in set(candidates) if _selected_day(
                frequency, d, day, weekdays, custom_dates
            ))
        else:
            days = [day + timedelta(days=offset) for offset in range(limit)]
        for d in days:
            if not _selected_day(frequency, d, day, weekdays, custom_dates):
                continue
            start, end = _window(d, hhmm_start, hhmm_end)
            if start >= reference:
                return start, end
    return None


def active_occurrence(
    frequency: str,
    day: date,
    hhmm_start: Tuple[int, int],
    hhmm_end: Tuple[int, int],
    weekdays: str = "",
    custom_dates: str = "",
    now: Optional[datetime] = None,
) -> Optional[Tuple[datetime, datetime]]:
    """返回当前时刻正处于其中的录制窗口；用于新建任务立即开录。

    只处理 daily / weekly / custom；匹配规则要求当天（或跨午夜时起始日）
    确实在循环配置里。窗口开始时刻可以早于当前时刻，结束保持计划时刻。
    """
    if frequency not in ("daily", "weekly", "custom"):
        return None
    reference = now or datetime.now()
    candidates = [reference.date(), reference.date() - timedelta(days=1)]
    for d in dict.fromkeys(candidates):
        if not _selected_day(frequency, d, day, weekdays, custom_dates):
            continue
        start, end = _window(d, hhmm_start, hhmm_end)
        if start <= reference < end:
            return start, end
    return None


def format_dt(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M")


def source_extension(url: str) -> str:
    path = urlparse(url or "").path.lower()
    if path.endswith((".m3u8", ".m3u")):
        return "ts"
    for ext in ("mp4", "ts", "mkv", "flv", "avi", "mov", "webm"):
        if path.endswith("." + ext):
            return ext
    return "ts"


def build_output_name(task: RecordTask, ts: int, ext: str) -> str:
    name = (
        f"{sanitize(task.channel)}-{sanitize(task.content)}-"
        f"{compact_time(task.start_time)}-{compact_time(task.end_time)}-{ts}.{ext}"
    )
    return name


class Recorder(QObject):
    taskChanged = Signal(str)
    tasksChanged = Signal()
    message = Signal(str)

    def __init__(self, settings: AppSettings, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._store = RecordStore()
        self._tasks: List[RecordTask] = self._store.load_tasks()
        self._instances: Dict[str, object] = {}
        self._backend: Dict[str, str] = {}
        self._retry_count: Dict[str, int] = {}
        # v1.1.2：ffmpeg stderr 日志路径 + 后台质量检查线程（防 GC）。
        self._ffmpeg_logs: Dict[str, str] = {}
        self._quality_checks: Dict[str, QThread] = {}
        self._quality_workers: List[QThread] = []
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._restore()

    # ---------- 查询 ----------
    @property
    def tasks(self) -> List[RecordTask]:
        return self._tasks

    def find(self, task_id: str) -> Optional[RecordTask]:
        return next((item for item in self._tasks if item.id == task_id), None)

    # ---------- 任务管理 ----------
    def _validate_fields(self, data: dict) -> str:
        """校验即将创建/写入的任务字段；返回错误文案，空串表示通过。"""
        frequency = str(data.get("frequency") or "once")
        if frequency not in ("once", "daily", "weekly", "custom"):
            return "录制频率无效"
        start = parse_time(str(data.get("start_time") or ""))
        end = parse_time(str(data.get("end_time") or ""))
        if start is None or end is None:
            return "时间格式无效"
        if end <= start:
            return "结束时间必须晚于开始时间"
        if frequency != "once":
            # 循环任务：时段与重复规则必须有效，确保持久化后仍可重排下一次。
            hs = parse_hhmm(str(data.get("time_start") or ""))
            he = parse_hhmm(str(data.get("time_end") or ""))
            if hs is None or he is None:
                return "循环任务需要有效的开始/结束时间（时分）"
            if frequency == "weekly" and not any(
                x.strip() for x in str(data.get("weekdays") or "").split(",")
            ):
                return "请至少选择一个星期几"
            if frequency == "custom" and not any(
                x.strip() for x in str(data.get("custom_dates") or "").split(",")
            ):
                return "请至少选择一个日期"
        if not str(data.get("channel") or "").strip():
            return "请先添加 IPTV 频道"
        if not str(data.get("url") or "").strip():
            return "请先添加 IPTV 频道"
        fmt = str(data.get("record_format") or "source").lower()
        if fmt not in ("source", "ts", "mp4", "mkv"):
            return "封装格式无效"
        directory = normalise_path(str(data.get("record_dir") or ""))
        if not directory:
            return "录制目录不可写"
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as exc:
            return f"录制目录不可写：{exc}"
        try:
            free = shutil.disk_usage(directory).free
            if free < _MIN_FREE_BYTES:
                return f"磁盘空间不足（剩余 {free / (1024 ** 3):.1f} GB）"
        except OSError:
            pass
        return ""

    def add_task(
        self,
        channel: Channel,
        content: str,
        start_time: str,
        end_time: str,
        directory: str,
        record_format: str,
        frequency: str = "once",
        weekdays: str = "",
        custom_dates: str = "",
        time_start: str = "",
        time_end: str = "",
    ) -> tuple[Optional[RecordTask], str]:
        frequency = frequency or "once"
        directory = normalise_path(directory or "") or self._settings.record_dir
        record_format = record_format or self._settings.record_format
        error = self._validate_fields({
            "channel": channel.name, "url": channel.url, "content": content,
            "start_time": start_time, "end_time": end_time, "record_dir": directory,
            "record_format": record_format, "frequency": frequency,
            "weekdays": weekdays, "custom_dates": custom_dates,
            "time_start": time_start, "time_end": time_end,
        })
        if error:
            return None, error
        task = RecordTask(
            id=new_task_id(), channel=channel.name, url=channel.url,
            content=sanitize(content) or "录制", start_time=start_time,
            end_time=end_time, created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            record_dir=directory,
            record_format=record_format,
            status=TaskStatus.WAITING.value,
            frequency=frequency, weekdays=weekdays, custom_dates=custom_dates,
            time_start=time_start, time_end=time_end,
        )
        self._tasks.append(task)
        self._save()
        record_logger.info(
            f"创建任务 {task.id} | {task.channel} | 频率={frequency} | "
            f"{task.start_time} ~ {task.end_time} | {task.record_format}"
        )
        self.message.emit(tr("录制任务已创建"))
        return task, ""

    def _reschedule(self, task: RecordTask) -> bool:
        """循环任务在完成一次后计算下一次窗口；返回是否成功重排。

        单次任务返回 False（保持完成态）。周/自定义任务若已无后续日期，返回 False
        表示任务全部完成。重排后写入新的 start_time/end_time 并复位为等待中。
        """
        # 显式保留循环频率：无论后续重排成功与否，循环任务都不能退化成单次。
        # 若运行期 frequency 被异常写成 once，先依据仍在的循环规则还原，
        # 否则会直接放弃重排，表现为循环任务录制一次后不再录下一次。
        task.restore_cycle_frequency()
        frequency = task.frequency
        if frequency == "once":
            return False
        hs = parse_hhmm(task.time_start)
        he = parse_hhmm(task.time_end)
        start = parse_time(task.start_time)
        # 老数据或从编辑路径写回的循环任务可能缺 time_start/time_end；
        # 从本次具体窗口的 start_time/end_time 推断时刻，避免因缺字段直接
        # 放弃重排（表现为循环任务只录一次就不再录）。
        if (hs is None or he is None) and start is not None:
            end_dt = parse_time(task.end_time)
            if hs is None:
                hs = (start.hour, start.minute)
                task.time_start = f"{hs[0]:02d}:{hs[1]:02d}"
            if he is None:
                ref = end_dt or (start + timedelta(hours=1))
                he = (ref.hour, ref.minute)
                task.time_end = f"{he[0]:02d}:{he[1]:02d}"
        if hs is None or he is None or start is None:
            return False
        # 频率不得被重排流程改写（防御：任何下游代码都不应把它改成 once）
        task.frequency = frequency
        # 从当前窗口的下一天开始找，避免重复匹配同一天
        base = start.date() + timedelta(days=1)
        window = next_occurrence(
            task.frequency, base, hs, he, task.weekdays, task.custom_dates,
            after=datetime.now(),
        )
        if window is None:
            return False
        task.start_time = format_dt(window[0])
        task.end_time = format_dt(window[1])
        task.status = TaskStatus.WAITING.value
        task.output = ""
        task.started_ts = 0
        task.stopped_ts = 0
        task.size = 0
        task.error = ""
        task.run_index = int(task.run_index or 0) + 1
        self._retry_count.pop(task.id, None)
        return True

    def _spawn_next_task(self, task: RecordTask, now: datetime) -> Optional[RecordTask]:
        """为错过的循环任务生成下一次等待任务；原任务保留为失败记录。"""
        # 与 _reschedule 同源：先还原可能被误记为 once 的循环频率。
        task.restore_cycle_frequency()
        hs = parse_hhmm(task.time_start)
        he = parse_hhmm(task.time_end)
        start = parse_time(task.start_time)
        if (hs is None or he is None) and start is not None:
            end_dt = parse_time(task.end_time)
            if hs is None:
                hs = (start.hour, start.minute)
            if he is None:
                ref = end_dt or (start + timedelta(hours=1))
                he = (ref.hour, ref.minute)
        if hs is None or he is None or start is None:
            return None
        window = next_occurrence(
            task.frequency, start.date() + timedelta(days=1), hs, he,
            task.weekdays, task.custom_dates, after=now,
        )
        if window is None:
            return None
        follow = RecordTask(
            id=new_task_id(), channel=task.channel, url=task.url,
            content=task.content, start_time=format_dt(window[0]),
            end_time=format_dt(window[1]),
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            record_dir=task.record_dir, record_format=task.record_format,
            status=TaskStatus.WAITING.value, frequency=task.frequency,
            weekdays=task.weekdays, custom_dates=task.custom_dates,
            time_start=task.time_start, time_end=task.time_end,
            run_index=int(task.run_index or 0) + 1,
        )
        self._tasks.append(follow)
        self._retry_count.pop(task.id, None)
        return follow

    def _expire_waiting(self, task: RecordTask, now: datetime, reason: str = "任务已过期") -> None:
        """等待任务已错过整个窗口：本次标记失败，循环任务续接下一次。"""
        task.status = TaskStatus.FAILED.value
        task.error = reason
        task.output = ""
        follow = None
        if task.frequency != "once":
            follow = self._spawn_next_task(task, now)
        if follow is not None:
            task.error = f"{reason}，已顺延至新任务"
            record_logger.info(
                f"任务 {task.id} 已过期，下一次 {follow.start_time} 由新任务 {follow.id} 承接"
            )
        else:
            record_logger.warning(f"任务 {task.id} 已过期：{reason}")
        self._notify(task)

    def update_task(self, task_id: str, **fields) -> str:
        task = self.find(task_id)
        if task is None:
            return "任务不存在"
        if task.status != TaskStatus.WAITING.value:
            return "只有等待中的任务可以编辑"
        allowed = (
            "channel", "url", "content", "start_time", "end_time", "record_dir",
            "record_format", "frequency", "weekdays", "custom_dates", "time_start", "time_end",
        )
        candidate = {key: getattr(task, key) for key in allowed}
        for key in allowed:
            if key in fields:
                candidate[key] = fields[key]
        candidate["frequency"] = str(candidate.get("frequency") or "once")
        candidate["record_dir"] = (
            normalise_path(str(candidate.get("record_dir") or "")) or self._settings.record_dir
        )
        candidate["record_format"] = str(candidate.get("record_format") or "source").lower()
        error = self._validate_fields(candidate)
        if error:
            return error
        for key in allowed:
            value = candidate[key]
            if key == "content":
                value = sanitize(str(value or "")) or "录制"
            elif key in ("weekdays", "custom_dates", "time_start", "time_end", "channel", "url"):
                value = str(value or "")
            elif key == "record_format":
                value = str(value).lower()
            setattr(task, key, value)
        self._save()
        self.taskChanged.emit(task_id)
        return ""

    def remove_task(self, task_id: str) -> str:
        task = self.find(task_id)
        if task is None:
            return "任务不存在"
        if task.status == TaskStatus.RECORDING.value:
            return "录制中的任务请先停止或取消"
        self._tasks.remove(task)
        self._retry_count.pop(task_id, None)
        self._save()
        self.tasksChanged.emit()
        return ""

    def start_timer(self) -> None:
        # 启动时立即检查一次：恢复出来的任务若仍在录制时段内，立刻开录，
        # 不必等第一个 1 秒 tick。
        self._tick()
        self._timer.start()

    def stop_timer(self) -> None:
        self._timer.stop()

    # ---------- 调度 ----------
    def _restore(self) -> None:
        for task in list(self._tasks):
            if task.status == TaskStatus.RECORDING.value:
                task.status = TaskStatus.FAILED.value
                task.error = "程序中断"
                record_logger.warning(f"任务 {task.id} 因程序中断标记为失败")
        now = datetime.now()
        for task in list(self._tasks):
            if task.status != TaskStatus.WAITING.value:
                continue
            start = parse_time(task.start_time)
            end = parse_time(task.end_time)
            if start is None or end is None:
                if start is not None and start <= now:
                    self._expire_waiting(task, now, "任务时间无效")
                continue
            if end <= now:
                # 本次窗口已完整错过：标记失败，循环任务续接新的等待任务。
                self._expire_waiting(task, now)
            # start <= now < end 的任务保持等待，start_timer() 会立即开录。
        self._save()

    def _tick(self) -> None:
        now = datetime.now()
        for task in list(self._tasks):
            start = parse_time(task.start_time)
            end = parse_time(task.end_time)
            if task.status == TaskStatus.WAITING.value and start and now >= start:
                if end is None:
                    self._expire_waiting(task, now, "任务时间无效")
                    continue
                if now >= end:
                    # 本次窗口已完整错过：失败记录 + 循环任务续接新任务。
                    self._expire_waiting(task, now)
                    continue
                self._launch(task)
            elif task.status == TaskStatus.RECORDING.value and end and now >= end:
                self.stop_task(task.id, user=False)

    def _launch(self, task: RecordTask, retry: bool = False) -> None:
        if task.id in self._instances:
            return
        if retry and task.status != TaskStatus.RECORDING.value:
            # 重试定时器到点时任务可能已被停止/重排/取消，不能再开录。
            return
        fmt = task.record_format
        ext = source_extension(task.url) if fmt == "source" else fmt
        stamp = int(time.time())
        name = build_output_name(task, stamp, ext)
        if retry:
            base, dot, extension = name.rpartition(".")
            name = f"{base}_retry.{extension}"
        path = os.path.join(normalise_path(task.record_dir), name)

        # 首选 ffmpeg 整流复制：-map 0 保留全部音轨（解决双音轨只录一个的问题）。
        # 仅当系统没有 ffmpeg 时才回退到 libmpv stream-record（只录选中音轨）。
        use_ffmpeg = ffmpeg_recorder.has_ffmpeg()
        instance = None
        if use_ffmpeg:
            # v1.1.2：stderr 落到独立日志，停止后汇总源流错误（坏片/过期分片）。
            log_path = ffmpeg_recorder.stderr_log_path(path, task.id)
            instance = ffmpeg_recorder.spawn(task.url, path, log_path=log_path)
            if instance is not None:
                self._ffmpeg_logs[task.id] = log_path
        if instance is None:
            # 回退：libmpv stream-record
            use_ffmpeg = False
            try:
                ensure_bin_path()
                import mpv  # type: ignore
                instance = mpv.MPV(
                    vo="null", ao="null",
                    input_default_bindings=False, input_vo_keyboard=False,
                    terminal=False, msg_level="all=warn",
                    stream_record=path,
                )
                def _on_libmpv_record_event(event, t=task, inst=None, output=path):
                    data = event.as_dict() if hasattr(event, "as_dict") else {}
                    name = data.get("event") or getattr(event, "event", "")
                    if isinstance(name, bytes):
                        name = name.decode("utf-8", "replace")
                    if name == "file-loaded":
                        # 构造期设置的 stream-record 在部分 libmpv 版本/平台
                        # 会被 loadfile 忽略，表现为文件已创建但始终 0 bytes。
                        # 文件加载完成后补设一次（仅在尚未生效时），不影响 Windows。
                        try:
                            if not inst.stream_record:
                                inst.stream_record = output
                                record_logger.info(f"任务 {t.id} 在 file-loaded 后确认 stream-record")
                        except Exception as exc:
                            record_logger.warning(f"任务 {t.id} 补设 stream-record 失败：{exc}")
                    self._on_record_event(t, event)

                instance.register_event_callback(
                    lambda event, t=task, inst=instance: _on_libmpv_record_event(event, t, inst)
                )
                instance.play(task.url)
            except Exception as exc:
                task.status = TaskStatus.FAILED.value
                task.error = str(exc)
                record_logger.error(f"任务 {task.id} 开录失败：{exc}")
                self._notify(task)
                return

        self._instances[task.id] = instance
        # 记录使用的录制后端，供停止/断流判定使用
        self._backend[task.id] = "ffmpeg" if use_ffmpeg else "mpv"
        if not retry:
            # 新一轮（非重试）录制开始，清零该任务上一轮遗留的重试计数。
            self._retry_count.pop(task.id, None)
        task.status = TaskStatus.RECORDING.value
        task.output = path
        task.started_ts = stamp
        task.actual_start = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        task.error = ""
        record_logger.info(
            f"开录 {task.id} | {task.channel} | 后端={'ffmpeg(全音轨)' if use_ffmpeg else 'libmpv'} | "
            f"{task.url} | {path}"
        )
        if use_ffmpeg:
            # ffmpeg 无事件回调，用定时器监控进程意外退出（断流重连）
            QTimer.singleShot(2000, lambda: self._monitor_ffmpeg(task))
        self._notify(task)
        self.message.emit(f"{tr('开始录制')}: {task.channel}")

    def _monitor_ffmpeg(self, task: RecordTask) -> None:
        """ffmpeg 后端：进程意外退出且未到结束时间时重连；到点由 _tick 收尾。"""
        instance = self._instances.get(task.id)
        if instance is None or self._backend.get(task.id) != "ffmpeg":
            return
        if task.status != TaskStatus.RECORDING.value:
            return
        exit_code = getattr(instance, "poll", lambda: None)()
        if exit_code is None:
            # 仍在录制，2 秒后再查
            QTimer.singleShot(2000, lambda: self._monitor_ffmpeg(task))
            return
        # 进程已退出：若非主动停止（主动 stopping 会先 pop 实例），视为断流
        end = parse_time(task.end_time)
        if end is None or datetime.now() >= end:
            return
        record_logger.warning(f"任务 {task.id} ffmpeg 进程退出(code={exit_code})，触发断流重连")
        self._instances.pop(task.id, None)
        self._retry_if_needed(task)

    def _log_ffmpeg_errors(self, task_id: str) -> None:
        """把本次 ffmpeg stderr 里的关键错误写入录制日志。"""
        log_path = self._ffmpeg_logs.pop(task_id, "")
        if not log_path:
            return
        summary = record_quality.summarize_ffmpeg_log(log_path)
        if summary:
            record_logger.warning(f"任务 {task_id} ffmpeg 源流错误：{summary}")

    def _finish_quality_check(self, task: RecordTask, report: record_quality.QualityReport) -> None:
        """ffprobe 扫描完成回调：超阈值时把任务标记为部分录制。"""
        summary = report.summary()
        if not summary:
            return
        if not report.is_partial:
            record_logger.info(f"任务 {task.id} 质量检查：{summary}")
            return
        task.status = TaskStatus.PARTIAL.value
        # v1.1.8：用报告自身描述问题（空洞 / 音轨错位 / 时长短缺），不再写死
        # 「源流分片丢失，文件画面不完整」——画面其实完好，真正原因是时间戳/
        # 分片/轨道缺失，旧文案会误导用户以为画面损坏。
        task.error = summary
        record_logger.warning(f"任务 {task.id} 标记为部分录制：{summary}")
        self._notify(task)

    def _start_quality_check(self, task: RecordTask) -> None:
        """到点/手动停止后异步扫描输出文件，避免大文件卡住 UI。"""
        path = task.output
        if not path or not os.path.isfile(path):
            return
        # 计划时长 = end_time - start_time，用于检出分片过期导致的整体短缺。
        planned = 0.0
        start = parse_time(task.start_time)
        end = parse_time(task.end_time)
        if start is not None and end is not None and end > start:
            planned = (end - start).total_seconds()
        worker = _QualityCheckThread(path, task.id, planned_duration=planned)
        worker.result.connect(
            lambda tid, report, t=task: self._on_quality_result(tid, report, t)
        )
        worker.finished.connect(lambda w=worker: self._drop_quality_worker(w))

        def _run(tid=task.id):
            self._quality_checks[tid] = worker
            worker.start()

        QTimer.singleShot(0, _run)

    def _on_quality_result(
        self, task_id: str, report: record_quality.QualityReport, task: RecordTask
    ) -> None:
        # 循环任务在 stop_task 中已重排为下一次等待，本次的完成态已被覆盖，
        # 此时不再改写任务状态，只在日志里留下质量结论。
        if self.find(task.id) is task and task.status == TaskStatus.COMPLETED.value:
            self._finish_quality_check(task, report)
        else:
            summary = report.summary()
            if summary:
                level = "部分录制" if report.is_partial else "质量检查"
                record_logger.warning(f"任务 {task_id} {level}（已重排）：{summary}")

    def _drop_quality_worker(self, worker: QThread) -> None:
        if worker in self._quality_workers:
            self._quality_workers.remove(worker)
        worker.deleteLater()
        for task_id, value in list(self._quality_checks.items()):
            if value is worker:
                self._quality_checks.pop(task_id, None)

    def stop_task(self, task_id: str, *, user: bool = True) -> str:
        """正常收尾：先清空 stream-record 让 muxer 写尾，再终止实例。"""
        task = self.find(task_id)
        if task is None:
            return "任务不存在"
        instance = self._instances.pop(task_id, None)
        used_ffmpeg = self._backend.get(task_id) == "ffmpeg"
        if instance is not None:
            if used_ffmpeg:
                ffmpeg_recorder.stop(instance)
            else:
                try:
                    instance.stream_record = ""
                except Exception as exc:
                    record_logger.warning(f"任务 {task_id} 写尾失败：{exc}")
                try:
                    instance.terminate()
                except Exception:
                    pass
        self._backend.pop(task_id, None)
        self._retry_count.pop(task_id, None)
        if used_ffmpeg:
            self._log_ffmpeg_errors(task_id)
        task.status = TaskStatus.COMPLETED.value
        task.stopped_ts = int(time.time())
        if task.output and os.path.isfile(task.output):
            task.size = os.path.getsize(task.output)
        record_logger.info(
            f"停止录制 {task_id} | {task.channel} | {'用户操作' if user else '到点自动'} | "
            f"{task.output} | {task.size} bytes"
        )
        # 循环任务完成本次后自动顺延到下一次；单次任务保持已完成。
        rescheduled = self._reschedule(task)
        if rescheduled:
            record_logger.info(
                f"任务 {task_id} 为循环任务，已重排下一次至 {task.start_time}"
            )
        self._notify(task)
        if used_ffmpeg and not rescheduled:
            self._start_quality_check(task)
        return ""

    def cancel_task(self, task_id: str) -> str:
        task = self.find(task_id)
        if task is None:
            return "任务不存在"
        if task.status not in (TaskStatus.WAITING.value, TaskStatus.RECORDING.value):
            return "当前状态不可取消"
        instance = self._instances.pop(task_id, None)
        used_ffmpeg = self._backend.get(task_id) == "ffmpeg"
        if instance is not None:
            if used_ffmpeg:
                ffmpeg_recorder.stop(instance)
            else:
                # 与 stop_task 一致：先清空 stream-record 让 muxer 写尾再终止。
                try:
                    instance.stream_record = ""
                except Exception as exc:
                    record_logger.warning(f"任务 {task_id} 取消时写尾失败：{exc}")
                try:
                    instance.terminate()
                except Exception:
                    pass
        self._backend.pop(task_id, None)
        self._retry_count.pop(task_id, None)
        if used_ffmpeg:
            self._log_ffmpeg_errors(task_id)
        task.status = TaskStatus.CANCELLED.value
        task.error = "用户取消"
        record_logger.warning(f"取消录制 {task_id} | {task.channel}")
        self._notify(task)
        return ""

    def _on_record_event(self, task: RecordTask, event) -> None:
        """录制实例收到 end-file：仅处理非主动停止造成的断流。"""
        # python-mpv 1.x 的 MpvEvent 是字典封装，event/reason 需从 as_dict() 取，
        # 直接 getattr 会永远为空，导致断流后不会重连。
        data = event.as_dict() if hasattr(event, "as_dict") else {}
        name = data.get("event") or getattr(event, "event", "")
        # python-mpv 1.x 的事件字段是 bytes，b'end-file' != 'end-file' 会让
        # 断流判定永远不成立，录制中断后不会重连。
        if isinstance(name, bytes):
            name = name.decode("utf-8", "replace")
        if name != "end-file":
            return
        if task.status != TaskStatus.RECORDING.value:
            return
        if self.find(task.id) is not task:
            return
        self._instances.pop(task.id, None)
        reason = data.get("reason") or getattr(event, "reason", "")
        record_logger.warning(f"任务 {task.id} 检测到断流：{reason}")
        self._retry_if_needed(task)

    def _retry_if_needed(self, task: RecordTask) -> None:
        """录制中实例意外退出且未到结束时间时重连续录。"""
        if task.id in self._instances:
            return
        end = parse_time(task.end_time)
        if end is None or datetime.now() >= end:
            return
        count = self._retry_count.get(task.id, 0) + 1
        self._retry_count[task.id] = count
        if count > 10:
            task.status = TaskStatus.PARTIAL.value
            task.error = "重试次数超限，保留已录制片段"
            record_logger.error(f"任务 {task.id} 重试超限")
            self._notify(task)
            return
        record_logger.warning(
            f"任务 {task.id} 流中断，{self._settings.record_retry_interval}s 后重连（第 {count} 次）"
        )
        QTimer.singleShot(
            self._settings.record_retry_interval * 1000,
            lambda tid=task.id: self._retry_launch(tid),
        )

    def _retry_launch(self, task_id: str) -> None:
        """重试定时器回调：仅当任务仍在录制中且未到结束时刻才重新开录。

        任务在等待重试期间可能已被停止、取消、删除，或循环任务已重排回
        「等待中」；此时必须丢弃这次重试，否则会绕过录制时间窗提前开录。
        """
        task = self.find(task_id)
        if task is None or task.status != TaskStatus.RECORDING.value:
            return
        if task.id in self._instances:
            return
        end = parse_time(task.end_time)
        if end is None or datetime.now() >= end:
            return
        self._launch(task, retry=True)

    def shutdown(self, stop_recordings: bool = True) -> None:
        """退出清理。

        stop_recordings=True（默认）：正常收尾所有录制任务（保存并标记完成/重排）。
        stop_recordings=False：仅终止采集进程，保留任务「录制中」状态，
        下次启动由 _restore() 标记为「程序中断」，供退出确认里选「否」使用。
        """
        self.stop_timer()
        if stop_recordings:
            for task_id in list(self._instances):
                self.stop_task(task_id, user=False)
        else:
            for task_id in list(self._instances):
                instance = self._instances.pop(task_id, None)
                used_ffmpeg = self._backend.pop(task_id, None) == "ffmpeg"
                if instance is None:
                    continue
                if used_ffmpeg:
                    try:
                        ffmpeg_recorder.stop(instance)
                    except Exception:
                        pass
                else:
                    try:
                        instance.stream_record = ""
                    except Exception:
                        pass
                    try:
                        instance.terminate()
                    except Exception:
                        pass
        self._retry_count.clear()

    # ---------- 内部 ----------
    def _notify(self, task: RecordTask) -> None:
        self._save()
        self.taskChanged.emit(task.id)

    def _save(self) -> None:
        self._store.save_tasks(self._tasks)
        self.tasksChanged.emit()
