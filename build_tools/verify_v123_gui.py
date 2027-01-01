"""v1.2.3 真实窗口冒烟验证（非 offscreen）：
- 主窗口真实显示 + 样例视频播放；
- 外挂字幕 / 外挂音轨获取 mpv 真实 track id；
- 真实播放器截图输出 png/jpg/webp/bmp 四种格式（可被 QImage 打开）；
- 设置弹窗截图格式下拉框、缩略图弹窗默认后缀跟随设置；
- 缓存清理弹窗固定尺寸与按钮；各弹窗截图保存供人工核验；
- 退出清理链 _finalize_exit 走完整流程。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "windows"

SANDBOX = tempfile.mkdtemp(prefix="cxp_v123_gui_", dir=os.path.join(ROOT, "build_tools"))
SHOTS = os.path.join(ROOT, "build_tools")

# 隔离用户配置：在导入 logger / UI 之前重定向 user_data_root / app_root。
import app.core.settings as settings_mod  # noqa: E402

settings_mod.user_data_root = lambda: SANDBOX
settings_mod.app_root = lambda: SANDBOX

from PySide6.QtCore import QUrl  # noqa: E402
from PySide6.QtGui import QDesktopServices, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from app.core.i18n import init_i18n  # noqa: E402
from app.core.logger import init_loggers  # noqa: E402
from app.core.screenshot import single_snapshot  # noqa: E402
from app.core.settings import AppSettings  # noqa: E402
from app.core.ui_scale import Metrics, configure_high_dpi  # noqa: E402
from app.ui.cleanup_dialog import CleanupDialog  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.screenshot_dialogs import ContinuousDialog, ThumbnailDialog  # noqa: E402
from app.ui.settings_dialog import SettingsDialog  # noqa: E402

VIDEO = (
    "D:/chmorn/CCTV8.Live.in.This.Moment.2026.HDTV.1080i.H264.MP2.2.0-chmorn/"
    "CCTV8.Live.in.This.Moment.2026.E01.HDTV.1080i.H264.MP2.2.0-chmorn.ts"
)
FFMPEG = r"C:\ProgramData\chocolatey\bin\ffmpeg.EXE"

results: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((bool(ok), name, detail))
    print(("PASS" if ok else "FAIL") + " | " + name + ((" | " + detail) if detail else ""), flush=True)


def pump(app: QApplication, ms: int = 200) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def grab(widget, name: str) -> str:
    path = os.path.join(SHOTS, name)
    widget.grab().save(path)
    check(f"截图保存 {name}", os.path.isfile(path) and os.path.getsize(path) > 0,
          f"{os.path.getsize(path)} bytes")
    return path


def main() -> int:
    configure_high_dpi()
    app = QApplication.instance() or QApplication(sys.argv)
    init_loggers()
    init_i18n("zh_CN")
    settings = AppSettings()
    settings.remember_position = False
    settings.record_dir = SANDBOX
    settings.save() if hasattr(settings, "save") else None

    win = MainWindow()
    win.settings.remember_position = False
    win.show()
    win.player_widget.show()
    pump(app, 1200)
    check("主窗口可见", win.isVisible())
    grab(win, "v123_win_main.png")

    # ---- 真实视频播放 ----
    check("样例视频存在", os.path.isfile(VIDEO), VIDEO)
    win._play_path(VIDEO)
    deadline = time.time() + 10
    pos = 0.0
    while time.time() < deadline:
        pump(app, 100)
        pos = float(win.player.property("time-pos", 0) or 0)
        if pos > 0.3:
            break
    check("真实播放推进", pos > 0.3, f"time-pos={pos:.2f}")
    pump(app, 600)

    # ---- 外挂字幕：mpv 真实 track id ----
    srt_path = os.path.join(SANDBOX, "ext_test.srt")
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("1\n00:00:00,000 --> 00:00:09,000\nCXPurePlayer v1.2.3 外挂字幕校验\n")
    win.player.add_external_subtitle(srt_path)
    pump(app, 500)
    ext_subs = win.player._external_sub
    sub_ok = bool(ext_subs)
    detail = ""
    if sub_ok:
        info = ext_subs[-1]
        listing = win.player.property("track-list", []) or []
        matched = [
            t for t in listing
            if str(t.get("type")) == "sub" and int(t.get("id", 0) or 0) == info.index
            and bool(t.get("external"))
        ]
        sub_ok = bool(matched) and info.index in win.player._track_ids("sub")
        detail = f"track id={info.index}, matched={len(matched)}"
        if matched:
            detail += f", filename={matched[0].get('external-filename', '')}"
    check("外挂字幕真实 track id 与 external 标记", sub_ok, detail)

    # ---- 外挂音轨：ffmpeg 生成 wav -> mpv audio-add 真实 track id ----
    wav_path = os.path.join(SANDBOX, "ext_audio.wav")
    if os.path.isfile(FFMPEG):
        subprocess.run(
            [FFMPEG, "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
             "-ar", "44100", "-ac", "2", wav_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
    if os.path.isfile(wav_path) and win.player._available:
        before_ids = win.player._track_ids("audio")
        win.player.add_external_audio(wav_path)
        pump(app, 800)
        ext_audio = win.player._external_audio
        ok = bool(ext_audio)
        dt = ""
        if ok:
            info = ext_audio[-1]
            after_ids = win.player._track_ids("audio")
            ok = info.index in (after_ids or set()) and info.index not in (before_ids or set())
            dt = f"track id={info.index}, before={sorted(before_ids or [])}, after={sorted(after_ids or [])}"
        check("外挂音轨真实 track id", ok, dt)
    else:
        check("外挂音轨真实 track id", False, "ffmpeg 或 mpv 不可用，无法生成测试音轨")

    # ---- 真实截图四格式 ----
    shot_fmt_ok = True
    detail_list = []
    for fmt in ("png", "jpg", "webp", "bmp"):
        out = os.path.join(SANDBOX, f"real_shot_{fmt}.{fmt}")
        actual = single_snapshot(win.player, out, True, fmt)
        pump(app, 300)
        img = QImage(actual) if actual and os.path.isfile(actual) else QImage()
        size = os.path.getsize(actual) if actual and os.path.isfile(actual) else 0
        good = bool(actual) and size > 0 and not img.isNull()
        shot_fmt_ok = shot_fmt_ok and good
        detail_list.append(
            f"{fmt}:path={os.path.basename(actual) if actual else ''},size={size},"
            f"img={img.width()}x{img.height()}"
        )
    check("真实截图 png/jpg/webp/bmp 全部可读", shot_fmt_ok, "; ".join(detail_list))

    # ---- 设置弹窗 ----
    settings.screenshot_format = "webp"
    dlg_settings = SettingsDialog(settings, win.metrics)
    dlg_settings.show()
    pump(app, 300)
    items = [dlg_settings.screenshot_format.itemText(i)
             for i in range(dlg_settings.screenshot_format.count())]
    check("设置弹窗截图格式下拉项", items == ["png", "jpg", "webp", "bmp"], str(items))
    check("设置弹窗读取截图格式", dlg_settings.screenshot_format.currentText() == "webp",
          dlg_settings.screenshot_format.currentText())
    grab(dlg_settings, "v123_settings.png")
    dlg_settings.close()

    # ---- 缩略图 / 连续截图弹窗默认后缀跟随设置 ----
    thumb = ThumbnailDialog(win.metrics, win.player, win, fmt="webp")
    thumb.show()
    pump(app, 300)
    check("缩略图默认后缀跟随设置", thumb.output_edit.text().endswith("_thumbnail.webp"),
          thumb.output_edit.text())
    grab(thumb, "v123_thumbnail.png")
    thumb.close()
    cont = ContinuousDialog(win.metrics, win.player, win, fmt="webp")
    check("连续截图格式跟随设置", cont._fmt == "webp", cont._fmt)
    cont.close()

    # ---- 清理弹窗 ----
    cache_dlg = CleanupDialog("cache", win.metrics)
    cache_dlg.show()
    pump(app, 300)
    check("清理弹窗固定尺寸",
          cache_dlg.minimumWidth() == cache_dlg.maximumWidth() == cache_dlg.width()
          and cache_dlg.minimumHeight() == cache_dlg.maximumHeight() == cache_dlg.height(),
          f"{cache_dlg.width()}x{cache_dlg.height()}")
    tips = [b.toolTip() for b in cache_dlg.findChildren(QPushButton)]
    texts = [b.text() for b in cache_dlg.findChildren(QPushButton)]
    check("清理弹窗按钮齐全", "清理" in tips and "打开目录" in tips and "关闭" in texts,
          f"tips={tips}, texts={texts}")
    grab(cache_dlg, "v123_cleanup.png")
    cache_dlg.close()

    # ---- 退出清理链 ----
    win._finalize_exit()
    check("退出清理标记", getattr(win, "_exit_finalized", False) is True)
    win.close()
    pump(app, 500)

    failed = [r for r in results if not r[0]]
    print(f"SUMMARY total={len(results)} failed={len(failed)}", flush=True)
    return 0 if not failed else 1


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        print("ERROR:", exc, flush=True)
        code = 2
    finally:
        try:
            shutil.rmtree(SANDBOX, ignore_errors=True)
        except Exception:
            pass
    sys.exit(code)
