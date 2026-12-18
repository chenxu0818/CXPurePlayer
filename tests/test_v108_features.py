"""v1.0.8 回归：属性弹窗固定尺寸、菜单精简与在线更新。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core.i18n import TRANSLATIONS, init_i18n, tr
from app.core.update_checker import version_tuple, windows_asset
from app.version import APP_VERSION, APP_VERSION_TAG


NEW_I18N_KEYS = [
    "录制任务", "频道面板", "更新", "当前版本", "GitHub 地址", "检查更新",
    "正在检查更新", "已是最新版本", "发现新版本", "发现新版本下载询问",
    "未找到安装包", "正在下载更新", "正在下载更新百分比", "更新已下载",
    "打开新版本", "打开新版本询问", "下载失败", "检查更新失败", "证书验证失败",
]


def test_version_is_108():
    # v1.0.9 起版本号单调前移；本测试文件保留历史用例名。
    assert APP_VERSION == "v1.2.0"
    assert APP_VERSION_TAG == "v1.2.0"


def test_new_i18n_keys_complete():
    for code in ("zh_CN", "zh_TW", "en"):
        for key in NEW_I18N_KEYS:
            assert key in TRANSLATIONS[code], f"{code} 缺少 {key!r}"
            assert TRANSLATIONS[code][key].strip(), f"{code}.{key} 译文为空"


def test_update_texts_follow_language():
    init_i18n("zh_CN")
    assert tr("更新") == "更新"
    init_i18n("zh_TW")
    assert tr("更新") == "更新"
    assert tr("频道面板") == "頻道面板"
    init_i18n("en")
    assert tr("更新") == "Update"
    assert tr("频道面板") == "Channel Panel"
    assert tr("发现新版本下载询问").format(version="v9.9.9") == (
        "Version v9.9.9 was found. Download it now?"
    )
    init_i18n("zh_CN")


def test_version_tuple_compare():
    assert version_tuple("v1.0.8") == (1, 0, 8)
    assert version_tuple("v1.0.10") > version_tuple("v1.0.8")
    assert version_tuple("v2.0.0") > version_tuple("v1.9.9")
    assert version_tuple("") == (0,)


def test_windows_asset_pick():
    data = {"assets": [
        {"name": "source.tar.gz", "browser_download_url": "https://x/source.tar.gz"},
        {"name": "CXPurePlayer-v1.0.8-win-x64.exe", "browser_download_url": "https://x/app.exe"},
    ]}
    url, name = windows_asset(data)
    assert url == "https://x/app.exe"
    assert name == "CXPurePlayer-v1.0.8-win-x64.exe"
    assert windows_asset({"assets": []}) == ("", "")


def test_update_dialog_content_and_feedback():
    """点击帮助→更新应弹出含版本号 / GitHub 地址 / 检查更新按钮的弹窗。"""
    import sys
    from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton

    from app.core import ui_scale
    from app.core.settings import AppSettings
    from app.core.theme import apply_theme
    from app.ui.main_window import MainWindow
    from app.ui.update_dialog import REPO_URL, UpdateDialog

    app = QApplication.instance() or QApplication(sys.argv)
    ui_scale.configure_high_dpi()
    settings = AppSettings()
    init_i18n(settings.language)
    metrics = ui_scale.Metrics(settings)
    apply_theme(app, settings.theme, metrics)
    metrics.apply_font(app)
    window = MainWindow()

    # 菜单点击：弹窗应被 exec() 打开，而不是直接发起网络检查。
    opened = []
    original_exec = UpdateDialog.exec
    UpdateDialog.exec = lambda self: opened.append(self)
    try:
        action = next(
            a for top in window._menubar.actions() if top.menu()
            for a in top.menu().actions() if a.text() == tr("更新")
        )
        action.trigger()
    finally:
        UpdateDialog.exec = original_exec
    assert len(opened) == 1
    dialog = opened[0]

    labels = [label.text() for label in dialog.findChildren(QLabel)]
    assert dialog.windowTitle() == tr("更新")
    assert tr("当前版本") in labels
    assert APP_VERSION in labels
    assert REPO_URL in [edit.text() for edit in dialog.findChildren(QLineEdit)]
    buttons = [button.text() for button in dialog.findChildren(QPushButton)]
    assert tr("检查更新") in buttons
    assert tr("关闭") in buttons

    # 版本值居左并与地址框左边缘对齐；地址框收窄且与标签同行。
    dialog.show()
    app.processEvents()
    version_value = next(l for l in dialog.findChildren(QLabel)
                         if l.text() == APP_VERSION)
    repo_edit = next(e for e in dialog.findChildren(QLineEdit))
    assert version_value.x() == repo_edit.x()
    assert repo_edit.width() == metrics.s(266)
    assert dialog.width() == metrics.s(400)
    assert dialog.height() == metrics.s(180)
    assert dialog.minimumWidth() == dialog.maximumWidth()
    assert dialog.minimumHeight() == dialog.maximumHeight()
    dialog.close()

    # 检查结果写在弹窗状态区，不依赖会被覆盖的状态栏 toast。
    dialog._on_result("success", tr("已是最新版本"))
    assert dialog.status.text() == tr("已是最新版本")

    # 三语切换后标题 / 字段 / 按钮全部跟随语言。
    for code, version_text, repo_text, check_text in (
        ("zh_TW", "目前版本", "GitHub 位址", "檢查更新"),
        ("en", "Current version", "GitHub URL", "Check for updates"),
    ):
        init_i18n(code)
        other = UpdateDialog(metrics, window)
        texts = [label.text() for label in other.findChildren(QLabel)]
        assert other.windowTitle() == tr("更新")
        assert version_text in texts and repo_text in texts
        assert check_text in [b.text() for b in other.findChildren(QPushButton)]
    init_i18n(settings.language)


def test_menu_structure_and_properties_dialog():
    import sys
    from PySide6.QtWidgets import QApplication

    from app.core import ui_scale
    from app.core.settings import AppSettings
    from app.core.theme import apply_theme
    from app.ui.main_window import MainWindow
    from app.ui.properties_dialog import PropertiesDialog

    app = QApplication.instance() or QApplication(sys.argv)
    ui_scale.configure_high_dpi()
    settings = AppSettings()
    init_i18n(settings.language)
    metrics = ui_scale.Metrics(settings)
    apply_theme(app, settings.theme, metrics)
    metrics.apply_font(app)
    window = MainWindow()

    def top_menu(title_source: str):
        for top in window._menubar.actions():
            if tr(title_source) == top.text() or title_source in top.text():
                return top.menu()
        raise AssertionError(f"missing top menu {title_source!r}")

    file_menu = top_menu("文件(&F)")
    file_texts = [a.text() for a in file_menu.actions() if not a.isSeparator()]
    assert tr("导入频道列表") not in file_texts
    assert tr("导出频道列表") not in file_texts

    iptv_menu = top_menu("IPTV")
    iptv_texts = [a.text() for a in iptv_menu.actions() if not a.isSeparator()]
    assert iptv_texts == [
        tr("打开 IPTV URL"),
        tr("导入频道列表"),
        tr("导出频道列表"),
        tr("录制任务"),
        tr("频道面板"),
    ], iptv_texts

    help_menu = top_menu("帮助(&H)")
    help_texts = [a.text() for a in help_menu.actions() if not a.isSeparator()]
    # v1.1.4 起帮助菜单加入「诊断日志」，历史用例期望值需同步。
    assert help_texts == [tr("更新"), tr("诊断日志"), tr("关于")], help_texts

    dialog = PropertiesDialog(metrics, lambda: None, lambda: None, window)
    assert dialog.width() == metrics.s(480)
    assert dialog.height() == metrics.s(600)
    assert dialog.minimumWidth() == dialog.maximumWidth()
    assert dialog.minimumHeight() == dialog.maximumHeight()
