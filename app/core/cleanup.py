"""缓存 / 日志手动清理：枚举目标、统计大小、删除、打开文件/目录。

只负责数据与文件操作，不涉及 UI。条目统一为 CleanupEntry：
- name：展示名（文件名或目录名）
- path：绝对路径
- is_dir：是否为目录
- size：字节数（目录为其下所有文件累计）

v1.2.2：缓存统一放在 ``<TEMP>/CXPurePlayer`` 专属目录（由 cache_dir 提供）。
v1.2.3：缓存清理只扫描该专属目录，不再扫描系统 TEMP 根目录（旧版按 ``cx*``
前缀兼容历史残留会误列其它程序的临时文件）。``_MEI*`` 仍以目录内
``bin/libmpv-2.dll`` 判定归属，且排除当前运行的 ``sys._MEIPASS``。
日志 = ``<user_data_root>/log`` 下的 ``*.log`` 文件。
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass

from .cache_dir import cache_root as dedicated_cache_root
from .settings import user_data_root

# 打开文件上限：超过 5 MB 不允许用记事本打开（避免卡死 / 大文本）。
OPEN_FILE_LIMIT = 5 * 1024 * 1024

# 可用记事本打开的纯文本扩展名（小写）。图片 / 音视频 / 二进制文件不在白名单内，
# 界面上直接隐藏「打开文件」按钮，而不是点了再提示。
TEXT_EXTENSIONS = frozenset({
    ".log", ".txt", ".md", ".json", ".xml", ".ini", ".cfg", ".conf",
    ".csv", ".yaml", ".yml", ".m3u", ".m3u8", ".srt", ".vtt",
})


@dataclass
class CleanupEntry:
    name: str
    path: str
    is_dir: bool
    size: int


def cache_root() -> str:
    """v1.2.2：本项目专属缓存目录 <TEMP>/CXPurePlayer。"""
    return dedicated_cache_root()


def log_root() -> str:
    return os.path.join(user_data_root(), "log")


def _tree_size(path: str) -> int:
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _entries_in(directory: str, predicate, seen: set | None = None) -> list[CleanupEntry]:
    result: list[CleanupEntry] = []
    if not os.path.isdir(directory):
        return result
    try:
        names = os.listdir(directory)
    except OSError:
        return result
    for name in names:
        path = os.path.join(directory, name)
        key = os.path.normcase(os.path.abspath(path))
        if seen is not None:
            if key in seen:
                continue
            seen.add(key)
        try:
            # predicate 同时拿到 name 和 path：_MEI* 目录需要读目录内容才能判定归属。
            if not predicate(name, path):
                continue
        except Exception:
            continue
        if not (os.path.isfile(path) or os.path.isdir(path)):
            continue
        result.append(CleanupEntry(
            name=name, path=path, is_dir=os.path.isdir(path),
            size=_tree_size(path),
        ))
    # 按最后修改时间升序（最旧在前），时间相同用名称兜底保证稳定。
    result.sort(key=lambda e: (_entry_mtime(e), e.name.lower()))
    return result


def _entry_mtime(entry: CleanupEntry) -> float:
    """条目最后修改时间戳；读取失败排到最前。"""
    try:
        return os.path.getmtime(entry.path)
    except OSError:
        return 0.0


def _is_our_cache_name(name: str) -> bool:
    """专属缓存目录内的本项目缓存命名。

    本项目的缓存：当前版本 ``cxp_*``（c-x-p），历史版本残留 ``cx_*``
    （c-x-下划线，如 cx_v101_*/cx_record_*/cx_remember_*）。
    仍排除 CXVideoCutter 的 ``cxvc*``/``cx-video-cutter*`` 前缀（防御性过滤）。
    """
    if not name.startswith("cx"):
        return False
    return not name.startswith(("cxvc", "cx-video-cutter"))


def _is_mei_cache(name: str, path: str) -> bool:
    """PyInstaller onefile 的 _MEI* 解压目录：纳入历史版本残留，排除当前运行版本。

    - 只认 ``_MEI`` 开头的目录；
    - 含 ``bin/libmpv-2.dll`` 才是 CXPurePlayer 的（CXVideoCutter 的含 ffmpeg/avcodec，无 libmpv）；
    - 排除 ``sys._MEIPASS``——当前正在运行的这个版本的解压目录，删掉会破坏运行中的程序。
    """
    if not name.startswith("_MEI") or not os.path.isdir(path):
        return False
    current = getattr(sys, "_MEIPASS", "") or ""
    if current and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(current)):
        return False
    return os.path.isfile(os.path.join(path, "bin", "libmpv-2.dll"))


def _is_cache_entry(name: str, path: str) -> bool:
    return _is_our_cache_name(name) or _is_mei_cache(name, path)


def cache_entries() -> list[CleanupEntry]:
    """CXPurePlayer 缓存：只扫描 ``<TEMP>/CXPurePlayer`` 专属目录。

    v1.2.3：取消系统 TEMP 根目录兼容扫描，避免把其它程序以 ``cx`` 开头的临时
    文件误列为本项目缓存并删除。_MEI* 解压目录只纳入历史版本残留（含 libmpv
    判定为本项目），当前运行版本的 ``sys._MEIPASS`` 自身排除。只列顶层条目
    本身；目录只显示一条，不递归展示内部文件。
    """
    return _entries_in(cache_root(), _is_cache_entry)


def log_entries() -> list[CleanupEntry]:
    """用户数据 log 目录下的所有 .log 文件。"""
    return _entries_in(log_root(), lambda name, path: name.lower().endswith(".log"))


def format_date(entry: CleanupEntry) -> str:
    """条目最后修改时间，格式 YYYY-MM-DD HH:MM（缓存弹窗日期列用）。"""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(entry.path)))
    except (OSError, ValueError, OverflowError):
        return ""


def format_size(size: int) -> str:
    """人类可读大小：B / KB / MB / GB，保留 1 位小数（B 为整数）。"""
    size = max(0, int(size))
    if size < 1024:
        return f"{size} B"
    if size < 1024 ** 2:
        return f"{size / 1024:.1f} KB"
    if size < 1024 ** 3:
        return f"{size / 1024 ** 2:.1f} MB"
    return f"{size / 1024 ** 3:.1f} GB"


def remove_entry(entry: CleanupEntry) -> None:
    """删除单个条目；文件用 os.remove，目录用 shutil.rmtree。"""
    if entry.is_dir:
        shutil.rmtree(entry.path)
    else:
        os.remove(entry.path)


def parent_dir(entry: CleanupEntry) -> str:
    """条目所在的目录（打开文件按钮定位用）。"""
    return entry.path if entry.is_dir else os.path.dirname(entry.path)


def can_open_file(entry: CleanupEntry) -> bool:
    """只有纯文本（白名单扩展名）且不超过大小上限的文件才允许用记事本打开。

    图片 / 音视频 / 二进制文件返回 False，界面据此隐藏「打开文件」按钮。
    """
    if entry.is_dir:
        return False
    ext = os.path.splitext(entry.name)[1].lower()
    return ext in TEXT_EXTENSIONS and entry.size <= OPEN_FILE_LIMIT
