"""基于系统 ffmpeg 的流录制：整流 stream copy，保留全部音轨。

libmpv 的 ``stream-record`` 只写入"被选中"的轨道，遇到双音轨（如 mp2 + ac3）
IPTV 时只会录下其中一个。ffmpeg 的 ``-map 0 -c copy`` 会映射并复制 demuxer
中的全部流，完整保留双音轨。ffmpeg 作为可选外部工具（从 bin/ 或系统 PATH
查找，不随包），不可用时调用方回退到 libmpv。

v1.1.2：ffmpeg 的 stderr 不再丢弃，每个任务写入独立日志文件（``log/`` 下），
停止录制后由 record_quality 汇总关键错误，便于定位源流坏片/过期分片。
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from typing import Optional

from .logger import log_error, log_info
from .settings import resource_root, subprocess_env, user_data_root

FFMPEG_CANDIDATES = [
    os.path.join(resource_root(), "bin", "ffmpeg.exe"),
    os.path.join(resource_root(), "bin", "ffmpeg"),
    "/opt/homebrew/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
    "ffmpeg",
]


def ffmpeg_path() -> str:
    """返回可用的 ffmpeg 路径；仅系统 PATH 时返回 'ffmpeg' 供 Popen 解析。"""
    for candidate in FFMPEG_CANDIDATES:
        if candidate == "ffmpeg":
            return candidate  # 交给 Popen 在 PATH 中查找，找不到会抛 FileNotFoundError
        if os.path.isfile(candidate):
            return candidate
    return ""


def has_ffmpeg() -> bool:
    """探测系统是否可用 ffmpeg（真正执行一次 -version）。"""
    binary = ffmpeg_path()
    if not binary:
        return False
    try:
        result = subprocess.run(
            [binary, "-version"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5,
            env=subprocess_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def build_ffmpeg_cmd(url: str, output: str, fmt: str = "source") -> list[str]:
    """构造整流复制命令：-map 0 保留全部音视频轨道，不做重编码。

    fmt='source' 时由输出扩展名决定封装（调用方已按源类型选好 .ts/.mp4 等）；
    其余格式同样交给扩展名，保证与 libmpv 回退路径行为一致。
    """
    return [
        ffmpeg_path() or "ffmpeg",
        "-hide_banner", "-loglevel", "warning",
        "-rw_timeout", "15000000",  # 网络读超时 15s（微秒），避免卡死
        "-i", url,
        "-map", "0",                # 关键：映射全部流（含所有音轨）
        "-c", "copy",               # 不重编码，仅换封装/透传
        "-f", "mpegts" if output.lower().endswith(".ts") else _guess_format(output),
        "-y", output,
    ]


def _guess_format(output: str) -> str:
    ext = os.path.splitext(output)[1].lower().lstrip(".")
    return {"mp4": "mp4", "mkv": "matroska", "flv": "flv", "avi": "avi", "webm": "webm"}.get(ext, "mpegts")


def stderr_log_path(output: str, task_id: str = "") -> str:
    """为一次录制生成独立的 ffmpeg stderr 日志路径。

    放在用户数据目录下的 ``log/``，与按天分片的录制日志同目录；文件名带
    时间戳避免并发任务互相覆盖，也便于按输出文件追溯。
    """
    log_dir = os.path.join(user_data_root(), "log")
    os.makedirs(log_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", task_id)[:24] or "task"
    return os.path.join(log_dir, f"ffmpeg-{stamp}-{safe_id}.log")


def spawn(url: str, output: str, log_path: str = "") -> Optional[subprocess.Popen]:
    """启动 ffmpeg 录制进程；失败返回 None 并写日志。

    ``log_path`` 非空时把 ffmpeg 的 stderr 持续写入该文件（而非丢弃）；
    调用方在停止录制时用 record_quality.summarize_ffmpeg_log() 提取摘要。
    进程对象上挂 ``cx_log_path`` 属性供收尾时读取，不影响 Popen 原有接口。
    """
    cmd = build_ffmpeg_cmd(url, output)
    stderr_target = subprocess.DEVNULL
    if log_path:
        try:
            os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
            stderr_target = open(log_path, "wb")
        except OSError as exc:
            log_error(f"[录制] ffmpeg 日志无法创建 {log_path}：{exc}")
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=stderr_target,
            env=subprocess_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        proc.cx_log_path = log_path if log_path else ""  # type: ignore[attr-defined]
        if log_path and stderr_target is not subprocess.DEVNULL:
            proc.cx_stderr_handle = stderr_target  # type: ignore[attr-defined]
        log_info(f"[录制] ffmpeg 整流录制启动：{output}（保留全部音轨）")
        return proc
    except (OSError, subprocess.SubprocessError) as exc:
        log_error(f"[录制] ffmpeg 启动失败，将回退 libmpv：{exc}")
        if stderr_target is not subprocess.DEVNULL:
            try:
                stderr_target.close()  # type: ignore[union-attr]
            except OSError:
                pass
        return None


def close_log(proc: subprocess.Popen) -> None:
    """关闭本次录制专属的 stderr 日志文件句柄（ffmpeg 退出后调用）。"""
    handle = getattr(proc, "cx_stderr_handle", None)
    if handle is not None:
        try:
            handle.close()
        except OSError:
            pass
        try:
            del proc.cx_stderr_handle  # type: ignore[attr-defined]
        except AttributeError:
            pass


def stop(proc: subprocess.Popen, timeout: float = 8.0) -> None:
    """优雅停止：向 stdin 发 q 让 ffmpeg 写完 muxer 尾，超时再强杀。"""
    if proc.poll() is not None:
        close_log(proc)
        return
    try:
        if proc.stdin is not None:
            proc.stdin.write(b"q\n")
            proc.stdin.flush()
            try:
                proc.wait(timeout=timeout)
                close_log(proc)
                return
            except subprocess.TimeoutExpired:
                pass
    except (OSError, ValueError):
        pass
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception:
            pass
    except Exception:
        pass
    finally:
        close_log(proc)
