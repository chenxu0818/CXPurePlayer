"""v1.1.4 诊断日志：独立文件 log/yyyy-MM-dd-diagnose.log。

专门用于定位「关闭进托盘再恢复后，进度条/播放/静音/音量按钮 UI 不更新」的问题。
设计原则：
- 独立文件，便于整体导出；不污染常规日志。
- GUI 心跳只读取内存快照与控件属性，绝不做同步内核 IPC（诊断本身不能引入卡顿）。
- 所有打点 try/except 包裹，日志系统任何异常都不能影响播放。
- 高频点用 diag_every 节流（默认 2 秒一次），低频事件每次都记。

v1.1.9：诊断日志改为默认关闭、可在设置里开启；单文件超过 10 MB 自动
轮转到下一个序号文件（-diagnose.1.log / .2.log ...），避免长时间运行刷爆磁盘。
"""
from __future__ import annotations

import itertools
import logging
import threading
import time

from .logger import _DailyFileHandler

# 单文件上限：10 MB（超过后轮转）。默认关闭时连 handler 都不创建，磁盘零占用。
DIAG_MAX_BYTES = 10 * 1024 * 1024
_enabled = False

_diag_logger = logging.getLogger("cxpureplayer.diagnose")
_diag_logger.setLevel(logging.INFO)
_diag_logger.propagate = False

_seq = itertools.count(1)
_t0 = time.monotonic()
_last: dict[str, float] = {}


def _ensure_handler() -> None:
    """仅在开启时懒创建 handler，避免默认关闭仍生成空文件。"""
    if _diag_logger.handlers:
        return
    try:
        _diag_logger.addHandler(_DailyFileHandler("-diagnose", max_bytes=DIAG_MAX_BYTES))
    except Exception:
        pass


def set_enabled(enabled: bool) -> None:
    """开关诊断日志（默认关闭）。开启时懒创建轮转 handler。"""
    global _enabled
    _enabled = bool(enabled)
    if _enabled:
        _ensure_handler()


def is_enabled() -> bool:
    return _enabled


def diag(tag: str, message: str) -> None:
    """写一条诊断日志：全局序号 + 相对启动秒数 + 线程标识 + 标签。

    默认关闭：未显式开启时完全不写文件，避免日常运行产生上百 MB 日志。
    """
    if not _enabled:
        return
    try:
        n = next(_seq)
        elapsed = time.monotonic() - _t0
        tid = threading.get_ident()
        _diag_logger.info(
            f"#{n:06d} +{elapsed:8.2f}s [T{tid}] [{tag}] {message}"
        )
    except Exception:
        pass


def diag_every(tag: str, message: str, interval: float = 2.0, key: str = "") -> None:
    """高频点节流：同一 key 在 interval 秒内只记一条。"""
    if not _enabled:
        return
    try:
        now = time.monotonic()
        k = key or tag
        if now - _last.get(k, -1e9) < interval:
            return
        _last[k] = now
        diag(tag, message)
    except Exception:
        pass


def diag_header(version: str) -> None:
    """进程启动写一条分隔头，便于在一次日志里区分多次运行。"""
    if not _enabled:
        return
    try:
        _diag_logger.info(
            "=" * 72
        )
        _diag_logger.info(
            f"DIAG SESSION START version={version} "
            f"localtime={time.strftime('%Y-%m-%d %H:%M:%S')} "
            f"pid={__import__('os').getpid()} mainT={threading.get_ident()}"
        )
    except Exception:
        pass
