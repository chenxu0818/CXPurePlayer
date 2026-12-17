"""v1.1.7 回归：1) 取消弹窗拉伸；2) 取消弹窗系统提示音。

拉伸：所有弹窗原先只设 setMinimumWidth/MinimumSize，用户可拖拽放大。
      v1.1.7 统一用布局 SizeConstraint.SetFixedSize（内容自适应但不被拉伸）
      或 setFixedSize（明确宽高的文件对话框）锁定。
声音：全项目无 QSound/MessageBeep 等主动发声代码；声音来自 Windows 上
      QMessageBox 走原生对话框时带的系统提示音。v1.1.7 在 QApplication
      创建前设 AA_DontUseNativeDialogs，使 QMessageBox 改为 Qt 自绘、无系统音。
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _fixed_constraint():
    from PySide6.QtWidgets import QLayout
    return QLayout.SizeConstraint.SetFixedSize


class _DummyPlayer:
    """仅供截图对话框构造，不触发内核操作。"""

    def __getattr__(self, name):
        return lambda *a, **k: None


class _DummyProvider:
    def __getattr__(self, name):
        return lambda *a, **k: None


def test_version_is_117():
    assert APP_VERSION == "v1.1.7"
    assert APP_VERSION_TAG == "v1.1.7"


# ---------- 1. 取消拉伸 ----------

def test_lock_dialog_size_sets_fixed_constraint():
    """lock_dialog_size 用布局的 SetFixedSize 锁定，保留内容自适应。"""
    from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel
    from app.ui.dialog_utils import lock_dialog_size

    _app()
    d = QDialog()
    layout = QVBoxLayout(d)
    layout.addWidget(QLabel("hello"))
    lock_dialog_size(d)

    assert layout.sizeConstraint() == _fixed_constraint()
    # 尺寸被锁定到 sizeHint，用户无法拖拽改变
    assert d.minimumWidth() == d.maximumWidth()
    assert d.minimumHeight() == d.maximumHeight()


def test_lock_dialog_size_noop_without_layout():
    """无布局时 lock_dialog_size 不抛异常（防御性）。"""
    from PySide6.QtWidgets import QDialog
    from app.ui.dialog_utils import lock_dialog_size

    _app()
    lock_dialog_size(QDialog())


def test_file_dialog_is_fixed_size(metrics):
    """prepare_file_dialog 用 setFixedSize，长宽都锁定不可拉伸。"""
    from PySide6.QtWidgets import QFileDialog
    from app.ui.dialog_utils import prepare_file_dialog

    _app()
    dlg = QFileDialog()
    prepare_file_dialog(dlg, metrics, width=920, height=620)
    expect_w, expect_h = metrics.s(920), metrics.s(620)
    assert dlg.minimumWidth() == dlg.maximumWidth() == expect_w
    assert dlg.minimumHeight() == dlg.maximumHeight() == expect_h


def test_text_input_dialog_locked(metrics):
    from app.ui.dialog_utils import TextInputDialog

    _app()
    dlg = TextInputDialog(None, "标题", "标签", "文本", metrics)
    assert dlg.layout().sizeConstraint() == _fixed_constraint()


def test_settings_dialog_locked(metrics):
    from app.ui.settings_dialog import SettingsDialog
    from app.core.settings import AppSettings

    _app()
    dlg = SettingsDialog(AppSettings(), metrics)
    assert dlg.layout().sizeConstraint() == _fixed_constraint()


def test_snapshot_dialogs_locked(metrics):
    from app.ui.screenshot_dialogs import ThumbnailDialog, ContinuousDialog

    _app()
    assert ThumbnailDialog(metrics, _DummyPlayer()).layout().sizeConstraint() == _fixed_constraint()
    assert ContinuousDialog(metrics, _DummyPlayer()).layout().sizeConstraint() == _fixed_constraint()


def test_record_dialog_locked(metrics):
    from app.ui.record_dialog import RecordDialog
    from app.core.settings import AppSettings

    _app()
    dlg = RecordDialog(AppSettings(), [], metrics)
    assert dlg.layout().sizeConstraint() == _fixed_constraint()


def test_about_dialog_uses_lock():
    """关于对话框内联构造，用源码断言确保 lock_dialog_size 被调用。"""
    import inspect
    from app.ui import main_window

    src = inspect.getsource(main_window.MainWindow._about)
    assert "lock_dialog_size(dialog)" in src


def test_already_fixed_dialogs_unchanged(metrics):
    """原本已 setFixedSize 的三个弹窗保持不可拉伸。"""
    from app.ui.properties_dialog import PropertiesDialog
    from app.ui.update_dialog import UpdateDialog
    from app.ui.record_dialog import RecordTasksDialog

    _app()
    props = PropertiesDialog(metrics, _DummyProvider(), _DummyProvider())
    assert props.minimumWidth() == props.maximumWidth()
    assert props.minimumHeight() == props.maximumHeight()

    upd = UpdateDialog(metrics)
    assert upd.minimumWidth() == upd.maximumWidth()

    tasks = RecordTasksDialog(metrics)
    assert tasks.minimumWidth() == tasks.maximumWidth()
    assert tasks.minimumHeight() == tasks.maximumHeight()


# ---------- 2. 取消声音 ----------

def test_native_dialogs_disabled():
    """AA_DontUseNativeDialogs 设置后确实生效——QMessageBox 将走非原生自绘路径。"""
    from PySide6.QtCore import Qt, QCoreApplication
    import main

    _app()
    main.configure_application_attributes()
    assert QCoreApplication.testAttribute(
        Qt.ApplicationAttribute.AA_DontUseNativeDialogs
    ) is True


def test_silent_application_beep_is_noop():
    """SilentApplication 覆盖 beep()，消除 Qt 内部发起的系统提示音。"""
    import main

    silent = main.SilentApplication
    # beep 被覆盖（不等于父类 QApplication.beep）
    from PySide6.QtWidgets import QApplication
    assert silent.beep is not QApplication.beep
    # 调用不抛异常（静音）
    app = _app()
    assert silent.beep(app) is None


def test_beep_is_silenced_in_main():
    """main() 使用 SilentApplication 并把实例 beep 覆盖为静音。"""
    import inspect
    import main

    src = inspect.getsource(main.main)
    assert "SilentApplication(sys.argv)" in src
    assert "app.beep = lambda: None" in src


def test_configure_attributes_sets_menu_bar_too():
    """提取出的配置函数仍保留原有的 AA_DontUseNativeMenuBar 设置。"""
    from PySide6.QtCore import Qt, QCoreApplication
    import main

    _app()
    main.configure_application_attributes()
    assert QCoreApplication.testAttribute(
        Qt.ApplicationAttribute.AA_DontUseNativeMenuBar
    ) is True
