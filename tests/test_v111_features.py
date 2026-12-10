"""v1.1.2 回归：视频打开刷新播放列表、IPTV 底部按钮移除、分组重命名。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from app.core.models import Channel
from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    return QApplication.instance() or QApplication([])


def _group_item(panel, name):
    for index in range(panel.tree.topLevelItemCount()):
        item = panel.tree.topLevelItem(index)
        if item.data(0, Qt.ItemDataRole.UserRole + 1) == name:
            return item
    return None


def test_version_is_111():
    assert APP_VERSION == "v1.1.2"
    assert APP_VERSION_TAG == "v1.1.2"


def test_iptv_panel_has_no_bottom_edit_delete_buttons():
    app = _app()
    from app.core.settings import AppSettings
    from app.core.ui_scale import Metrics
    from app.ui.iptv_panel import IptvPanel

    panel = IptvPanel(Metrics(AppSettings()))
    texts = [button.text() for button in panel.findChildren(QPushButton)]
    assert "编辑" not in texts
    assert "删除" not in texts
    panel.close()


def test_opening_video_after_m3u_refreshes_playlist_to_sibling_videos():
    import tempfile
    app = _app()
    from app.ui.main_window import MainWindow

    with tempfile.TemporaryDirectory() as tmp:
        video_a = os.path.join(tmp, "a.mp4")
        video_b = os.path.join(tmp, "b.mkv")
        with open(video_a, "wb"):
            pass
        with open(video_b, "wb"):
            pass
        with open(os.path.join(tmp, "skip.txt"), "w", encoding="utf-8") as fh:
            fh.write("not a video")
        m3u = os.path.join(tmp, "channels.m3u8")
        with open(m3u, "w", encoding="utf-8") as fh:
            fh.write("#EXTM3U\n")
            fh.write("#EXTINF:-1,CCTV1\nhttp://example.com/1.ts\n")

        win = MainWindow()
        win.showNormal()
        app.processEvents()
        played_channels = []
        played_paths = []
        win._play_channel = lambda channel: played_channels.append(channel)
        win._play_path = lambda path: played_paths.append(path)

        win._open_paths([m3u], play=True)
        app.processEvents()
        assert [item.name for item in win.playlist_panel._items] == ["CCTV1"]

        win._open_paths([video_b], play=True)
        app.processEvents()
        names = [item.name for item in win.playlist_panel._items]
        assert names == ["a.mp4", "b.mkv"], \
            f"打开视频后应刷新为同目录视频列表，实际为 {names}"
        assert played_paths == [video_b]
        assert played_channels and played_channels[0].name == "CCTV1"
        win.close()


def test_group_rename_updates_all_channels_and_rejects_duplicate(monkeypatch):
    app = _app()
    from app.core.settings import AppSettings
    from app.core.ui_scale import Metrics
    from app.ui.dialog_utils import TextInputDialog
    from app.ui.iptv_panel import IptvPanel

    panel = IptvPanel(Metrics(AppSettings()))
    channels = [
        Channel(name="A", url="http://example.com/a", group="G1"),
        Channel(name="B", url="http://example.com/b", group="G1"),
        Channel(name="C", url="http://example.com/c", group="G2"),
    ]
    changed = []
    panel.channelsChanged.connect(lambda items: changed.append(list(items)))
    panel.set_channels(channels)
    app.processEvents()

    monkeypatch.setattr(
        TextInputDialog, "get_text",
        classmethod(lambda cls, *args, **kwargs: ("G3", True)),
    )
    panel._on_edit_group(_group_item(panel, "G1"))
    app.processEvents()

    assert [channel.group for channel in channels] == ["G3", "G3", "G2"]
    assert changed, "分组修改后应发出 channelsChanged 以便持久化"
    assert _group_item(panel, "G3") is not None

    warnings = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args[-1])
    )
    monkeypatch.setattr(
        TextInputDialog, "get_text",
        classmethod(lambda cls, *args, **kwargs: ("G2", True)),
    )
    panel._on_edit_group(_group_item(panel, "G3"))
    app.processEvents()

    assert [channel.group for channel in channels] == ["G3", "G3", "G2"], \
        "重名分组不应修改任何频道"
    assert warnings and "已存在" in warnings[-1]
    panel.close()
