"""基于系统 ffmpeg 的流录制：整流 stream copy，保留全部音轨。

libmpv 的 ``stream-record`` 只写入"被选中"的轨道，遇到双音轨（如 mp2 + ac3）
IPTV 时只会录下其中一个。ffmpeg 的 ``-map 0 -c copy`` 会映射并复制 demuxer
中的全部流，完整保留双音轨。ffmpeg 作为可选外部工具（从 bin/ 或系统 PATH
查找，不随包），不可用时调用方回退到 libmpv。

v1.1.2：ffmpeg 的 stderr 不再丢弃，每个任务写入独立日志文件（``log/`` 下），
停止录制后由 record_quality 汇总关键错误，便于定位源流坏片/过期分片。

v1.1.8：针对 HLS 直播录制的两类现场故障做代码级加固（见 build_ffmpeg_cmd）：
- 分片过期（``expired from playlists``）：加 ``-live_start_index 0`` 从最新分片
  起录，减少 demuxer 落后于直播边缘而被跳过分片；``-max_muxing_queue_size``
  防止三轨初始化等待时丢包。
- 网络抖动：只对 network error 自动重连（``-reconnect_on_network_error``），
  **刻意不启用 ``-reconnect_at_eof``**（HLS 分片读完的正常 EOF 会触发假重连，
  现场实测导致服务端 429 限流）。
- 时间戳规整：``-fflags +genpts+igndts`` + ``-avoid_negative_ts make_zero``，
  忽略源流错乱的 DTS 并重生成 PTS，避免坏时间戳透传进文件。
"""

from __future__ import annotations

import os
import re
import shutil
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


_HAS_FFMPEG_CACHE: Optional[bool] = None


def has_ffmpeg(refresh: bool = False) -> bool:
    """探测系统是否可用 ffmpeg（结果缓存，不启动子进程）。

    v1.2.4：不再每次开录都在 GUI 线程同步执行 ``ffmpeg -version``（慢盘或
    杀毒软件扫描时最长阻塞 5 秒）。改为只检查随包路径或 PATH 中的可执行
    文件是否存在并缓存结果；若文件存在但实际无法运行，spawn() 会启动失败
    并自动回退 libmpv，行为安全。
    """
    global _HAS_FFMPEG_CACHE
    if _HAS_FFMPEG_CACHE is not None and not refresh:
        return _HAS_FFMPEG_CACHE
    binary = ffmpeg_path()
    if not binary:
        available = False
    elif binary == "ffmpeg":
        available = shutil.which("ffmpeg") is not None
    else:
        available = os.path.isfile(binary)
    _HAS_FFMPEG_CACHE = available
    return available


def is_hls_source(url: str) -> bool:
    """URL 是否 HLS 播放列表（m3u8/m3u，可带查询串）。"""
    from urllib.parse import urlparse
    return urlparse(url or "").path.lower().endswith((".m3u8", ".m3u"))


def build_ffmpeg_cmd(url: str, output: str, fmt: str = "source") -> list[str]:
    """构造整流复制命令：-map 0 保留全部音视频轨道，不做重编码。

    fmt='source' 时由输出扩展名决定封装（调用方已按源类型选好 .ts/.mp4 等）；
    其余格式同样交给扩展名，保证与 libmpv 回退路径行为一致。

    v1.1.8：在输入侧与输出侧加入经现场日志验证的稳健参数（均可安全用于
    -c copy，不改变音轨数量、不重编码）：
      - 输入 -reconnect_on_network_error 1：TCP/连接错误自动重连（不含 EOF，
        避免 HLS 分片正常结束被误判为断流而触发 429）。
      - HLS 源额外 -live_start_index 0：从直播边缘最新分片起录，减少 demuxer
        落后被跳过（expired from playlists）导致的内容缺失。
      - -fflags +genpts+igndts：忽略源流错乱 DTS、按需重生成 PTS。
      - 输出 -avoid_negative_ts make_zero：时间戳平移到非负，避免播放器时间轴
        异常；-max_muxing_queue_size 1024：多轨初始化期间缓冲更充足。
    """
    cmd = [
        ffmpeg_path() or "ffmpeg",
        "-hide_banner", "-loglevel", "warning",
        "-rw_timeout", "15000000",  # 网络读超时 15s（微秒），避免卡死
        "-reconnect", "1",
        "-reconnect_on_network_error", "1",
        "-reconnect_delay_max", "5",
    ]
    if is_hls_source(url):
        # 从最新分片开始，降低落后直播边缘而丢分片（现场主因）的概率。
        cmd += ["-live_start_index", "0"]
    cmd += [
        "-fflags", "+genpts+igndts",
        "-i", url,
        "-map", "0",                # 关键：映射全部流（含所有音轨）
        "-c", "copy",               # 不重编码，仅换封装/透传
        "-avoid_negative_ts", "make_zero",
        "-max_muxing_queue_size", "1024",
        "-f", "mpegts" if output.lower().endswith(".ts") else _guess_format(output),
        "-y", output,
    ]
    return cmd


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
