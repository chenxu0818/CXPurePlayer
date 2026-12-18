"""清理弹窗与版本一致性回归测试（v1.2.0 引入，v1.2.1 版本断言随基线更新）：

1. 版本号统一为当前基线（app/version、version_info、spec、README、workflow、test 断言）。
2. 设置界面「封装格式」+「关闭配置」同一行各占 50%，标签/控件同行（不改其它字段、不拆行）。
3. 清理模块：缓存/日志条目枚举、大小格式化、5MB 打开阈值、删除文件/目录。
4. 清理弹窗：不可拉伸、文件行有打开目录+打开目录+清理、目录行只有打开目录+清理。
5. i18n 三语新词条齐全且英文值唯一。
"""
from __future__ import annotations

import os
import tempfile

from app.version import APP_VERSION, APP_VERSION_TAG

EXPECTED = "v1.2.1"


def test_version_bumped():
    assert APP_VERSION == APP_VERSION_TAG == EXPECTED
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "build_tools", "windows", "version_info.txt"), encoding="utf-8") as f:
        vi = f.read()
    assert "v1.2.1" in vi and "v1.1.9" not in vi
    with open(os.path.join(root, "build_tools", "windows", "build_x64.spec"), encoding="utf-8") as f:
        spec = f.read()
    assert "name='CXPurePlayer-v1.2.1-win-x64'" in spec
    with open(os.path.join(root, ".github", "workflows", "release.yml"), encoding="utf-8") as f:
        wf = f.read()
    assert "default: 'v1.2.1'" in wf


def test_settings_container_and_close_same_row(app, metrics):
    """封装格式 + 关闭配置两列同行；其它成对字段仍是 pair，且标签/组件同行。"""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QFormLayout, QHBoxLayout, QLabel

    from app.core.i18n import init_i18n
    from app.core.settings import AppSettings
    from app.ui.settings_dialog import SettingsDialog

    original_lang = AppSettings().language
    s = AppSettings()
    s.language = "zh_CN"
    init_i18n("zh_CN")
    dlg = SettingsDialog(s, metrics)
    dlg.show()
    app.processEvents()

    form = dlg.layout().itemAt(0).layout()
    rows = []
    for r in range(form.rowCount()):
        span = form.itemAt(r, QFormLayout.ItemRole.SpanningRole)
        if span is None or not isinstance(span.layout(), QHBoxLayout):
            continue
        cells = []
        for ci in range(span.layout().count()):
            cell = span.layout().itemAt(ci).layout()
            w0 = cell.itemAt(0).widget()
            w1 = cell.itemAt(1).widget()
            assert isinstance(w0, QLabel)
            p0 = w0.mapTo(dlg, QPoint(0, 0))
            p1 = w1.mapTo(dlg, QPoint(0, 0))
            cells.append((
                w0.text(),
                abs((p0.y() + w0.height() / 2) - (p1.y() + w1.height() / 2)),
            ))
        rows.append(cells)

    labels = [[c[0] for c in row] for row in rows]
    assert ["封装格式", "关闭配置"] in labels, labels
    # 所有标签/组件中心 Y 差 <= 1（同一行，硬规则）
    for row in rows:
        for text, delta in row:
            assert delta <= 1, (text, delta)
    dlg.close()
    init_i18n(original_lang)


def test_cleanup_entries_and_size():
    from app.core.cleanup import cache_entries, log_entries, format_size

    ce = cache_entries()
    le = log_entries()
    # 缓存条目：本项目 cx 缓存 + 历史版本 _MEI 解压目录；不含 CXVideoCutter 的 cxvc*
    assert all(e.name.startswith(("cx", "_MEI")) for e in ce)
    assert all(not e.name.startswith(("cxvc", "cx-video-cutter")) for e in ce)
    assert all(e.name.lower().endswith(".log") for e in le)
    assert all(e.size >= 0 for e in ce + le)
    assert format_size(0) == "0 B"
    assert format_size(1024) == "1.0 KB"
    assert format_size(1024 ** 2) == "1.0 MB"


def test_cleanup_open_limit_and_remove():
    from app.core.cleanup import (
        CleanupEntry, can_open_file, can_open_file as _c, remove_entry,
        parent_dir, OPEN_FILE_LIMIT,
    )

    with tempfile.TemporaryDirectory() as td:
        f = os.path.join(td, "small.log")
        with open(f, "wb") as fh:
            fh.write(b"x" * 10)
        entry = CleanupEntry("small.log", f, False, 10)
        assert can_open_file(entry)
        assert parent_dir(entry) == td
        big = CleanupEntry("big.log", f, False, OPEN_FILE_LIMIT + 1)
        assert not can_open_file(big)
        d = os.path.join(td, "adir")
        os.makedirs(os.path.join(d, "sub"))
        with open(os.path.join(d, "sub", "a.txt"), "w") as fh:
            fh.write("a")
        remove_entry(CleanupEntry("adir", d, True, 1))
        assert not os.path.exists(d)
        remove_entry(entry)
        assert not os.path.exists(f)


def test_cleanup_dialog_fixed_size_and_buttons(app, metrics):
    """清理弹窗不可拉伸（minimumWidth==maximumWidth==width），按钮按文件/目录类型正确。"""
    from PySide6.QtWidgets import QPushButton, QLabel

    from app.core.i18n import init_i18n
    from app.ui.cleanup_dialog import CleanupDialog

    init_i18n("zh_CN")
    for kind in ("cache", "log"):
        dlg = CleanupDialog(kind, metrics)
        dlg.show()
        app.processEvents()
        assert dlg.minimumWidth() == dlg.maximumWidth() == dlg.width(), kind
        assert dlg.minimumHeight() == dlg.maximumHeight() == dlg.height(), kind
        # 操作列已改图标按钮：按 tooltip 判定，文字仅剩「关闭」。
        tips = [b.toolTip() for b in dlg.findChildren(QPushButton)]
        texts = [b.text() for b in dlg.findChildren(QPushButton)]
        assert "清理" in tips and "打开目录" in tips, tips
        assert "关闭" in texts, texts
        dlg.close()


def test_i18n_cleanup_keys_unique():
    from app.core.i18n import TRANSLATIONS

    keys = ["缓存清理", "日志清理", "缓存目录", "日志目录", "共", "项",
            "暂无缓存", "暂无日志", "目录", "文件", "清理",
            "文件过大不能打开", "确认清理", "名称", "大小", "日期", "操作"]
    # en 字典必须含全部键且英文值唯一（防短词反查撞车）。
    en = TRANSLATIONS["en"]
    for k in keys:
        assert k in en, ("en", k)
        assert [x for x, v in en.items() if v == en[k]] == [k], k
    # zh_CN/zh_TW 中列头键用 tr 校验：cn 回退源文本、tw 有繁体译文。
    from app.core.i18n import init_i18n, tr
    init_i18n("zh_CN")
    assert tr("名称") == "名称" and tr("日期") == "日期"
    init_i18n("zh_TW")
    assert tr("名称") == "名稱" and tr("日期") == "日期"


def test_cleanup_dialog_open_and_clean_actions(app, metrics, monkeypatch):
    """大文件拒绝打开、普通文件走记事本、打开目录定位父目录、清理需确认并刷新。"""
    import tempfile
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    from app.core import cleanup as core
    from app.core.cleanup import CleanupEntry, OPEN_FILE_LIMIT
    from app.ui import cleanup_dialog as ui

    captured = {"info": [], "opened": [], "urls": [], "ask": []}
    monkeypatch.setattr(ui.QMessageBox, "information",
                        lambda parent, title, text: captured["info"].append(text))
    monkeypatch.setattr(ui.QMessageBox, "question",
                        lambda parent, title, text: (captured["ask"].append(text)
                                                     or ui.QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(ui.subprocess, "Popen",
                        lambda cmd: captured["opened"].append(cmd))
    monkeypatch.setattr(QDesktopServices, "openUrl",
                        lambda url: captured["urls"].append(url))

    from app.core.i18n import init_i18n
    init_i18n("zh_CN")
    dlg = ui.CleanupDialog("cache", metrics)
    dlg.show()
    app.processEvents()

    with tempfile.TemporaryDirectory() as td:
        big = os.path.join(td, "big.log")
        with open(big, "wb") as f:
            f.write(b"x")
        big_entry = CleanupEntry("big.log", big, False, OPEN_FILE_LIMIT + 1)
        dlg._on_open_file(big_entry)
        assert captured["info"] and "无法用记事本打开" in captured["info"][-1]
        assert not captured["opened"], "大文件不应打开"

        small = os.path.join(td, "small.log")
        with open(small, "wb") as f:
            f.write(b"x")
        small_entry = CleanupEntry("small.log", small, False, 2)
        dlg._on_open_file(small_entry)
        assert captured["opened"] and captured["opened"][-1][0] == "notepad"

        dlg._on_open_dir(small_entry)
        assert captured["urls"][-1] == QUrl.fromLocalFile(td)

        # 清理：确认后删除文件
        dlg._on_clean(small_entry)
        assert captured["ask"] and "small.log" in captured["ask"][-1]
        assert not os.path.exists(small)
    dlg.close()
