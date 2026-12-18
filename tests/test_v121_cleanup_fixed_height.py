"""v1.2.1 清理弹窗固定高度回归。

复现并锁定用户反馈的两个问题（cache / log 两个弹窗共用 CleanupDialog，一并覆盖）：
1. 删除条目后表格整体向下移动、提示行被撑高——根因是表格高度随条目数变化，
   dialog 高度被 setFixedSize 钉死，少掉的高度被布局转嫁给 hint。
2. 关闭后重新打开（条目数已变化），弹窗高度变低——根因是 lock_dialog_size
   按当前内容 sizeHint 算高度，条目少了弹窗就矮了。

修复：表格高度固定为「表头 + _FIXED_ROWS 行」常量，与条目数无关；布局不给
表格 stretch；_rebuild 不再重设表格高度。断言三种状态高度完全一致。
"""
from __future__ import annotations

import os
import tempfile

from app.core.cleanup import CleanupEntry


def _make_fake_entries(n, td):
    entries = []
    for i in range(n):
        path = os.path.join(td, f"cxp_diag_{i}.log")
        with open(path, "wb") as f:
            f.write(b"x" * 100)
        entries.append(CleanupEntry(f"cxp_diag_{i}.log", path, False, 100))
    return entries


def test_cleanup_dialog_fixed_height_on_delete_and_reopen(app, metrics, monkeypatch):
    """删条目 / 重开（条目数变化）后 dialog、表格、表格位置高度全部不变。"""
    from app.core import cleanup as core_paths
    from app.core.i18n import init_i18n
    from app.ui import cleanup_dialog as ui

    init_i18n("zh_CN")
    with tempfile.TemporaryDirectory() as td:
        fake = _make_fake_entries(8, td)
        state = {"entries": list(fake)}
        monkeypatch.setattr(ui, "cache_entries", lambda: state["entries"])
        monkeypatch.setattr(ui, "log_entries", lambda: state["entries"])
        monkeypatch.setattr(core_paths, "cache_root", lambda: td)
        monkeypatch.setattr(core_paths, "log_root", lambda: td)

        for kind in ("cache", "log"):
            state["entries"] = list(fake)
            d1 = ui.CleanupDialog(kind, metrics)
            d1.show()
            app.processEvents()
            base = (d1.height(), d1.table.height(), d1.table.y(), d1.hint.height(),
                    d1.table.rowCount())

            # 删除一条后原地 rebuild：高度与表格位置不得变化（仅行数减少）。
            state["entries"] = list(fake[:7])
            d1._rebuild()
            app.processEvents()
            after_del = (d1.height(), d1.table.height(), d1.table.y(), d1.hint.height(),
                         d1.table.rowCount())
            assert after_del[:4] == base[:4], (kind, "删除后高度/位置漂移", base, after_del)
            assert after_del[4] == base[4] - 1, "行数应减少一条"

            # 关闭后重新打开（此时只剩 7 项），弹窗高度必须与最初一致。
            d2 = ui.CleanupDialog(kind, metrics)
            d2.show()
            app.processEvents()
            reopened = (d2.height(), d2.table.height(), d2.table.y(), d2.hint.height())
            assert reopened == base[:4], (kind, "重开后高度漂移", base, reopened)
            d1.close()
            d2.close()


def test_cleanup_dialog_fixed_height_few_and_many(app, metrics, monkeypatch):
    """条目 0 / 1 / 20（触发内部滚动）时表格高度都等于固定常量。"""
    from app.core import cleanup as core_paths
    from app.core.i18n import init_i18n
    from app.ui import cleanup_dialog as ui

    init_i18n("zh_CN")
    with tempfile.TemporaryDirectory() as td:
        state = {"entries": []}
        monkeypatch.setattr(ui, "cache_entries", lambda: state["entries"])
        monkeypatch.setattr(ui, "log_entries", lambda: state["entries"])
        monkeypatch.setattr(core_paths, "cache_root", lambda: td)
        monkeypatch.setattr(core_paths, "log_root", lambda: td)

        dlg = ui.CleanupDialog("cache", metrics)
        fixed_h = dlg.table.height()
        assert fixed_h == dlg._fixed_table_height()
        assert dlg.table.rowCount() == 0

        state["entries"] = _make_fake_entries(1, td)
        dlg._rebuild()
        assert dlg.table.height() == fixed_h

        state["entries"] = _make_fake_entries(20, td)
        dlg._rebuild()
        app.processEvents()
        assert dlg.table.height() == fixed_h
        assert dlg.table.rowCount() == 20
        dlg.close()
