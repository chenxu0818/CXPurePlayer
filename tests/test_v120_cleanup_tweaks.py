"""v1.2.0 清理弹窗三项修正回归：

1. 只有 .log/.txt 等纯文本文件才显示「打开文件」按钮；图片 / 音视频 / 二进制
   不显示（can_open_file 拒绝且 _make_row 不构造按钮）。
2. 每行高度固定：多条目与单条目时行高一致，条目少不撑高。
3. 缓存清理纳入历史版本 cx_* 残留（含 cx_v101_*）与历史 EXE 的 _MEI* 解压目录，
   排除 CXVideoCutter 的 cxvc*/cx-video-cutter-* 与无 libmpv 的 _MEI*，
   且只排除当前运行版本的 sys._MEIPASS；目录只显示本身。
"""
from __future__ import annotations

import os
import tempfile

from app.core import cleanup as core
from app.core.cleanup import (
    CleanupEntry, TEXT_EXTENSIONS, cache_entries, can_open_file,
    log_entries,
)


def test_can_open_file_only_text_under_limit():
    """纯文本且 <=5MB 才允许；图片 / 音视频 / 无扩展名一律拒绝。"""
    entry = lambda name, size: CleanupEntry(name, "x", False, size)
    assert can_open_file(entry("a.log", 10))
    assert can_open_file(entry("a.txt", 10))
    assert can_open_file(entry("a.MD", 10))
    assert not can_open_file(entry("a.png", 10))
    assert not can_open_file(entry("a.jpg", 10))
    assert not can_open_file(entry("a.mp4", 10))
    assert not can_open_file(entry("a", 10))  # 无扩展名
    assert not can_open_file(entry("big.log", core.OPEN_FILE_LIMIT + 1))
    assert not can_open_file(CleanupEntry("adir", "x", True, 1))
    assert ".log" in TEXT_EXTENSIONS and ".png" not in TEXT_EXTENSIONS


def test_cache_entries_only_scan_dedicated_dir(monkeypatch):
    """v1.2.3：只扫描 <TEMP>/CXPurePlayer 专属目录，不再扫描系统 TEMP 根。

    专属目录内的 cxp_* / cx_* 纳入；非本项目命名不纳入；TEMP 根下即使有
    cx* 命名的其它程序临时文件也必须忽略（避免误列/误删）。
    """
    with tempfile.TemporaryDirectory() as dedicated, \
            tempfile.TemporaryDirectory() as legacy_root:
        ours = ("cxp_starfield.png", "cx_v101_abcd", "cx_record_x")
        dirs = ("cx_v101_abcd",)
        for name in ours + ("other.txt", "cxvc-filmstrip"):
            p = os.path.join(dedicated, name)
            if name in dirs or name == "cxvc-filmstrip":
                os.makedirs(p)
                with open(os.path.join(p, "child.mp4"), "wb") as f:
                    f.write(b"x")
            else:
                with open(p, "wb") as f:
                    f.write(b"x")
        # TEMP 根下的 cx* 文件/目录属于其它程序，清理不得列出
        for name in ("cx_other_tool.tmp", "cx_thirdparty_dir"):
            p = os.path.join(legacy_root, name)
            if name.endswith("_dir"):
                os.makedirs(p)
            else:
                with open(p, "wb") as f:
                    f.write(b"x")
        monkeypatch.setattr(core, "cache_root", lambda: dedicated)
        # 即使 gettempdir 指向 TEMP 根（模拟系统 TEMP），也不应被扫描
        monkeypatch.setattr(tempfile, "gettempdir", lambda: legacy_root)
        assert not hasattr(core, "legacy_temp_root"), "TEMP 根兼容扫描接口应已移除"
        entries = cache_entries()
        names = [e.name for e in entries]
        assert "cxp_starfield.png" in names
        assert "cx_v101_abcd" in names
        assert "cx_record_x" in names
        assert "cxvc-filmstrip" not in names
        assert "other.txt" not in names
        assert "cx_other_tool.tmp" not in names
        assert "cx_thirdparty_dir" not in names
        # 目录只作为一条出现，子文件 child.mp4 不单独列出
        assert all(e.name != "child.mp4" for e in entries)


def test_entries_sorted_by_mtime_ascending(monkeypatch):
    """缓存与日志列表都按最后修改时间升序（最旧在前）。"""
    from app.core.cleanup import log_entries

    with tempfile.TemporaryDirectory() as td:
        # 缓存文件：故意按与 mtime 相反的顺序创建，名称也和 mtime 顺序相反
        for name, mtime in (("cxp_new.log", 3000), ("cxp_old.log", 1000), ("cxp_mid.log", 2000)):
            p = os.path.join(td, name)
            with open(p, "wb") as f:
                f.write(b"x")
            os.utime(p, (mtime, mtime))
        monkeypatch.setattr(core, "cache_root", lambda: td)
        cache_names = [e.name for e in cache_entries()]
        assert cache_names == ["cxp_old.log", "cxp_mid.log", "cxp_new.log"], cache_names

    with tempfile.TemporaryDirectory() as td:
        for name, mtime in (("2026-12-18.log", 3000), ("2026-12-16.log", 1000),
                            ("2026-12-17.log", 2000)):
            p = os.path.join(td, name)
            with open(p, "wb") as f:
                f.write(b"x")
            os.utime(p, (mtime, mtime))
        monkeypatch.setattr(core, "log_root", lambda: td)
        log_names = [e.name for e in log_entries()]
        assert log_names == ["2026-12-16.log", "2026-12-17.log", "2026-12-18.log"], log_names


def test_cache_entries_mei_include_history_exclude_current(monkeypatch):
    """_MEI*：本项目历史解压目录纳入；CXVideoCutter 的排除；只排除当前运行版本 sys._MEIPASS。"""
    def make_mei(root, name, with_libmpv, with_ffmpeg=False):
        p = os.path.join(root, name)
        os.makedirs(p)
        if with_libmpv:
            os.makedirs(os.path.join(p, "bin"))
            with open(os.path.join(p, "bin", "libmpv-2.dll"), "wb") as f:
                f.write(b"x")
        if with_ffmpeg:
            with open(os.path.join(p, "ffmpeg.exe"), "wb") as f:
                f.write(b"x")
        with open(os.path.join(p, "base_library.zip"), "wb") as f:
            f.write(b"x")
        return p

    with tempfile.TemporaryDirectory() as td:
        history_mei = make_mei(td, "_MEI0000aaaa", True)          # 历史版本，应纳入
        cxvc_mei = make_mei(td, "_MEI0000bbbb", False, True)      # CXVideoCutter，应排除
        current_mei = make_mei(td, "_MEI0000cccc", True)          # 当前运行版本，应排除
        with open(os.path.join(td, "cxp_star.png"), "wb") as f:
            f.write(b"x")
        monkeypatch.setattr(core, "cache_root", lambda: td)
        monkeypatch.setattr(core.sys, "_MEIPASS", current_mei, raising=False)

        entries = cache_entries()
        names = [e.name for e in entries]
        assert "cxp_star.png" in names
        assert "_MEI0000aaaa" in names, "历史版本 _MEI 解压目录应纳入"
        assert "_MEI0000bbbb" not in names, "CXVideoCutter 的 _MEI 解压目录应排除"
        assert "_MEI0000cccc" not in names, "当前运行版本 sys._MEIPASS 应排除"
        # _MEI 目录只显示一条，不展开内部 bin/ 或 dll
        assert all(n not in ("bin", "libmpv-2.dll", "base_library.zip") for n in names)

        monkeypatch.delattr(core.sys, "_MEIPASS", raising=False)


def test_cleanup_dialog_table_and_text_button(app, metrics, monkeypatch):
    """QTableWidget 表格：4 列+日期；图片行无「打开文件」，日志行有；行高固定。"""
    from PySide6.QtCore import Qt as _Qt
    from PySide6.QtWidgets import QPushButton, QTableWidget

    from app.core.i18n import init_i18n
    from app.ui.cleanup_dialog import CleanupDialog

    init_i18n("zh_CN")
    with tempfile.TemporaryDirectory() as td:
        log = os.path.join(td, "cxp_test.log")
        img = os.path.join(td, "cxp_starfield.png")
        with open(log, "wb") as f:
            f.write(b"x")
        with open(img, "wb") as f:
            f.write(b"x")
        monkeypatch.setattr(core, "cache_root", lambda: td)
        dlg = CleanupDialog("cache", metrics)
        dlg.show()
        app.processEvents()

        table = dlg.findChild(QTableWidget, "cleanupTable")
        assert table is not None, "应有原生表格"
        assert table.showGrid(), "表格应显示原生网格线（四周+行列线）"
        assert table.columnCount() == 4, "缓存表格 4 列（名称|大小|日期|操作）"
        assert [table.horizontalHeaderItem(c).text() for c in range(4)] == \
               ["名称", "大小", "日期", "操作"]
        assert table.rowCount() == 2
        # 行高固定一致
        assert table.rowHeight(0) == table.rowHeight(1) == metrics.s(32)

        # 按 UserRole 的完整文件名定位行
        def row_for(name):
            for r in range(table.rowCount()):
                if table.item(r, 0).data(_Qt.ItemDataRole.UserRole) == name:
                    return r
            raise AssertionError(f"未找到行: {name}")

        def btn_names(row):
            ops = table.cellWidget(row, 3)
            return [b.property("cleanupBtn") for b in ops.findChildren(QPushButton)]

        log_row = row_for("cxp_test.log")
        img_row = row_for("cxp_starfield.png")
        assert "openFile" in btn_names(log_row)
        assert "openFile" not in btn_names(img_row)
        assert "openDir" in btn_names(img_row) and "clean" in btn_names(img_row)
        # 日期列格式 YYYY-MM-DD HH:MM
        date_text = table.item(log_row, 2).text()
        assert len(date_text) == 16 and date_text[4] == "-", date_text
        dlg.close()


def test_log_dialog_three_cols_no_date(app, metrics, monkeypatch):
    """日志弹窗 3 列（名称|大小|操作），无日期列。"""
    from PySide6.QtWidgets import QTableWidget

    from app.core.i18n import init_i18n
    from app.ui.cleanup_dialog import CleanupDialog

    init_i18n("zh_CN")
    with tempfile.TemporaryDirectory() as td:
        with open(os.path.join(td, "2026-12-18.log"), "wb") as f:
            f.write(b"x")
        monkeypatch.setattr(core, "log_root", lambda: td)
        dlg = CleanupDialog("log", metrics)
        dlg.show()
        app.processEvents()
        table = dlg.findChild(QTableWidget, "cleanupTable")
        assert table is not None
        assert table.columnCount() == 3, "日志表格 3 列"
        assert [table.horizontalHeaderItem(c).text() for c in range(3)] == \
               ["名称", "大小", "操作"]
        assert table.rowCount() == 1
        dlg.close()
