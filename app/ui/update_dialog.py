"""更新弹窗：显示当前版本与 GitHub 地址，并在弹窗内检查 / 下载新版。

参考 RipToolkits 设置页的更新模块：仓库地址 + 检查更新按钮 + 状态提示。
检查与下载全部在 QThread 中完成，状态直接显示在本弹窗内，不再依赖
容易被播放状态覆盖的状态栏 toast。
"""

from __future__ import annotations

import os

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import (
    QApplication, QDialog, QFormLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout,
)

from ..core.i18n import tr
from ..core.settings import user_data_root
from ..core.update_checker import UpdateChecker, UpdateDownloader
from ..version import APP_VERSION
from .dialog_utils import centered_buttons, compact_button
from .widget_utils import auto_retranslate, mark_dynamic, set_window_icon

# 与 update_checker 中的仓库保持一致；此值只用于展示与复制，不参与 API 构造。
REPO_URL = "https://github.com/chenxu0818/CXPurePlayer"


class UpdateDialog(QDialog):
    """帮助 → 更新：当前版本 / GitHub 地址 / 检查更新。"""

    def __init__(self, metrics, parent=None):
        super().__init__(parent)
        set_window_icon(self)
        self.metrics = metrics
        self.setWindowTitle(tr("更新"))
        self.setProperty("source_text", "更新")
        self.setFixedSize(metrics.s(400), metrics.s(180))

        self._checker: UpdateChecker | None = None
        self._downloader: UpdateDownloader | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(metrics.s(24), metrics.s(20),
                                  metrics.s(24), metrics.s(18))
        layout.setSpacing(metrics.s(10))

        # 用表单布局让版本值与地址框共用同一字段列：版本值居左，
        # 且其左边缘与「GitHub 地址」标签右侧的地址框严格对齐。
        fields = QFormLayout()
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(metrics.s(6))
        fields.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)

        label_width = metrics.s(80)
        version_label = QLabel(tr("当前版本"))
        version_label.setProperty("source_text", "当前版本")
        version_label.setFixedWidth(label_width)
        version_value = QLabel(APP_VERSION)
        version_value.setObjectName("versionText")
        mark_dynamic(version_value)
        fields.addRow(version_label, version_value)

        repo_label = QLabel(tr("GitHub 地址"))
        repo_label.setProperty("source_text", "GitHub 地址")
        repo_label.setFixedWidth(label_width)
        repo_edit = QLineEdit(REPO_URL)
        repo_edit.setReadOnly(True)
        repo_edit.setFixedWidth(metrics.s(266))
        repo_edit.setCursorPosition(0)
        repo_edit.setToolTip(REPO_URL)
        fields.addRow(repo_label, repo_edit)
        layout.addLayout(fields)

        self.status = QLabel("")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(metrics.s(34))
        mark_dynamic(self.status)
        layout.addWidget(self.status)

        check = compact_button(QPushButton(tr("检查更新")), metrics, width=None)
        check.setObjectName("primaryButton")
        check.setProperty("source_text", "检查更新")
        check.clicked.connect(self._check)
        close = compact_button(QPushButton(tr("关闭")), metrics, width=None)
        close.setProperty("source_text", "关闭")
        close.clicked.connect(self.reject)
        layout.addLayout(centered_buttons(check, close))

        auto_retranslate(self)

    # ---------- 检查 ----------
    def _check(self) -> None:
        if self._checker is not None and self._checker.isRunning():
            return
        self.status.setText(tr("正在检查更新"))
        checker = UpdateChecker(self)
        checker.result.connect(self._on_result)
        checker.found.connect(self._on_found)
        self._checker = checker
        checker.start()

    def _on_result(self, kind: str, message: str) -> None:
        # 结果直接写在弹窗的状态区，不再只发状态栏 toast。
        self.status.setText(message)
        if kind in ("cert", "error"):
            QMessageBox.warning(self, tr("更新"), message)

    # ---------- 下载 ----------
    def _on_found(self, version: str, url: str, asset_name: str,
                  expected_sha256: str = "") -> None:
        answer = QMessageBox.question(
            self, tr("发现新版本"),
            tr("发现新版本下载询问").format(version=version),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not url or not asset_name or not expected_sha256:
            QMessageBox.warning(self, tr("更新"), tr("未找到安装包"))
            return
        # 资产名只取文件名部分，避免异常响应把文件写到应用目录之外。
        safe_name = os.path.basename(asset_name.replace("\\", "/"))
        if not safe_name or safe_name != asset_name or ".." in safe_name:
            QMessageBox.warning(self, tr("更新"), tr("未找到安装包"))
            return

        target = os.path.join(user_data_root(), safe_name)
        self.status.setText(tr("正在下载更新"))
        downloader = UpdateDownloader(url, target, expected_sha256, self)
        downloader.progress.connect(
            lambda percent: self.status.setText(
                tr("正在下载更新百分比").format(percent=percent)
            )
        )
        downloader.finished_ok.connect(self._on_downloaded)
        downloader.failed.connect(self._on_download_failed)
        self._downloader = downloader
        downloader.start()

    def _on_download_failed(self, message: str) -> None:
        self.status.setText(message)
        QMessageBox.warning(self, tr("更新"), message)

    def _on_downloaded(self, path: str) -> None:
        self.status.setText(tr("更新已下载").format(path=path))
        answer = QMessageBox.question(
            self, tr("打开新版本"), tr("打开新版本询问"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        # 先走主窗口的统一退出清理（保存播放位置、停止录制/播放器、收起托盘），
        # 避免旧实现直接 quit() 跳过 _finalize_exit 导致录制悬挂/进度丢失；
        # 用户在退出确认里取消时不再启动新版。
        window = self.parent()
        quit_handler = getattr(window, "_quit_from_tray", None)
        if callable(quit_handler):
            quit_handler()
            if not getattr(window, "_exit_finalized", False):
                return
        else:
            app = QApplication.instance()
            if app is not None:
                app.quit()
        QProcess.startDetached(path, [], os.path.dirname(path))

    # ---------- 生命周期 ----------
    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 回调
        # QThread 以本弹窗为父对象；关闭前先停线程，避免销毁运行中的线程。
        downloader = self._downloader
        if downloader is not None and downloader.isRunning():
            downloader.cancel()
            downloader.wait(3000)
        checker = self._checker
        if checker is not None and checker.isRunning():
            checker.quit()
            checker.wait(3000)
        super().closeEvent(event)
