"""v1.2.4 真实 EXE 隔离验证：
- 独立 TEMP / 应用目录运行打包后的 EXE，不触碰用户真实配置；
- 验证进程存活、窗口标题、解压目录 _MEI* 与主题缓存全部落在 <TEMP>/CXPurePlayer；
- 验证包内含 qwebp.dll（WEBP 截图）与 libmpv-2.dll；
- 发送 WM_CLOSE（close_action=quit）验证正常退出后 _MEI* 清理、进程退出。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import shutil
import subprocess
import sys
import tempfile
import time

import psutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE_SRC = os.path.join(ROOT, "dist", "CXPurePlayer-v1.2.4-win-x64.exe")

BASE = tempfile.mkdtemp(prefix="cxp_v124_exe_verify_", dir=ROOT)
results: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((bool(ok), name, detail))
    print(("PASS" if ok else "FAIL") + " | " + name + ((" | " + detail) if detail else ""), flush=True)


def find_windows(pids: set[int]) -> list[tuple[int, str]]:
    user32 = ctypes.windll.user32
    found: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _enum(hwnd, lparam):
        proc_id = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value in pids and user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            found.append((hwnd, buf.value))
        return True

    user32.EnumWindows(_enum, 0)
    return found


try:
    sandbox = os.path.join(BASE, "sandbox")
    own_temp = os.path.join(sandbox, "TEMP")
    own_app = os.path.join(sandbox, "app")
    os.makedirs(own_temp)
    os.makedirs(own_app)
    exe = os.path.join(own_app, "CXPurePlayer-v1.2.4-win-x64.exe")
    try:
        os.link(EXE_SRC, exe)
    except OSError:
        shutil.copy2(EXE_SRC, exe)

    with open(os.path.join(own_app, "settings.ini"), "w", encoding="utf-8", newline="") as f:
        f.write(
            "[General]\ndiagnostics_enabled=false\ntheme=stellar\n"
            "close_action=quit\nremember_position=false\n"
            "screenshot_format=webp\n"
        )

    env = os.environ.copy()
    env["TEMP"] = own_temp
    env["TMP"] = own_temp
    env["TMPDIR"] = own_temp
    proc = subprocess.Popen([exe], env=env, cwd=own_app)
    time.sleep(7)
    check("EXE 启动后持续运行", proc.poll() is None, f"poll={proc.poll()}")
    exe_size = os.path.getsize(exe)
    check("EXE 体积正常", exe_size > 60 * 1024 * 1024, f"{exe_size} bytes")

    proc_obj = psutil.Process(proc.pid)
    tree_pids = {proc.pid} | {c.pid for c in proc_obj.children(recursive=True)}
    wins = find_windows(tree_pids)
    titles = [t for _h, t in wins]
    check("主窗口已创建", any(t for t in titles), str(titles))
    check("窗口标题为应用名", any("CXPurePlayer" in t for t in titles), str(titles))

    cache_root = os.path.join(own_temp, "CXPurePlayer")
    cache_items = os.listdir(cache_root) if os.path.isdir(cache_root) else []
    mei = [n for n in cache_items if n.startswith("_MEI")]
    pngs = [n for n in cache_items if n.startswith("cxp_") and n.lower().endswith(".png")]
    temp_root = os.listdir(own_temp)
    check("专属缓存目录存在", os.path.isdir(cache_root), cache_root)
    check("_MEI 解压目录落在专属目录", bool(mei), str(mei))
    check("主题 PNG 落在专属目录", bool(pngs), str(pngs[:5]))
    check("TEMP 根无散落缓存", temp_root == ["CXPurePlayer"], str(temp_root))

    qwebp = []
    libmpv = []
    for name in mei:
        mei_dir = os.path.join(cache_root, name)
        for root, _dirs, files in os.walk(mei_dir):
            for fn in files:
                low = fn.lower()
                if low == "qwebp.dll":
                    qwebp.append(os.path.join(root, fn))
                if low == "libmpv-2.dll":
                    libmpv.append(os.path.join(root, fn))
    check("包内包含 WEBP 截图插件 qwebp.dll", bool(qwebp), str(qwebp[:1]))
    check("包内包含 libmpv-2.dll", bool(libmpv), str(libmpv[:1]))

    dia = []
    log_dir = os.path.join(own_app, "log")
    if os.path.isdir(log_dir):
        dia = [n for n in os.listdir(log_dir) if "diagnose" in n]
    check("diagnostics_enabled=false 不生成诊断日志", not dia, str(dia))

    # 发送 WM_CLOSE 走正常退出链
    WM_CLOSE = 0x0010
    hwnds = [h for h, _t in wins]
    for hwnd in hwnds:
        ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    deadline = time.time() + 10
    while time.time() < deadline and proc.poll() is None:
        time.sleep(0.2)
    exited = proc.poll() is not None
    check("WM_CLOSE 正常退出", exited, f"code={proc.poll()}")
    if not exited:
        proc.kill()
        proc.wait(timeout=5)
    time.sleep(1.0)
    remain = os.listdir(cache_root) if os.path.isdir(cache_root) else []
    check("退出后清理 _MEI* 解压目录", not any(n.startswith("_MEI") for n in remain), str(remain))

    failed = [r for r in results if not r[0]]
    print(f"SUMMARY total={len(results)} failed={len(failed)}", flush=True)
    sys.exit(0 if not failed else 1)
finally:
    try:
        if "proc" in locals() and proc.poll() is None:
            try:
                for child in psutil.Process(proc.pid).children(recursive=True):
                    child.kill()
            except Exception:
                pass
            proc.kill()
            proc.wait(timeout=5)
    except Exception:
        pass
    time.sleep(0.5)
    try:
        shutil.rmtree(BASE, ignore_errors=True)
    except Exception:
        pass
