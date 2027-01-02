"""v1.2.4 真实窗口冒烟验证（非 offscreen）：
- 主窗口真实显示，标题版本为 v1.2.4；
- OSD 静音/帧率文案本地化、详情清空；
- 直播时间标签不拼接 LIVE；
- 录制弹窗频率切换固定尺寸按内容重算高度（custom 变高不截断，切回恢复）；
- 设置弹窗非法语言值不崩溃、不可写目录拦截（桩替换模态框）；
- IPTV 右键菜单删除只删被右键的频道；
- info_format 码率/帧率/压缩模式不再猜测；
- 真实视频播放 + 截图。所有弹窗截图保存供人工核验。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "windows"

SANDBOX = tempfile.mkdtemp(prefix="cxp_v124_gui_", dir=os.path.join(ROOT, "build_tools"))
SHOTS = os.path.join(ROOT, "build_tools")

import app.core.settings as settings_mod  # noqa: E402

settings_mod.user_data_root = lambda: SANDBOX
settings_mod.app_root = lambda: SANDBOX

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox  # noqa: E402

from app import version as version_mod  # noqa: E402
from app.core.i18n import init_i18n  # noqa: E402
from app.core.info_format import format_media_info  # noqa: E402
from app.core.logger import init_loggers  # noqa: E402
from app.core.models import Channel, MediaInfo, MediaState, StreamInfo  # noqa: E402
from app.core.settings import AppSettings  # noqa: E402
from app.core.ui_scale import configure_high_dpi  # noqa: E402
from app.ui.control_bar import format_time  # noqa: E402
from app.ui.iptv_panel import IptvPanel  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.osd_overlay import OsdOverlay  # noqa: E402
from app.ui.record_dialog import RecordDialog  # noqa: E402
from app.ui.settings_dialog import SettingsDialog  # noqa: E402

VIDEO = (
    "D:/chmorn/CCTV8.Live.in.This.Moment.2026.HDTV.1080i.H264.MP2.2.0-chmorn/"
    "CCTV8.Live.in.This.Moment.2026.E01.HDTV.1080i.H264.MP2.2.0-chmorn.ts"
)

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

    # ---- 主窗口 ----
    win = MainWindow()
    win.settings.remember_position = False
    win.show()
    win.player_widget.show()
    pump(app, 1000)
    check("主窗口可见", win.isVisible())
    from PySide6.QtWidgets import QLabel
    ver_label = win.findChild(QLabel, "versionText")
    check("侧栏版本标签为 v1.2.4", ver_label is not None and ver_label.text() == "v1.2.4",
          ver_label.text() if ver_label is not None else "None")
    check("主窗口标题", win.windowTitle() == "CXPurePlayer", win.windowTitle())
    grab(win, "v124_win_main.png")

    # ---- OSD ----
    osd = OsdOverlay(win.metrics)
    osd.resize(360, 260)
    osd.show()
    pump(app, 200)
    state = MediaState(muted=False, paused=False, live=True)
    osd.set_info(state, "CCTV8", {"fps": 25, "vcodec": "h264", "acodec": "mp2"})
    pump(app, 150)
    lines = [t for t, _ in osd._lines()]
    joined = " | ".join(lines)
    check("OSD 未静音文案为中文开启", any("音量" in t and "开启" in t for t in lines) and "ON" not in joined, joined)
    state.muted = True
    osd.set_info(state, "CCTV8", {"fps": 25, "vcodec": "h264", "acodec": "mp2"})
    pump(app, 150)
    lines = [t for t, _ in osd._lines()]
    joined = " | ".join(lines)
    check("OSD 静音文案为中文静音", any("音量" in t and "静音" in t for t in lines) and "ON" not in joined, joined)
    check("OSD 帧率文案为 帧/秒", any("帧率" in t and "帧/秒" in t for t in lines) and " fps" not in joined, joined)
    grab(osd, "v124_osd_zh.png")
    osd.set_info(state, "CCTV8", {})
    pump(app, 100)
    joined2 = " | ".join(t for t, _ in osd._lines())
    check("OSD 传空详情清空旧值", "25" not in joined2 and "h264" not in joined2, joined2)
    osd.close()

    # ---- 直播时间标签 ----
    win.control.set_time(12.0, 0.0, live=True)
    text = win.control.time_label.text()
    check("直播时间标签只显示直播标识", text == "● LIVE" and "/" not in text, text)

    # ---- 录制弹窗尺寸 ----
    channels = [Channel(name="测试频道", url="http://example.com/live.m3u8", group="测试组")]
    dlg = RecordDialog(settings, channels, win.metrics)
    dlg.show()
    pump(app, 300)
    h0 = dlg.height()
    w0 = dlg.width()
    check("录制弹窗初始尺寸固定", dlg.minimumHeight() == dlg.maximumHeight() == h0
          and dlg.minimumWidth() == dlg.maximumWidth() == w0, f"{w0}x{h0}")
    idx_custom = dlg.freq_combo.findData("custom")
    dlg.freq_combo.setCurrentIndex(idx_custom)
    pump(app, 300)
    h_custom = dlg.height()
    check("切 custom 高度增大", h_custom > h0, f"{h0} -> {h_custom}")
    check("切 custom 仍固定尺寸", dlg.minimumHeight() == dlg.maximumHeight() == h_custom
          and dlg.width() == w0, f"{dlg.width()}x{dlg.height()}")
    # 按钮底边在弹窗内且日历/日期区可见
    from PySide6.QtWidgets import QPushButton
    buttons = [b for b in dlg.findChildren(QPushButton) if b.isVisible()]
    max_bottom = max((b.mapTo(dlg, b.rect().bottomLeft()).y() for b in buttons), default=0)
    check("切 custom 按钮未被截断", max_bottom <= dlg.height(), f"bottom={max_bottom}, h={dlg.height()}")
    check("custom 日历可见", dlg.custom_widget.isVisible() and dlg.calendar.isVisible(),
          f"custom_widget={dlg.custom_widget.isVisible()}")
    grab(dlg, "v124_record_custom.png")
    dlg.freq_combo.setCurrentIndex(0)
    pump(app, 300)
    h_back = dlg.height()
    check("切回单次恢复高度", abs(h_back - h0) <= 2, f"{h_custom} -> {h_back} (orig {h0})")
    grab(dlg, "v124_record_once.png")
    dlg.close()

    # ---- 设置弹窗 ----
    settings.set("language", "xx_YY")
    check("非法语言值读取回退 zh_CN", settings.language == "zh_CN", settings.language)
    sd = SettingsDialog(settings, win.metrics)
    sd.show()
    pump(app, 300)
    check("非法语言值下设置弹窗可构造", sd.isVisible())
    grab(sd, "v124_settings.png")
    # 不可写目录拦截
    warns: list[str] = []
    orig_warning = QMessageBox.warning

    def fake_warning(parent, title, text, *args, **kwargs):
        warns.append(str(text))
        return QMessageBox.StandardButton.Ok

    QMessageBox.warning = staticmethod(fake_warning)
    try:
        sd.record_dir.setText(r"Z:\definitely\not\writable\path_xyz")
        sd._on_ok()
    finally:
        QMessageBox.warning = orig_warning
    check("设置不可写目录被拦截", bool(warns) and "不可写" in warns[0] and sd.isVisible(), str(warns))
    sd.close()

    # ---- IPTV 右键删除 ----
    panel = IptvPanel(win.metrics)
    chans = [
        Channel(name="A", url="http://e.com/a", group="G1"),
        Channel(name="B", url="http://e.com/b", group="G1"),
        Channel(name="C", url="http://e.com/c", group="G1"),
    ]
    panel.set_channels(chans)
    panel.show()
    pump(app, 200)
    panel.tree.setCurrentItem(panel.tree.topLevelItem(0).child(0))
    target = panel._channels[2]
    menu = panel._channel_context_menu(target)
    del_act = next(a for a in menu.actions() if a.text() == "删除")
    del_act.trigger()
    pump(app, 200)
    names = [c.name for c in panel._channels]
    check("右键删除只删被右键频道", names == ["A", "B"], str(names))
    panel.close()

    # ---- info_format ----
    info = MediaInfo(path="x.mkv", format_name="matroska")
    info.streams.append(StreamInfo(index=0, codec_type="video", codec_name="h264", width=1920,
                                   height=1080, r_frame_rate="25/1", pix_fmt="yuv420p"))
    info.streams.append(StreamInfo(index=1, codec_type="audio", codec_name="aac", channels=2,
                                   sample_rate="48000"))
    out = format_media_info(info)
    check("info_format 无码率模式时不写 Variable", "Overall bit rate mode" not in out and "Bit rate mode" not in out,
          out.replace("\n", " ; ")[:200])
    check("info_format 音频 Compression mode 为 Lossy", "Lossy" in out and "Compression mode" in out, "")
    check("info_format 音频 Format 不重复", out.count("AAC") <= 1, out)
    info2 = MediaInfo(path="y.flac", format_name="flac")
    info2.streams.append(StreamInfo(index=0, codec_type="audio", codec_name="flac", channels=2,
                                    sample_rate="44100"))
    out2 = format_media_info(info2)
    check("info_format flac 为 Lossless", "Lossless" in out2, "")

    # ---- 真实视频播放 ----
    if os.path.isfile(VIDEO):
        win._play_path(VIDEO)
        deadline = time.time() + 10
        pos = 0.0
        while time.time() < deadline:
            pump(app, 100)
            pos = float(win.player.property("time-pos", 0) or 0)
            if pos > 0.3:
                break
        check("真实播放推进", pos > 0.3, f"time-pos={pos:.2f}")
        pump(app, 500)
        grab(win, "v124_win_playing.png")
    else:
        check("样例视频存在", False, VIDEO)

    win._finalize_exit()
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
