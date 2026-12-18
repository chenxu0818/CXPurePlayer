"""缓存 / 日志清理弹窗（v1.2.0 引入，v1.2.1 固定高度）。

设置 → 缓存清理 / 日志清理 打开的弹窗：标准表格布局（表头 + 数据行）。
表格用 QTableWidget，四周外框 / 表头横线 / 行线 / 列线全部由 Qt 原生绘制，
连续、对齐、无阴影，不再用碎片 QFrame 手工拼接。

列：名称 | 大小 | [日期(仅缓存)] | 操作。操作列是图标按钮：文本文件显示
「打开文件」，所有条目显示「打开目录」「清理」（清理为 danger 红）。
图片 / 音视频 / 二进制文件不显示「打开文件」。弹窗禁止拉伸。

v1.2.1：表格高度固定为「表头 + _FIXED_ROWS 行」的常量，与条目数无关；
布局不再给表格 stretch。这样删除条目后表格不下移、提示行不撑高，关闭后
重新打开（条目数已变化）弹窗高度也完全一致。条目多时表格内部滚动。
"""
from __future__ import annotations

import subprocess
import sys

from PySide6.QtCore import Qt, QUrl, QSize
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core.cleanup import (
    CleanupEntry, cache_entries, can_open_file, format_date, format_size,
    log_entries, parent_dir, remove_entry,
)
from ..core.i18n import tr
from ..core.theme import palette, stroke_icon
from .dialog_utils import centered_buttons, compact_button, lock_dialog_size
from .widget_utils import set_window_icon, translate_standard_buttons


# 列宽基准像素，运行时按 metrics.s 缩放。列头与数据行共用同一组宽度。
_NAME_W = 360
_SIZE_W = 90
_DATE_W = 150
_OPS_W = 104

# v1.2.1：表格固定显示的行数。表格高度 = 表头 + 固定行数 × 行高，恒定不随
# 条目数变化（条目多时内部滚动、少时留白），避免删除后下移 / 重开后变矮。
_FIXED_ROWS = 8


class CleanupDialog(QDialog):
    """通用清理弹窗：kind = 'cache' | 'log'。"""

    def __init__(self, kind: str, metrics, parent=None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.metrics = metrics
        m = metrics
        self.setWindowTitle(tr("缓存清理") if kind == "cache" else tr("日志清理"))
        set_window_icon(self)

        # 表格总宽 = 各列宽 + 外框/滚动条余量。显式给出，避免 sizeHint 偏窄裁掉操作列。
        total_w = self._table_total_width()
        self.setMinimumWidth(total_w)

        layout = QVBoxLayout(self)
        layout.setSpacing(0)

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setContentsMargins(0, 0, 0, m.s(6))
        layout.addWidget(self.hint)

        # ---- 原生表格：Qt 绘制完整网格线（外框 + 表头横线 + 行线 + 列线）----
        self.table = QTableWidget(0, self._column_count())
        self.table.setObjectName("cleanupTable")
        self.table.setHorizontalHeaderLabels(self._headers())
        self.table.verticalHeader().setVisible(False)      # 隐藏行号列
        self.table.setShowGrid(True)                        # 原生网格线，连续对齐无阴影
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        header = self.table.horizontalHeader()
        header.setObjectName("cleanupHeader")
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setFixedHeight(m.s(28))
        for col, width in enumerate(self._col_widths()):
            self.table.setColumnWidth(col, width)
        self.table.setMinimumWidth(total_w)
        # v1.2.1：表格高度一次钉死为常量，不随条目数变化；stretch 去掉，
        # 布局不再把「表格缩小省下的空间」转嫁给 hint，避免表格整体下移。
        self.table.setFixedHeight(self._fixed_table_height())

        layout.addWidget(self.table)

        btn_row = centered_buttons(self._close_button())
        btn_row.setContentsMargins(0, m.s(8), 0, 0)
        layout.addLayout(btn_row)

        self._rebuild()
        translate_standard_buttons(self)
        lock_dialog_size(self)

    def _close_button(self) -> QPushButton:
        self.close_btn = compact_button(QPushButton(tr("关闭")), self.metrics, width=None)
        self.close_btn.clicked.connect(self.reject)
        return self.close_btn

    def _entries(self) -> list[CleanupEntry]:
        return cache_entries() if self.kind == "cache" else log_entries()

    def _root_path(self) -> str:
        from ..core.cleanup import cache_root, log_root
        return cache_root() if self.kind == "cache" else log_root()

    # ---- 列定义 ----
    def _headers(self) -> list[str]:
        heads = [tr("名称"), tr("大小")]
        if self.kind == "cache":
            heads.append(tr("日期"))
        heads.append(tr("操作"))
        return heads

    def _column_count(self) -> int:
        return 4 if self.kind == "cache" else 3

    def _col_widths(self) -> list[int]:
        m = self.metrics
        widths = [m.s(_NAME_W), m.s(_SIZE_W)]
        if self.kind == "cache":
            widths.append(m.s(_DATE_W))
        widths.append(m.s(_OPS_W))
        return widths

    def _table_total_width(self) -> int:
        # 列宽之和 + 外框 2px + 垂直滚动条 + 少量余量
        return sum(self._col_widths()) + self.metrics.s(20)

    def _fixed_table_height(self) -> int:
        """v1.2.1：表头 + 固定行数 × 行高 + 外框余量，与条目数无关。"""
        m = self.metrics
        return m.s(28) + _FIXED_ROWS * m.s(32) + m.s(2)

    def _rebuild(self) -> None:
        m = self.metrics
        entries = self._entries()
        root_label = tr("缓存目录") if self.kind == "cache" else tr("日志目录")
        if entries:
            total = format_size(sum(e.size for e in entries))
            self.hint.setText(f"{root_label}：{self._root_path()}　|　{tr('共')} {len(entries)} {tr('项')}，{total}")
        else:
            self.hint.setText(
                f"{root_label}：{self._root_path()}　|　"
                + (tr("暂无缓存") if self.kind == "cache" else tr("暂无日志"))
            )

        self.table.setRowCount(0)
        for entry in entries:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setRowHeight(row, m.s(32))

            # 名称：完整文本存 UserRole，显示文本做省略号截断。
            name_text = f"[{tr('目录') if entry.is_dir else tr('文件')}] {entry.name}"
            name_item = QTableWidgetItem()
            fm = self.table.fontMetrics()
            shown = fm.elidedText(name_text, Qt.TextElideMode.ElideRight, self._col_widths()[0] - m.s(12))
            name_item.setText(shown)
            name_item.setData(Qt.ItemDataRole.UserRole, entry.name)
            name_item.setToolTip(entry.name)
            self.table.setItem(row, 0, name_item)

            # 大小
            self.table.setItem(row, 1, self._text_item(format_size(entry.size)))
            col = 2
            if self.kind == "cache":                       # 日期列仅缓存弹窗
                self.table.setItem(row, col, self._text_item(format_date(entry)))
                col += 1
            # 操作列：图标按钮
            self.table.setCellWidget(row, col, self._ops_widget(entry))

        # v1.2.1：表格高度在 __init__ 已钉死为常量，_rebuild 不再改动，
        # 删除条目后表格与弹窗高度保持完全一致。

    def _text_item(self, text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        return item

    # ---- 图标按钮 ----
    def _icon(self, kind: str) -> QIcon:
        p = palette()
        color = p["danger"] if kind == "trash" else p["text_soft"]
        return QIcon(QPixmap(stroke_icon(kind, color, 18)))

    def _icon_button(self, icon_kind: str, tooltip: str, object_name: str, slot) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("cleanupIconBtn")
        btn.setProperty("cleanupBtn", object_name)
        if icon_kind == "trash":
            btn.setProperty("danger", True)
        btn.setToolTip(tooltip)
        btn.setIcon(self._icon(icon_kind))
        btn.setIconSize(QSize(self.metrics.s(18), self.metrics.s(18)))
        btn.clicked.connect(slot)
        return btn

    def _ops_widget(self, entry: CleanupEntry) -> QWidget:
        m = self.metrics
        ops = QWidget()
        ops.setObjectName("cleanupOps")
        box = QHBoxLayout(ops)
        box.setContentsMargins(m.s(4), 0, m.s(4), 0)
        box.setSpacing(m.s(2))
        if can_open_file(entry):
            box.addWidget(self._icon_button(
                "file", tr("打开文件"), "openFile",
                lambda checked=False, e=entry: self._on_open_file(e)))
        box.addWidget(self._icon_button(
            "folder", tr("打开目录"), "openDir",
            lambda checked=False, e=entry: self._on_open_dir(e)))
        box.addWidget(self._icon_button(
            "trash", tr("清理"), "clean",
            lambda checked=False, e=entry: self._on_clean(e)))
        box.addStretch(1)
        return ops

    def _on_open_file(self, entry: CleanupEntry) -> None:
        if not can_open_file(entry):
            QMessageBox.information(
                self, tr("提示"),
                tr("文件过大不能打开").format(size=format_size(entry.size)),
            )
            return
        try:
            if sys.platform.startswith("win"):
                subprocess.Popen(["notepad", entry.path])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-a", "TextEdit", entry.path])
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(entry.path))
        except OSError as exc:
            QMessageBox.warning(self, tr("提示"), f"{exc}")

    def _on_open_dir(self, entry: CleanupEntry) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(parent_dir(entry)))

    def _on_clean(self, entry: CleanupEntry) -> None:
        answer = QMessageBox.question(
            self, tr("提示"), tr("确认清理").format(name=entry.name),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            remove_entry(entry)
        except OSError as exc:
            QMessageBox.warning(self, tr("提示"), f"{exc}")
            return
        self._rebuild()
