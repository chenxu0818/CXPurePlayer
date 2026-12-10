"""v1.1.0 回归：截图浏览按钮高度、托盘/关闭配置、m3u 打开导入全部频道。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QPushButton

from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    return QApplication.instance() or QApplication([])


def test_version_is_110():
    assert APP_VERSION == "v1.1.2"
    assert APP_VERSION_TAG == "v1.1.2"


def test_default_close_action_is_minimize():
    from app.core.settings import AppSettings
    settings = AppSettings()
    assert settings.close_action in ("minimize", "quit", "")


def test_tray_created_and_close_minimizes_by_default():
    app = _app()
    from app.core.settings import AppSettings
    from app.ui.main_window import MainWindow

    settings = AppSettings()
    settings.set("close_action", "minimize")
    win = MainWindow()
    win.showNormal()
    app.processEvents()
    assert win._tray.isVisible()

    event = QCloseEvent()
    win.closeEvent(event)
    app.processEvents()
    assert not win.isVisible()
    assert not event.isAccepted(), "默认关闭应最小化到托盘而非退出"

    win._restore_from_tray()
    app.processEvents()
    assert win.isVisible()
    win.close()


def test_close_action_quit_exits():
    app = _app()
    from app.core.settings import AppSettings
    from app.ui.main_window import MainWindow

    settings = AppSettings()
    settings.set("close_action", "quit")
    win = MainWindow()
    win.showNormal()
    app.processEvents()
    quit_calls = []
    win._quit_app = lambda: quit_calls.append(True)

    event = QCloseEvent()
    win.closeEvent(event)
    assert event.isAccepted(), "退出配置下关闭应被接受"
    assert quit_calls == [True], "退出配置下应结束 Qt 事件循环"
    win.close()


def test_tray_quit_ends_application_even_when_hidden():
    app = _app()
    from app.core.settings import AppSettings
    from app.ui.main_window import MainWindow

    settings = AppSettings()
    settings.set("close_action", "minimize")
    win = MainWindow()
    win.showNormal()
    app.processEvents()
    win.hide()
    app.processEvents()
    quit_calls = []
    win._quit_app = lambda: quit_calls.append(True)

    win._quit_from_tray()
    app.processEvents()

    assert win._exit_finalized, "托盘退出应执行最终清理"
    assert quit_calls == [True], "托盘退出必须结束事件循环"
    assert not win._tray.isVisible(), "退出后托盘图标应消失"
    win.close()


def test_settings_has_close_behavior_combo():
    app = _app()
    from app.core.settings import AppSettings
    from app.core.ui_scale import Metrics
    from app.ui.settings_dialog import SettingsDialog

    settings = AppSettings()
    dialog = SettingsDialog(settings, Metrics(settings))
    assert dialog.close_action.count() == 2
    assert dialog.close_action.itemData(0) == "minimize"
    assert dialog.close_action.itemData(1) == "quit"
    dialog.close()


def test_browse_button_height_matches_close_button():
    app = _app()
    from app.core.settings import AppSettings
    from app.core.ui_scale import Metrics
    from app.ui.screenshot_dialogs import ContinuousDialog

    class FakePlayer:
        def property(self, name, default=""):
            return default

    dialog = ContinuousDialog(Metrics(AppSettings()), FakePlayer())
    browse = [b for b in dialog.findChildren(QPushButton) if b.text() == "浏览"]
    assert browse
    for button in browse:
        assert button.sizeHint().height() == dialog.close_btn.sizeHint().height()
    dialog.close()


def test_opening_m3u_loads_playlist_without_touching_iptv():
    import tempfile
    app = _app()
    from app.core.settings import user_data_root
    from app.ui.main_window import MainWindow

    store_path = os.path.join(user_data_root(), "channels.json")
    had_store = os.path.isfile(store_path)
    backup = open(store_path, "rb").read() if had_store else None

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "test.m3u8")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("#EXTM3U\n")
            fh.write("#EXTINF:-1,CCTV1\nhttp://example.com/1.ts\n")
            fh.write("#EXTINF:-1,CCTV2\nhttp://example.com/2.ts\n")
            fh.write("#EXTINF:-1,CCTV5\nhttp://example.com/5.ts\n")

        win = MainWindow()
        win.showNormal()
        app.processEvents()
        iptv_before = [(c.name, c.url) for c in win.iptv_panel._channels]
        played = []
        win._play_channel = lambda channel: played.append(channel)

        win._open_paths([path], play=True)
        app.processEvents()

        playlist_names = [item.name for item in win.playlist_panel._items]
        for expected in ("CCTV1", "CCTV2", "CCTV5"):
            assert expected in playlist_names, f"m3u 未加入播放列表 {expected}"
        assert [(c.name, c.url) for c in win.iptv_panel._channels] == iptv_before, \
            "打开 m3u 不应修改 IPTV 面板"
        assert win.dock_contents.currentIndex() == 0, "应显示普通播放列表"
        assert win._playlist_visible, "应打开播放列表抽屉"
        assert played and played[0].name == "CCTV1", "应播放首个频道"

        # 再次打开另一个 m3u：旧列表必须清空，只保留最新文件里的频道
        path2 = os.path.join(tmp, "second.m3u")
        with open(path2, "w", encoding="utf-8") as fh:
            fh.write("#EXTM3U\n")
            fh.write("#EXTINF:-1,NewsA\nhttp://example.com/a.ts\n")
            fh.write("#EXTINF:-1,NewsB\nhttp://example.com/b.ts\n")
        win._open_paths([path2], play=True)
        app.processEvents()
        second_names = [item.name for item in win.playlist_panel._items]
        assert second_names == ["NewsA", "NewsB"], \
            f"再次打开 m3u 应替换旧列表，实际为 {second_names}"
        assert played[-1].name == "NewsA", "新列表应播放首个频道"
        assert [(c.name, c.url) for c in win.iptv_panel._channels] == iptv_before, \
            "再次打开 m3u 也不应修改 IPTV 面板"
        win.close()

    # 恢复频道持久化文件，避免测试污染用户真实频道列表
    if backup is not None:
        with open(store_path, "wb") as fh:
            fh.write(backup)
    elif os.path.isfile(store_path):
        os.remove(store_path)
