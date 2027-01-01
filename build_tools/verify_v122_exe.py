"""v1.2.2 真实 EXE 隔离验证：
1) 所有缓存（主题 PNG、_MEI* 解压目录）落在 <TEMP>/CXPurePlayer 内，TEMP 根无散落；
2) LF 行尾 ini 中 diagnostics_enabled=false 时不再生成 diagnose 日志；true 时生成。
用独立 TEMP/TMP 环境变量 + EXE 硬链接做单变量隔离，不碰用户真实配置。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, "dist", "CXPurePlayer-v1.2.2-win-x64.exe")

BASE = tempfile.mkdtemp(prefix="cxp_v122_verify_", dir=ROOT)
try:
    exe_link = os.path.join(BASE, "CXPurePlayer-test.exe")
    try:
        os.link(EXE, exe_link)
    except OSError:
        shutil.copy2(EXE, exe_link)

    for label, diag_value in (("diag_false", "false"), ("diag_true", "true")):
        sandbox = os.path.join(BASE, label)
        os.makedirs(sandbox)
        own_temp = os.path.join(sandbox, "TEMP")
        own_app = os.path.join(sandbox, "app_dir")
        os.makedirs(own_temp)
        os.makedirs(own_app)
        shutil.copy2(exe_link, os.path.join(own_app, "CXPurePlayer-v1.2.2-win-x64.exe"))
        ini = os.path.join(own_app, "settings.ini")
        with open(ini, "w", encoding="utf-8", newline="") as f:
            f.write("[General]\ndiagnostics_enabled=%s\ntheme=stellar\n" % diag_value)

        env = os.environ.copy()
        env["TEMP"] = own_temp
        env["TMP"] = own_temp
        env["TMPDIR"] = own_temp
        exe = os.path.join(own_app, "CXPurePlayer-v1.2.2-win-x64.exe")
        p = subprocess.Popen([exe], env=env)
        time.sleep(7)
        alive = p.poll() is None
        p.terminate()
        try:
            p.wait(timeout=8)
        except Exception:
            p.kill()
        time.sleep(0.5)

        cache_root = os.path.join(own_temp, "CXPurePlayer")
        temp_direct = [n for n in os.listdir(own_temp)
                       if n.startswith(("cxp_", "_MEI")) or n == "CXPurePlayer"]
        cache_items = os.listdir(cache_root) if os.path.isdir(cache_root) else []
        mei = [n for n in cache_items if n.startswith("_MEI")]
        pngs = [n for n in cache_items if n.startswith("cxp_") and n.endswith(".png")]
        log_dir = os.path.join(own_app, "log")
        diag_logs = [n for n in os.listdir(log_dir) if "diagnose" in n] if os.path.isdir(log_dir) else []

        print(f"[{label}] alive={alive}")
        print(f"  TEMP 根条目: {temp_direct}")
        print(f"  专属目录: {cache_root} 存在={os.path.isdir(cache_root)}")
        print(f"    _MEI*: {mei}")
        print(f"    cxp_*.png: {pngs}")
        print(f"  diagnose 日志: {diag_logs}")
        assert alive, "EXE 未能持续运行"
        assert os.path.isdir(cache_root), "专属缓存目录未创建"
        assert pngs, "主题 PNG 未落在专属目录"
        assert mei, "_MEI* 未落在专属目录"
        assert temp_direct == ["CXPurePlayer"], f"TEMP 根仍有散落缓存: {temp_direct}"
        if diag_value == "false":
            assert not diag_logs, "diagnostics_enabled=false 仍生成 diagnose 日志"
        else:
            assert diag_logs, "diagnostics_enabled=true 未生成 diagnose 日志"
    print("ALL OK")
finally:
    shutil.rmtree(BASE, ignore_errors=True)
