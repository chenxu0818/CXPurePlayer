"""v1.2.1 视觉复核：真实 Windows 平台截图缓存/日志清理弹窗。

QTimer 驱动事件循环（不 time.sleep）。构造假条目模拟「删除一条后」与
「重开」状态，保存窗口 grab 到 build_tools/v121_cache_dialog.png / v121_log_dialog.png。
"""
from __future__ import annotations

import os
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.core.cleanup import CleanupEntry
from app.core.i18n import init_i18n
from app.core.settings import AppSettings
from app.core.ui_scale import Metrics
from app.ui import cleanup_dialog as cd

app = QApplication.instance() or QApplication([])
init_i18n("zh_CN")
metrics = Metrics(AppSettings())

TD = tempfile.mkdtemp(prefix="cxvc_verify_v121_")
FAKE = []
for i in range(8):
    p = os.path.join(TD, f"cxp_verify_{i}.log")
    with open(p, "wb") as f:
        f.write(b"x" * 100)
    FAKE.append(CleanupEntry(f"cxp_verify_{i}.log", p, False, 100))

STATE = {"entries": list(FAKE)}
cd.cache_entries = lambda: STATE["entries"]
cd.log_entries = lambda: STATE["entries"]
cd.cache_root = lambda: TD
cd.log_root = lambda: TD

OUT_DIR = _ROOT
_dialogs = []


def shot(path, kind):
    dlg = cd.CleanupDialog(kind, metrics)
    dlg.show()
    app.processEvents()
    _dialogs.append(dlg)
    dlg.grab().save(path)
    print(f"[shot] {kind} -> {path}  dialog_h={dlg.height()} table_h={dlg.table.height()}")


def main():
    shot(os.path.join(OUT_DIR, "v121_cache_dialog.png"), "cache")
    shot(os.path.join(OUT_DIR, "v121_log_dialog.png"), "log")
    for d in _dialogs:
        d.close()
    app.quit()


QTimer.singleShot(0, main)
app.exec()
