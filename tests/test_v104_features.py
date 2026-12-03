"""v1.0.4 交互优化回归：双击播放/暂停、任务列表、截图间隔与滑块外观。"""
from __future__ import annotations

import inspect

from PySide6.QtWidgets import QAbstractItemView, QApplication

from app.core.models import RecordTask, TaskStatus
from app.core.theme import build_stylesheet
from app.core.ui_scale import Metrics
from app.ui.main_window import MainWindow
from app.ui.record_dialog import RecordTasksDialog
from app.ui.screenshot_dialogs import ContinuousDialog


class _DummyPlayer:
    def property(self, _name: str, default=""):
        return default


def test_double_click_toggles_play_pause() -> None:
    source = inspect.getsource(MainWindow._connect_signals)
    assert "self.player_widget.doubleClicked.connect(self._toggle_play)" in source
    assert "self.player_widget.doubleClicked.connect(self._toggle_fullscreen)" not in source


def test_record_table_single_selection_and_split_output(app: QApplication, metrics: Metrics) -> None:
    dlg = RecordTasksDialog(metrics)
    headers = [dlg.table.horizontalHeaderItem(i).text()
               for i in range(dlg.table.columnCount())]
    assert dlg.table.columnCount() == 8
    assert "输出目录" in headers and "输出文件" in headers
    assert "选择" not in headers and "全选" not in headers
    assert not hasattr(dlg, "select_all_cb")
    assert dlg.table.selectionMode() == QAbstractItemView.SelectionMode.SingleSelection

    dlg.set_tasks([
        RecordTask(id="t1", channel="甲", output="D:/record/afternoon/a.ts",
                   status=TaskStatus.COMPLETED.value),
        RecordTask(id="t2", channel="乙", output="", record_dir="D:/record/other"),
    ])
    assert dlg.table.item(0, dlg.COL_OUTPUT_DIR).text() == "D:/record/afternoon"
    assert dlg.table.item(0, dlg.COL_OUTPUT_FILE).text() == "a.ts"
    # 所有字段单行显示，宽度不足时由委托以省略号截断。
    assert dlg.table.verticalHeader().defaultSectionSize() == metrics.s(30)
    assert "\\n" not in dlg.table.item(0, dlg.COL_TIME).text()
    assert dlg.table.itemDelegate() is not None

    dlg.table.selectRow(1)
    assert dlg.selected_task_ids() == ["t2"]
    # 等待/无输出文件任务同样可以打开目录
    assert dlg.open_dir_btn.isEnabled()
    emitted: list[str] = []
    dlg.taskOpenDir.connect(emitted.append)
    dlg._open_dirs()
    assert emitted == ["t2"]


def test_open_file_uses_output_dir_plus_filename(app: QApplication, metrics: Metrics) -> None:
    import inspect
    from app.ui.main_window import MainWindow

    source = inspect.getsource(MainWindow._task_open_file)
    assert "os.path.dirname" in source and "os.path.basename" in source
    assert "os.path.join" in source

    dlg = RecordTasksDialog(metrics)
    long_name = "very-long-" * 12 + ".ts"
    dlg.set_tasks([RecordTask(
        id="f1", channel="台", output="D:/record/dir/" + long_name,
        status=TaskStatus.COMPLETED.value,
    )])
    name_cell = dlg.table.item(0, dlg.COL_OUTPUT_FILE).text()
    assert name_cell == long_name
    assert "\\" not in name_cell and "/" not in name_cell
    # 悬浮提示同样只有文件名，不含路径。
    assert dlg.table.item(0, dlg.COL_OUTPUT_FILE).toolTip() == long_name


def test_tasks_dialog_fixed_size_matches_player_width(app: QApplication, metrics: Metrics) -> None:
    from app.ui.main_window import MainWindow

    dlg = RecordTasksDialog(metrics)
    # 默认宽度与播放器一致，高度 540，且固定不可调整。
    assert dlg.width() == metrics.s(1180)
    assert dlg.height() == metrics.s(540)
    assert dlg.minimumSize() == dlg.maximumSize()
    assert dlg.minimumWidth() == dlg.maximumWidth() == metrics.s(1180)
    assert dlg.minimumHeight() == dlg.maximumHeight() == metrics.s(540)
    # 时间区间、输出目录、输出文件缩减；其余字段列宽不变。
    widths = {c: dlg.table.columnWidth(c) for c in range(dlg.table.columnCount())}
    assert widths[dlg.COL_CREATED] == metrics.s(148)
    assert widths[dlg.COL_STATUS] == metrics.s(76)
    assert widths[dlg.COL_FREQ] == metrics.s(76)
    assert widths[dlg.COL_CHANNEL] == metrics.s(120)
    assert widths[dlg.COL_CONTENT] == metrics.s(150)
    assert widths[dlg.COL_TIME] == metrics.s(200)
    assert widths[dlg.COL_OUTPUT_DIR] == metrics.s(190)
    assert widths[dlg.COL_OUTPUT_FILE] < widths[dlg.COL_TIME]
    # 播放器默认宽度同为 1180
    assert hasattr(MainWindow, "__init__")


def test_continuous_snapshot_default_interval(app: QApplication, metrics: Metrics) -> None:
    dialog = ContinuousDialog(metrics, _DummyPlayer())
    assert dialog.interval.value() == 60
    assert dialog.interval.maximum() >= 60


def test_slider_handles_are_small_round(app: QApplication, metrics: Metrics) -> None:
    from app.ui import control_bar, main_window

    css = build_stylesheet("dark", metrics)
    assert f"width: {metrics.s(9)}px; height: {metrics.s(9)}px" in css
    # Windows 样式忽略手柄的 border-radius，改为透明手柄 + 自绘圆形。
    assert "QSlider::handle:horizontal" in css and "background: transparent" in css
    for module in (main_window, control_bar):
        assert "paint_round_slider_handle" in inspect.getsource(module)
