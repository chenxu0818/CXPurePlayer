"""v1.1.8 修正回归：lock_dialog_size 不得覆盖调用方声明的最小宽度。

SetFixedSize 约束在 activate() 时会把 minimumWidth 压成内容 sizeHint，
导致 setMinimumWidth() 声明的下限失效。修正后锁定时保住该下限，
仍保持不可拉伸。
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_version_is_118():
    assert APP_VERSION == "v1.1.8"
    assert APP_VERSION_TAG == "v1.1.8"


def test_lock_keeps_declared_minimum_width(metrics):
    """锁定后宽度不小于 setMinimumWidth 声明的下限，且仍不可拉伸。"""
    from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel
    from PySide6.QtCore import Qt
    from app.ui.dialog_utils import lock_dialog_size

    _app()
    declared = metrics.s(520)
    d = QDialog()
    d.setMinimumWidth(declared)
    lay = QVBoxLayout(d)
    lay.addWidget(QLabel("x"))  # 内容很窄，远小于 520
    lock_dialog_size(d)

    assert d.width() >= declared, f"锁定后宽度 {d.width()} < 声明下限 {declared}"
    assert d.minimumWidth() == d.maximumWidth() == d.width()


def test_lock_allows_wider_content(metrics):
    """内容本身宽于下限时，按内容宽度锁定，不被下限拉窄。"""
    from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel
    from app.ui.dialog_utils import lock_dialog_size

    _app()
    d = QDialog()
    d.setMinimumWidth(metrics.s(200))
    lay = QVBoxLayout(d)
    lay.addWidget(QLabel("这是一段很长很长的文字用来把内容撑到比 200 更宽的地方"))
    lock_dialog_size(d)

    assert d.width() > metrics.s(200)
    assert d.minimumWidth() == d.maximumWidth() == d.width()


def test_record_dialog_min_width(metrics):
    """新建录制弹窗实际宽度 >= 520（scale=1），且仍不可拉伸。"""
    from app.ui.record_dialog import RecordDialog
    from app.core.settings import AppSettings

    _app()
    dlg = RecordDialog(AppSettings(), [], metrics)
    declared = metrics.s(520)
    assert dlg.width() >= declared, f"{dlg.width()} < {declared}"
    assert dlg.minimumWidth() == dlg.maximumWidth() == dlg.width()
