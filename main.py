"""CXPurePlayer 入口：高 DPI 配置、全局外观、主窗口。"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication

from app.core import ui_scale
from app.core.i18n import init_i18n
from app.core.logger import log_info
from app.core.diagnostics import diag_header, set_enabled as set_diagnostics_enabled
from app.core.qt_translator import install_qt_translator
from app.core.settings import AppSettings
from app.ui.widget_utils import app_icon, set_window_icon
from app.version import APP_DISPLAY, APP_VERSION


class SilentApplication(QApplication):
    """全局静音的 QApplication。

    v1.1.7：Windows 系统提示音（弹窗「叮」声）的两条来源——原生对话框的
    MB_ICON* 与 QApplication.beep()——前者由 AA_DontUseNativeDialogs 堵住，
    本类覆盖 beep() 堵住后者。beep 是 Qt 虚函数，覆盖后 Qt 内部经虚表发起的
    提示音请求同样会被静音，不再落到 Windows 的 MessageBeep。
    """

    def beep(self) -> None:  # noqa: D401 - 覆盖虚函数以静音，故意不做任何事
        return None


def configure_application_attributes() -> None:
    """在创建 QApplication 之前设置全局 Qt 属性。

    必须在 QApplication 构造前调用，否则原生对话框属性不生效。
    """
    # macOS 默认把 QMenuBar 放到屏幕顶部；不提前声明，无边框窗口内的
    # 菜单栏会被 Qt 当作原生菜单隐藏。
    QCoreApplication.setAttribute(
        Qt.ApplicationAttribute.AA_DontUseNativeMenuBar, True
    )
    # v1.1.7：Windows 上 QMessageBox 默认使用系统原生弹窗，带 MB_ICON*
    # 标志时会触发 Windows 系统提示音。禁用原生对话框后所有 QMessageBox
    # 改为 Qt 自绘，不再发出提示音。文件对话框此前已单独禁用原生，行为不变。
    QCoreApplication.setAttribute(
        Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True
    )


def main() -> int:
    ui_scale.configure_high_dpi()
    configure_application_attributes()
    app = SilentApplication(sys.argv)
    # 部分 Qt 内部路径直接调用实例方法而非虚表，额外覆盖实例属性兜底。
    app.beep = lambda: None
    app.setApplicationName("CXPurePlayer")
    app.setApplicationVersion(APP_VERSION)

    settings = AppSettings()
    # v1.1.9：诊断日志默认关闭，按用户配置决定是否写入。
    # 必须在任何 diag_* 打点（含启动末尾的 diag_header）之前应用。
    set_diagnostics_enabled(settings.diagnostics_enabled)
    init_i18n(settings.language)
    install_qt_translator(app, settings.language)
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    metrics = ui_scale.Metrics(settings)
    from app.core.theme import apply_theme
    apply_theme(app, settings.theme, metrics)
    metrics.apply_font(app)

    from app.ui.main_window import MainWindow

    window = MainWindow()
    set_window_icon(window)
    window.show()
    # 文件关联 / 右键「打开方式」：把命令行传入的文件路径交给主窗口播放。
    # 记录原始 argv 便于排查文件关联问题；过滤掉选项与非文件路径。
    log_info(f"[启动] 原始命令行 argv[1:] = {sys.argv[1:]!r}")
    launch_files = [
        arg for arg in sys.argv[1:]
        if not arg.startswith("-") and os.path.isfile(arg)
    ]
    if launch_files:
        # 内核在事件循环首轮才初始化，走入队逻辑等 readyChanged 后再播放。
        window.queue_launch_files(launch_files)
    else:
        log_info("[启动] 命令行未发现有效媒体文件（普通启动）")
    log_info(f"{APP_DISPLAY} {APP_VERSION} 启动")
    diag_header(APP_VERSION)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
