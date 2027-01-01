"""v1.0.10 回归：播放列表统一停靠（普通窗口不再悬浮右侧）。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    app = QApplication.instance() or QApplication([])
    return app


def test_version_is_1010():
    assert APP_VERSION == "v1.2.3"
    assert APP_VERSION_TAG == "v1.2.3"


def test_normal_window_playlist_is_docked_not_floating():
    """普通窗口打开播放列表：停靠在主窗口右侧，不是浮动独立窗口。"""
    app = _app()
    from app.ui.main_window import MainWindow

    win = MainWindow()
    win.showNormal()
    app.processEvents()
    win._set_playlist_visible(True)
    app.processEvents()

    assert win.dock.isVisible()
    assert not win.dock.isFloating(), "普通窗口播放列表不应浮动"
    assert win.dock.width() == win.metrics.s(300)
    assert win.dock.x() >= 0 and win.dock.x() < win.width()
    win.close()


def test_docked_playlist_survives_maximize_and_restore():
    """普通窗口 ↔ 最大化切换后仍停靠、宽度 300。"""
    app = _app()
    from app.ui.main_window import MainWindow

    win = MainWindow()
    win.showNormal()
    app.processEvents()
    win._set_playlist_visible(True)
    app.processEvents()

    win.showMaximized()
    app.processEvents()
    assert not win.dock.isFloating()
    assert win.dock.isVisible()
    assert win.dock.width() == win.metrics.s(300)

    win.showNormal()
    app.processEvents()
    assert not win.dock.isFloating()
    assert win.dock.isVisible()
    assert win.dock.width() == win.metrics.s(300)
    win.close()


def test_fullscreen_roundtrip_keeps_playlist_visible_and_docked():
    """播放列表打开时进出全屏，退出后仍可见、停靠、宽度 300。"""
    app = _app()
    from app.ui.main_window import MainWindow

    win = MainWindow()
    win.showNormal()
    app.processEvents()
    win._set_playlist_visible(True)
    app.processEvents()

    win._toggle_fullscreen()
    app.processEvents()
    assert win._playlist_visible
    win._toggle_fullscreen()
    app.processEvents()

    assert win._playlist_visible
    assert win.dock.isVisible()
    assert not win.dock.isFloating()
    assert win.dock.width() == win.metrics.s(300)
    assert win.control.list_btn.isChecked()
    win.close()


def test_docked_playlist_close_button_resets_state():
    """停靠态点 X 关闭后状态复位，列表按钮一次即可重新显示。"""
    app = _app()
    from PySide6.QtWidgets import QAbstractButton
    from app.ui.main_window import MainWindow

    win = MainWindow()
    win.showNormal()
    app.processEvents()
    win._set_playlist_visible(True)
    app.processEvents()

    button = win.dock.findChild(QAbstractButton, "qt_dockwidget_closebutton")
    assert button is not None
    button.click()
    app.processEvents()
    assert not win.dock.isVisible()
    assert not win._playlist_visible
    assert not win.control.list_btn.isChecked()

    win._toggle_playlist_dock()
    app.processEvents()
    assert win.dock.isVisible()
    assert win._playlist_visible
    assert not win.dock.isFloating()
    win.close()
