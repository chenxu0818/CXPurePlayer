"""v1.1.4 诊断日志：独立文件 log/yyyy-MM-dd-diagnose.log。

专门用于定位「关闭进托盘再恢复后，进度条/播放/静音/音量按钮 UI 不更新」的问题。
设计原则：
- 独立文件，便于整体导出；不污染常规日志。
- GUI 心跳只读取内存快照与控件属性，绝不做同步内核 IPC（诊断本身不能引入卡顿）。
- 所有打点 try/except 包裹，日志系统任何异常都不能影响播放。
- 高频点用 diag_every 节流（默认 2 秒一次），低频事件每次都记。
"""
from __future__ import annotations

import itertools
import logging
import threading
import time

from .logger import _DailyFileHandler

_diag_logger = logging.getLogger("cxpureplayer.diagnose")
_diag_logger.setLevel(logging.INFO)
_diag_logger.propagate = False
if not _diag_logger.handlers:
    _diag_logger.addHandler(_DailyFileHandler("-diagnose"))

_seq = itertools.count(1)
_t0 = time.monotonic()
_last: dict[str, float] = {}


def diag(tag: str, message: str) -> None:
    """写一条诊断日志：全局序号 + 相对启动秒数 + 线程标识 + 标签。"""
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
