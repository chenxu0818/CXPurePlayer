"""回归：循环任务录制一次后不得退化为单次。

覆盖两类现象：
- 频率列显示“单次”：RecordTask 从 JSON 恢复时，循环规则仍在却被记成 once。
- 不再录下一次：time_start/time_end 缺失导致 _reschedule 直接放弃重排。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta  # noqa: E402

from app.core.models import RecordTask, TaskStatus  # noqa: E402
from app.core.recorder import Recorder, parse_time  # noqa: E402
from app.core.settings import AppSettings  # noqa: E402


def _recorder() -> Recorder:
    r = Recorder(AppSettings())
    r._save = lambda: None  # type: ignore[method-assign]
    return r


def test_from_dict_restores_frequency_from_cycle_rules() -> None:
    # frequency 值损坏（空/未知）时，依据仍在的循环规则字段还原
    weekly = RecordTask.from_dict({
        "id": "w", "channel": "c", "frequency": "",
        "weekdays": "0,2", "time_start": "20:00", "time_end": "21:00",
    })
    assert weekly.frequency == "weekly"

    custom = RecordTask.from_dict({
        "id": "c", "channel": "c", "frequency": None,
        "custom_dates": "2026-12-01,2026-12-05",
        "time_start": "20:00", "time_end": "21:00",
    })
    assert custom.frequency == "custom"

    daily = RecordTask.from_dict({
        "id": "d", "channel": "c", "frequency": "Daily",
        "time_start": "20:00", "time_end": "21:00",
    })
    assert daily.frequency == "daily"


def test_from_dict_restores_cycle_misrecorded_as_once() -> None:
    # 现场场景：每日任务录制完成后，frequency 被异常记成 once，但循环时刻仍在。
    # 有成对的 time_start/time_end，应还原为 daily 并恢复重排能力。
    daily = RecordTask.from_dict({
        "id": "cctv8", "channel": "CCTV8", "frequency": "once",
        "start_time": "2026-11-29 13:00", "end_time": "2026-11-29 15:00",
        "time_start": "13:00", "time_end": "15:00", "run_index": 1,
    })
    assert daily.frequency == "daily"

    weekly = RecordTask.from_dict({
        "id": "w", "channel": "c", "frequency": "once",
        "weekdays": "0,2,4", "time_start": "20:00", "time_end": "21:00",
        "run_index": 3,
    })
    assert weekly.frequency == "weekly"

    custom = RecordTask.from_dict({
        "id": "c", "channel": "c", "frequency": "once",
        "custom_dates": "2026-12-01,2026-12-05",
        "time_start": "20:00", "time_end": "21:00",
    })
    assert custom.frequency == "custom"


def test_from_dict_keeps_genuine_once_task() -> None:
    # 合法 once 必须尊重：只有单个残留字段、无成对时刻、run_index=0 时
    # 视为从循环切回单次的任务，不能被误判为循环而反复录制。
    once = RecordTask.from_dict({
        "id": "o", "channel": "c", "frequency": "once",
        "start_time": "2026-12-01 20:00", "end_time": "2026-12-01 21:00",
        "time_start": "20:00", "weekdays": "0,2",
    })
    assert once.frequency == "once"

    # 干净的合法单次任务：无任何循环规则字段
    clean = RecordTask.from_dict({
        "id": "o2", "channel": "c", "frequency": "once",
        "start_time": "2026-12-01 20:00", "end_time": "2026-12-01 21:00",
    })
    assert clean.frequency == "once"


def test_reschedule_without_hhmm_still_loops() -> None:
    r = _recorder()
    now = datetime.now()
    start = (now - timedelta(hours=2)).replace(second=0, microsecond=0)
    end = start + timedelta(hours=1)
    task = RecordTask(
        id="x", channel="c", frequency="daily",
        # 故意缺失 time_start/time_end，模拟损坏/旧数据
        time_start="", time_end="",
        start_time=start.strftime("%Y-%m-%d %H:%M"),
        end_time=end.strftime("%Y-%m-%d %H:%M"),
        status=TaskStatus.RECORDING.value,
    )
    ok = r._reschedule(task)
    assert ok is True
    assert task.frequency == "daily"
    assert task.status == TaskStatus.WAITING.value
    new_start = parse_time(task.start_time)
    assert new_start is not None and new_start > now
    # 缺失的时刻被成功推断并回填
    assert task.time_start == "20:00" or task.time_start == start.strftime("%H:%M")


def test_reschedule_repairs_frequency_misrecorded_as_once() -> None:
    # 运行期 frequency 被异常写成 once 的每日任务，录制完成后必须仍重排，
    # 不能退化成单次（用户现场“CCTV8下午电视”的复现用例）。
    r = _recorder()
    now = datetime.now()
    start = (now - timedelta(hours=2)).replace(second=0, microsecond=0)
    end = start + timedelta(hours=1)
    task = RecordTask(
        id="cctv8", channel="CCTV8", frequency="once",  # 异常写入的 once
        start_time=start.strftime("%Y-%m-%d %H:%M"),
        end_time=end.strftime("%Y-%m-%d %H:%M"),
        time_start=start.strftime("%H:%M"),
        time_end=end.strftime("%H:%M"),
        run_index=1,
        status=TaskStatus.RECORDING.value,
    )
    assert r._reschedule(task) is True
    assert task.frequency == "daily"
    assert task.status == TaskStatus.WAITING.value
    new_start = parse_time(task.start_time)
    assert new_start is not None and new_start > now


def test_reschedule_weekly_keeps_frequency() -> None:
    r = _recorder()
    now = datetime.now()
    start = (now - timedelta(hours=2)).replace(second=0, microsecond=0)
    task = RecordTask(
        id="w", channel="c", frequency="weekly", weekdays="0,1,2,3,4,5,6",
        time_start=start.strftime("%H:%M"),
        time_end=(start + timedelta(hours=1)).strftime("%H:%M"),
        start_time=start.strftime("%Y-%m-%d %H:%M"),
        end_time=(start + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"),
        status=TaskStatus.RECORDING.value,
    )
    assert r._reschedule(task) is True
    assert task.frequency == "weekly"
    assert task.status == TaskStatus.WAITING.value
