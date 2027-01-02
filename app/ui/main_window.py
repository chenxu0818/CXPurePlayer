"""主窗口：自定义科技风标题栏、菜单、播放区、进度条、控制栏、右侧抽屉与全局同步。"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import List, Optional

from PySide6.QtCore import (
    Qt, QTimer, Signal, QPoint, QEvent, QRect, QSize, QPropertyAnimation, QEasingCurve,
    QSignalBlocker,
)
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QCursor, QKeySequence, QMouseEvent,
    QShortcut, QPainter, QPen,
)
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSlider, QAbstractSpinBox, QApplication, QComboBox,
    QDialog, QDockWidget, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMenu, QMessageBox, QPushButton, QSizePolicy, QScrollBar, QSlider,
    QStyle, QStyleOptionSlider, QSystemTrayIcon, QTabWidget, QVBoxLayout,
    QWidget, QMenuBar,
)

from ..core.i18n import i18n, init_i18n, tr
from ..core.logger import init_loggers, log_error, log_info
from ..core.diagnostics import diag, diag_every
from ..core.qt_translator import install_qt_translator
from ..core.media_info import MediaInfoCache, codec_label
from ..core.models import Channel, MediaInfo, RecordTask, TaskStatus, format_speed, valid_stream_url
from ..core.m3u_parser import export_m3u, parse_m3u
from ..core.mpv_player import MpvPlayer
from ..core.recorder import Recorder
from ..core.settings import AppSettings, user_data_root
from ..core.theme import apply_theme, palette
from ..core import ui_scale as uiscale
from ..version import APP_VERSION
from .control_bar import ControlBar
from .dialog_utils import (
    TextInputDialog, centered_buttons, compact_button, get_existing_directory,
    get_open_files, get_save_file, lock_dialog_size,
)
from .icons import icon
from .iptv_panel import IptvPanel
from .osd_overlay import OsdOverlay
from .player_widget import PlayerWidget

if sys.platform == "darwin":
    from .mpv_render_widget import MpvRenderWidget
from .playlist_panel import PlaylistPanel
from .properties_dialog import PropertiesDialog
from .record_dialog import RecordDialog, RecordTasksDialog
from .screenshot_dialogs import ContinuousDialog, ThumbnailDialog
from .settings_dialog import SettingsDialog
from .widget_utils import (
    app_icon, app_pixmap, auto_retranslate, mark_dynamic, paint_round_slider_handle,
    set_window_icon, translate_standard_buttons,
)

# 拖入字幕文件走“添加字幕”分支，绝不作为媒体打开。
# .sup 是蓝光盘 PGS 位图字幕，libmpv 可直接加载。
SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sup"}


class SeekSlider(QSlider):
    """进度条：点击任意位置直接跳转，拖拽同样按绝对位置定位。"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._dragging = False
        # 保存章节时间点（秒）；进度条 range 会随 duration 动态变化，
        # 因此绘制时按 start/duration 比例计算像素位置。
        self._chapter_starts: list[float] = []
        self._chapter_duration = 0.0

    def set_chapters(self, chapters: list, duration: float) -> None:
        """设置章节时间点，换片时传空列表清除。"""
        starts: list[float] = []
        if chapters and duration and duration > 0:
            for chapter in chapters:
                try:
                    start = float(chapter.get("start", 0) or 0)
                except (TypeError, ValueError):
                    continue
                # v1.2.2：首章 00:00:00.000（start=0）也要画起点标记，不能过滤掉。
                if 0 <= start < duration and start not in starts:
                    starts.append(start)
        if starts != self._chapter_starts or duration != self._chapter_duration:
            self._chapter_starts = starts
            self._chapter_duration = float(duration or 0)
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = palette()
        painter = QPainter(self)
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self
        )
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self
        )
        if (self._chapter_starts and self._chapter_duration > 0
                and self.maximum() > self.minimum()):
            span = groove.width() - handle.width()
            if span > 0:
                # v1.2.2：章节刻度改用「深色底衬 + 高对比亮线」，并高出进度槽，
                # 在已播区域（accent 渐变）和未播区域（border）都能清楚看到；
                # 此前用 accent 色画在 accent 已播段上，重叠后几乎不可见。
                x0 = groove.left() + handle.width() // 2
                # 刻度只比进度槽上下各高 1px（合计高 2px），不再整条穿过控制栏。
                y0, y1 = groove.top() - 1, groove.bottom() + 1
                for start in self._chapter_starts:
                    ratio = max(0.0, min(1.0, start / self._chapter_duration))
                    x = x0 + int(round(span * ratio))
                    # FlatCap：避免默认 SquareCap 让 4px 底衬两端各多延伸 2px，
                    # 保证刻度实际高度严格等于 y0..y1（进度槽上下各 1px）。
                    pen_bg = QPen(QColor(p["bg"]), 4)
                    pen_bg.setCapStyle(Qt.PenCapStyle.FlatCap)
                    painter.setPen(pen_bg)
                    painter.drawLine(x, y0, x, y1)
                    pen_fg = QPen(QColor(p["text_strong"]), 2)
                    pen_fg.setCapStyle(Qt.PenCapStyle.FlatCap)
                    painter.setPen(pen_fg)
                    painter.drawLine(x, y0, x, y1)
        paint_round_slider_handle(self, painter, p["text_strong"], p["accent"])
        painter.end()

    def _value_from_x(self, x: float) -> int:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self
        )
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self
        )
        span = groove.width() - handle.width()
        if span <= 0:
            return self.value()
        pos = int(x) - groove.left() - handle.width() // 2
        ratio = max(0, min(span, pos)) / span
        return self.minimum() + round(ratio * (self.maximum() - self.minimum()))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            self._dragging = True
            self.setValue(self._value_from_x(event.position().x()))
            self.sliderPressed.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging and self.maximum() > self.minimum():
            self.setValue(self._value_from_x(event.position().x()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._dragging:
            self._dragging = False
            self.sliderReleased.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class TitleBar(QWidget):
    def __init__(self, main_window, metrics, parent=None) -> None:
        super().__init__(parent)
        self.main_window = main_window
        self.m = metrics
        self.setObjectName("titleBar")
        self.setFixedHeight(metrics.s(32))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(metrics.s(10), 0, metrics.s(4), 0)
        layout.setSpacing(metrics.s(5))

        self.window_buttons = {}
        logo_size = metrics.s(18)
        self.logo_label = QLabel()
        self.logo_label.setObjectName("appLogo")
        self.logo_label.setPixmap(app_pixmap(logo_size))
        self.logo_label.setFixedSize(logo_size, logo_size)
        self.logo_label.setScaledContents(True)
        self.logo_label.setToolTip(tr("应用名称"))
        self.title_label = QLabel(tr("应用名称"))
        self.title_label.setObjectName("titleText")
        self.title_label.setProperty("source_text", "应用名称")
        version = QLabel(APP_VERSION)
        version.setObjectName("versionText")
        mark_dynamic(version)
        layout.addWidget(self.logo_label)
        layout.addWidget(self.title_label)
        layout.addWidget(version)
        layout.addStretch(1)

        # 标题栏正中显示当前媒体文件名
        self.media_name = QLabel("")
        self.media_name.setObjectName("mediaName")
        self.media_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.media_name.setSizePolicy(
            self.media_name.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Ignored
        )
        mark_dynamic(self.media_name)
        layout.addWidget(self.media_name, 1)
        layout.addStretch(1)

        # 右上角倍速徽标：位于比例（UI 缩放）徽标左侧，点击直接选择倍速
        self.speed_btn = QPushButton("1.0x")
        self.speed_btn.setObjectName("speedBadge")
        self.speed_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.speed_btn.setToolTip(tr("点击切换播放速度"))
        mark_dynamic(self.speed_btn)
        self.speed_btn.clicked.connect(self.main_window._show_speed_menu)
        layout.addWidget(self.speed_btn)

        self.scale_label = QLabel("")
        self.scale_label.setObjectName("scaleBadge")
        mark_dynamic(self.scale_label)
        layout.addWidget(self.scale_label)

        for name, tip, slot in (
            ("minimize", "最小化", self.main_window.showMinimized),
            ("restore", "最大化/还原", self.main_window._toggle_maximize),
            ("close", "退出", self.main_window.close),
        ):
            button = QPushButton()
            button.setObjectName("winButton" + ("Close" if name == "close" else ""))
            button.setIcon(icon(name, "#aab6cb"))
            button.setToolTip(tr(tip))
            button.setFixedSize(metrics.s(30), metrics.s(30))
            button.clicked.connect(slot)
            layout.addWidget(button)
            self.window_buttons[name] = (button, tip)

        self._drag_pos = None

    def apply_scale(self) -> None:
        """缩放变化时重建固定尺寸，避免标题栏停留在创建时的比例。"""
        m = self.m
        self.setFixedHeight(m.s(32))
        logo_size = m.s(18)
        self.logo_label.setFixedSize(logo_size, logo_size)
        self.logo_label.setPixmap(app_pixmap(logo_size))
        for button, _ in self.window_buttons.values():
            button.setFixedSize(m.s(30), m.s(30))

    def retranslate(self) -> None:
        name = tr("应用名称")
        self.title_label.setText(name)
        self.logo_label.setToolTip(name)
        self.speed_btn.setToolTip(tr("点击切换播放速度"))
        for button, tip in self.window_buttons.values():
            button.setToolTip(tr(tip))

    def set_speed(self, value: float) -> None:
        """更新右上角倍速徽标文本，按实际选择值显示（如 0.75x / 1.0x）。"""
        self.speed_btn.setText(format_speed(value))

    def set_media_name(self, name: str) -> None:
        """标题栏中间显示当前媒体文件名。"""
        self.media_name.setText(name or "")

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.main_window._fullscreen:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.main_window.pos()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if self.main_window.isMaximized():
                self.main_window.showNormal()
            self.main_window.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.main_window._toggle_maximize()


class PlaylistDock(QDockWidget):
    """右侧抽屉：宽度只由 UI 缩放决定，不随中英文文案长短而变化。"""

    def __init__(self, title: str, width: int, parent=None) -> None:
        super().__init__(title, parent)
        self._hint_width = max(1, int(width))

    def set_stable_width(self, width: int) -> None:
        self._hint_width = max(1, int(width))

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        hint.setWidth(self._hint_width)
        return hint

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        hint.setWidth(self._hint_width)
        return hint


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.settings = AppSettings()
        init_loggers(self.settings.log_retention_days)
        expired = self.settings.purge_expired_positions()
        if expired:
            log_info(f"[记忆位置] 清理 {expired} 条超过 "
                     f"{self.settings.POSITION_EXPIRE_DAYS} 天未播放的记录")
        self.metrics = uiscale.Metrics(self.settings)
        self.i18n = i18n()
        self.player = MpvPlayer(self)
        self.info_cache = MediaInfoCache(self)
        self.recorder = Recorder(self.settings, self)
        self.playlist: list[str] = []
        self._current_tracks: dict[str, list] = {"audio": [], "sub": [], "video": []}
        self._current_path = ""
        self._live = False
        self._stopped = False  # 已按停止后不再视为“已打开视频”（拖入字幕据此忽略）
        self._position_observed = False  # 本次打开文件是否真正播放过（>1s）
        # 记忆播放位置：定时保存，避免播放中直接退出丢失进度
        self._position_timer = QTimer(self)
        self._position_timer.setInterval(5000)
        self._position_timer.timeout.connect(self._save_playback_position)
        self._position_timer.start()
        # v1.1.3：进度条兜底刷新。mpv 的 time-pos observe 回调在部分 1080i/隔行
        # TS 文件软解重初始化时可能短暂停报，导致进度条看似停滞。定时从 state
        # 主动同步一次，保证进度条始终跟随实际播放位置（正常回调时是重复赋值，无副作用）。
        self._progress_fallback_timer = QTimer(self)
        self._progress_fallback_timer.setInterval(500)
        self._progress_fallback_timer.timeout.connect(self._sync_progress_from_state)
        self._progress_fallback_timer.start()
        # v1.1.4：诊断心跳，每 2 秒记录一次 GUI 线程存活与各链路状态快照。
        # 只读内存/控件属性，不做任何同步内核 IPC，绝不因诊断本身造成卡顿。
        self._diag_tick_count = 0
        self._diag_heartbeat_timer = QTimer(self)
        self._diag_heartbeat_timer.setInterval(2000)
        self._diag_heartbeat_timer.timeout.connect(self._diag_heartbeat)
        self._diag_heartbeat_timer.start()
        self._last_media_info: Optional[MediaInfo] = None
        # 命令行/文件关联传入的待播文件：mpv 内核延迟到事件循环首轮初始化，
        # 故先入队，等 readyChanged(True) 后再真正打开，避免竞态导致有标题无画面。
        self._pending_launch_files: list[str] = []
        # macOS 的 libmpv 渲染上下文要等 QOpenGLWidget 初始化完成后才可播放。
        self._render_ready = sys.platform != "darwin"
        self._fullscreen = False
        self._normal_geometry = None
        self._was_maximized_before_fullscreen = False
        self._dock_visible_before_fullscreen = False
        self._full_overlay_widgets: list[tuple[QWidget, int]] = []
        self._fs_top_visible = False
        self._fs_bottom_visible = False
        self._fs_top_h = 0
        self._fs_bottom_h = 0
        # v1.1.0：系统托盘图标。启动即显示（任务栏右侧隐藏区），
        # 关闭时按设置选择「最小化到托盘」或「退出」。
        self._tray = QSystemTrayIcon(self)
        self._tray.setIcon(app_icon())
        self._tray.setToolTip(tr("应用名称"))
        self._tray_menu = QMenu()
        self._tray_show_action = QAction(tr("显示主窗口"), self)
        self._tray_show_action.triggered.connect(self._restore_from_tray)
        self._tray_quit_action = QAction(tr("退出程序"), self)
        self._tray_quit_action.triggered.connect(self._quit_from_tray)
        self._tray_menu.addAction(self._tray_show_action)
        self._tray_menu.addSeparator()
        self._tray_menu.addAction(self._tray_quit_action)
        self._tray.setContextMenu(self._tray_menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()
        self._scrubbing_active = False
        # v1.1.5 托盘状态对称恢复：进托盘若正在播放会先暂停，必须记住这次
        # 暂停是我们造成的；恢复窗口时据此续播。用户进托盘前本来就是暂停的，
        # 恢复后保持暂停，不能擅自播放。
        self._paused_by_tray = False
        # 保存进托盘前的窗口形态；不可在恢复时无条件 showNormal()，否则
        # 最大化窗口会被重置成普通尺寸。
        self._tray_restore_state: dict[str, object] | None = None
        self.speed_actions: dict[float, QAction] = {}
        # 无边框窗口：按视频分辨率比例锁定缩放。打开视频前不锁定，自由缩放。
        self._video_aspect = 16.0 / 9.0
        self._aspect_locked = False
        self._resize_margin = self.metrics.s(8)
        # 四边/四角拖拽缩放状态（Qt 事件过滤器方案，兼容高 DPI）。
        self._resize_edge = ""              # 方向：l/r/t/b 及其组合
        self._resize_origin: QRect | None = None
        self._resize_global = QPoint()
        self._resize_chrome_h = 0
        # 视频区/下方工具栏拖拽移动窗口状态（不与边缘缩放冲突）
        self._move_dragging = False
        self._move_active = False
        self._move_origin = QPoint()
        self._move_global = QPoint()

        self.setWindowTitle(tr("应用名称"))
        set_window_icon(self)
        # 无边框窗口默认没有 WS_MINIMIZEBOX / WS_SYSMENU，任务栏图标点击不会最小化。
        # 保留 FramelessWindowHint 的自定义外观，同时补回系统菜单与最小化能力。
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setMinimumSize(self.metrics.s(880), self.metrics.s(560))
        self.resize(self.metrics.s(1180), self.metrics.s(720))

        self._build_ui()
        self._build_menus()
        self._build_shortcuts()
        self._connect_signals()
        self._style_dock_close_button()
        self.apply_appearance()
        self.recorder.start_timer()
        # 全局事件过滤器：无边框窗口四边/四角悬停光标与拖拽缩放。
        # 原生 WM_NCHITTEST 命中虽正确，但 Qt 无边框窗口不会进入系统缩放循环，
        # 因此用 Qt 鼠标事件自行实现，行为可控且不受高 DPI 影响。
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        QTimer.singleShot(0, self._init_player)

    # ---------- 构建 UI ----------
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("root")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.title_bar = TitleBar(self, self.metrics)
        outer.addWidget(self.title_bar)
        self._menubar = QMenuBar(central)
        # macOS 默认把 QMenuBar 放到屏幕顶部；本程序是自定义无边框窗口，菜单需留在窗口内。
        if hasattr(self._menubar, "setNativeMenuBar"):
            self._menubar.setNativeMenuBar(False)
        if sys.platform == "darwin":
            self._menubar.setMinimumHeight(self.metrics.s(22))
        outer.addWidget(self._menubar)

        if sys.platform == "darwin":
            self.player_widget = MpvRenderWidget(self.metrics, self.player)
        else:
            self.player_widget = PlayerWidget(self.metrics)
        outer.addWidget(self.player_widget, 1)

        self.osd = OsdOverlay(self.metrics, self.player_widget)
        self.osd.setGeometry(self.metrics.s(14), self.metrics.s(14),
                             self.metrics.s(360), self.metrics.s(210))
        self.osd.raise_()

        self.progress = SeekSlider(Qt.Orientation.Horizontal)
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setToolTip(tr("进度"))
        outer.addWidget(self.progress)

        self.control = ControlBar(self.metrics)
        outer.addWidget(self.control)

        # 右侧抽屉：宽度固定由 UI 缩放决定，切语言不跟随按钮文案伸缩
        self.dock = PlaylistDock(tr("播放列表"), self.metrics.s(300), self)
        self.dock.setObjectName("sideDock")
        self.dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable)
        self.dock_contents = QTabWidget()
        self.playlist_panel = PlaylistPanel(self.metrics)
        self.iptv_panel = IptvPanel(self.metrics)
        self.dock_contents.addTab(self.playlist_panel, tr("播放列表"))
        self.dock_contents.addTab(self.iptv_panel, "IPTV")
        self.dock.setWidget(self.dock_contents)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        # 记录停靠态窗口标志：浮动时会临时换成无系统标题栏的 Tool 窗口，
        # 收回停靠后必须原样还原，否则 QMainWindow 布局会异常。
        self._dock_window_flags = self.dock.windowFlags()
        # 固定初始宽度；尺寸提示由 PlaylistDock 给出，用户仍可在停靠后拖宽。
        self.dock.resize(self.metrics.s(300), self.dock.height())
        self.dock.hide()
        self.control.list_btn.setChecked(False)

        # 普通窗口下播放列表在主窗口右侧独立显示；最大化 / 全屏时回退为抽屉。
        self._playlist_visible = False

        # 录制任务列表独立窗口（从 IPTV 抽屉页移出，菜单 IPTV → 显示录制任务 打开）
        self.tasks_dialog = RecordTasksDialog(self.metrics, self)

        # 底部状态栏已移除：状态提示改为视频区下方的短暂浮层
        self.status_toast = QLabel(self.player_widget)
        self.status_toast.setObjectName("statusToast")
        self.status_toast.setAlignment(
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom
        )
        self.status_toast.setWordWrap(True)
        self.status_toast.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self.status_toast.hide)

    def _menu(self, parent, text: str):
        menu = parent.addMenu(tr(text))
        menu.setProperty("source_title", text)
        return menu

    def _action(self, text: str, slot, shortcut: str = "", checkable: bool = False) -> QAction:
        action = QAction(tr(text), self)
        action.setProperty("source_text", text)
        action.triggered.connect(slot)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.setCheckable(checkable)
        return action

    def _build_menus(self) -> None:
        menubar = self._menubar
        self.actions = {}

        menu = self._menu(menubar, "文件(&F)")
        menu.addAction(self._action("打开文件", self._open_files, "Ctrl+O"))
        menu.addAction(self._action("打开文件夹", self._open_folder))
        # v1.0.8：导入 / 导出频道列表统一归入 IPTV 菜单，文件菜单只留文件操作与退出。
        menu.addSeparator()
        menu.addAction(self._action("退出", self.close, "Ctrl+Q"))

        menu = self._menu(menubar, "播放(&P)")
        # Space 由独立 QShortcut 注册：全屏时菜单栏隐藏，菜单 Action 的快捷键可能失效。
        self.actions["play"] = menu.addAction(self._action("播放 / 暂停", self._toggle_play))
        menu.addAction(self._action("停止", self._stop, "S"))
        # 快进/快退由独立 QShortcut 注册（见 _build_shortcuts）：
        # 全屏隐藏菜单栏后，菜单 Action 的快捷键会失效，与 Space 同理。
        self.actions["rewind"] = menu.addAction(self._action("快退", self._rewind))
        self.actions["forward"] = menu.addAction(self._action("快进", self._forward))
        menu.addSeparator()
        speed_menu = self._menu(menu, "播放速度")
        speed_group = QActionGroup(self)
        speed_group.setExclusive(True)
        for value in (0.5, 0.75, 0.9, 1.0, 1.1, 1.25, 1.5, 2.0):
            action = self._action(
                f"{value}x", lambda checked=False, v=value: self._choose_speed(v),
                checkable=True,
            )
            speed_group.addAction(action)
            action.setChecked(value == 1.0)
            self.speed_actions[value] = action
            speed_menu.addAction(action)
        menu.addSeparator()
        menu.addAction(self._action("全屏", self._toggle_fullscreen, "F11"))

        menu = self._menu(menubar, "轨道(&T)")
        self.audio_menu = self._menu(menu, "音轨")
        self.audio_menu.addAction(self._action("添加外部音轨", self._add_audio))
        self.sub_menu = self._menu(menu, "字幕")
        self.secondary_sub_menu = self._menu(self.sub_menu, "次级字幕")
        self.secondary_sub_menu.aboutToShow.connect(self._refresh_track_checks)
        self.sub_menu.addAction(self._action(
            "添加外部字幕", lambda checked=False: self._add_subtitle()
        ))
        self.sub_menu.addAction(self._action("关闭字幕", lambda checked=False: self.player.set_subtitle_track(-1)))

        menu = self._menu(menubar, "截图(&S)")
        menu.addAction(self._action("单张截图", self._single_snapshot, "Alt+S"))
        menu.addAction(self._action("缩略图", self._thumbnail, "Alt+T"))
        menu.addAction(self._action("连续截图", self._continuous, "Alt+C"))

        menu = menubar.addMenu("IPTV")
        menu.addAction(self._action("打开 IPTV URL", self._open_iptv_url, "Ctrl+U"))
        menu.addAction(self._action("导入频道列表", self._import_channels))
        # v1.0.8：导出频道列表从文件菜单迁入，紧贴导入频道列表下方。
        menu.addAction(self._action("导出频道列表", self._export_channels))
        # v1.0.8：新建录制任务统一由录制任务窗口内的按钮提供，IPTV 菜单不再重复。
        menu.addAction(self._action("录制任务", self._show_record_tasks))
        # v1.0.8：原「显示频道面板」精简为「频道面板」。
        menu.addAction(self._action("频道面板", self._show_iptv_panel, "F7"))

        menu = self._menu(menubar, "视图(&I)")
        menu.addAction(self._action("播放列表", self._toggle_playlist_dock, "Ctrl+L"))
        menu.addAction(self._action("属性信息", self._show_properties, "Ctrl+I"))

        menu = self._menu(menubar, "设置(&S)")
        menu.addAction(self._action("设置", self._show_settings, "Ctrl+,"))
        # v1.2.0：缓存 / 日志清理（手动管理，弹窗不可拉伸）
        menu.addSeparator()
        menu.addAction(self._action("缓存清理", self._show_cache_cleanup))
        menu.addAction(self._action("日志清理", self._show_log_cleanup))

        menu = self._menu(menubar, "帮助(&H)")
        # v1.0.8：在线更新入口，逻辑参考 RipToolkits 的检查更新。
        menu.addAction(self._action("更新", self._check_update))
        menu.addAction(self._action("诊断日志", self._open_diagnose_log))
        menu.addAction(self._action("关于", self._about))

    def _open_diagnose_log(self) -> None:
        """打开当天诊断日志文件，便于导出排查托盘恢复后的 UI 冻结问题。"""
        from datetime import datetime
        log_dir = os.path.join(user_data_root(), "log")
        path = os.path.join(
            log_dir, f"{datetime.now():%Y-%m-%d}-diagnose.log"
        )
        if not os.path.exists(path):
            os.makedirs(log_dir, exist_ok=True)
            try:
                with open(path, "a", encoding="utf-8"):
                    pass
            except OSError:
                pass
        if os.path.exists(path):
            if sys.platform.startswith("win"):
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])

    def _build_shortcuts(self) -> None:
        bindings = [
            ("Tab", self._toggle_osd),
            ("Esc", self._escape),
            ("Return", self._toggle_fullscreen),
            ("Up", lambda: self.player.set_volume(self.player.state.volume + 5)),
            ("Down", lambda: self.player.set_volume(self.player.state.volume - 5)),
            ("M", self._toggle_mute),
            ("F6", self._toggle_playlist_dock),
            ("Space", self._toggle_play),
            ("Left", self._rewind),
            ("Right", self._forward),
        ]
        for key, slot in bindings:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(slot)

    def _connect_signals(self) -> None:
        self.player.timeChanged.connect(self._on_time)
        self.player.kernelSnapshot.connect(self._apply_kernel_snapshot)
        self.player.pauseChanged.connect(lambda paused: self.control.set_playing(not paused))
        self.player.speedChanged.connect(self.title_bar.set_speed)
        self.player.speedChanged.connect(self._sync_speed_action)
        self.player.volumeChanged.connect(self.control.set_volume)
        self.player.tracksChanged.connect(self._update_track_menus)
        self.player.tracksChanged.connect(self._reprobe_current_info)
        self.audio_menu.aboutToShow.connect(self._refresh_track_checks)
        self.sub_menu.aboutToShow.connect(self._refresh_track_checks)
        self.secondary_sub_menu.aboutToShow.connect(self._refresh_track_checks)
        self.player.videoSizeChanged.connect(self._on_video_size)
        self.player.fileLoaded.connect(self._on_file_loaded)
        self.player.playbackRestarted.connect(self._on_playback_restarted)
        self.player.endReached.connect(self._on_end)
        self.player.errorOccurred.connect(self._on_error)
        self.player.readyChanged.connect(self._on_ready)
        self.player.stateChanged.connect(self._on_state)
        self.info_cache.infoReady.connect(self._on_info_ready)

        self.control.playPause.connect(self._toggle_play)
        self.control.stop.connect(self._stop)
        self.control.rewind.connect(self._rewind)
        self.control.forward.connect(self._forward)
        self.control.volumeChanged.connect(self.player.set_volume)
        self.control.muteToggled.connect(self.player.set_mute)
        self.control.togglePlaylist.connect(self._set_playlist_visible)
        self.control.video_codec.clicked.connect(self._show_properties)
        self.control.audio_codec.clicked.connect(self._show_properties)
        self.control.effects_btn.clicked.connect(self._toggle_osd)

        self.player_widget.filesDropped.connect(self._on_files_dropped)
        self.player_widget.doubleClicked.connect(self._toggle_play)
        self.player_widget.contextMenuRequested.connect(self._show_context_menu)
        self.player_widget.wheelVolume.connect(
            lambda delta: self.player.set_volume(self.player.state.volume + delta)
        )
        if sys.platform == "darwin":
            self.player_widget.renderReady.connect(self._on_render_ready)
        self.progress.sliderPressed.connect(self._on_scrub_started)
        self.progress.sliderReleased.connect(self._on_scrub_finished)

        self.playlist_panel.playRequested.connect(self._play_path)
        self.playlist_panel.playChannelRequested.connect(self._play_channel)
        # 播放列表「添加文件」：有片子播放时只入列、不打断；空闲时自动播放第一个。
        self.playlist_panel.filesAdded.connect(lambda paths: self._open_paths(paths, play=None))
        self.playlist_panel.propertiesRequested.connect(self._show_properties_for)
        self.playlist_panel.openFolderRequested.connect(self._open_folder_of)

        self.iptv_panel.playChannel.connect(self._play_channel)
        self.iptv_panel.channelsChanged.connect(self._save_channels)
        self.iptv_panel.importRequested.connect(self._import_paths)
        self.iptv_panel.exportRequested.connect(self._export_channels_to)
        self.iptv_panel.editChannel.connect(self._edit_channel)
        self.iptv_panel.newTask.connect(self._new_task)
        self.tasks_dialog.newTask.connect(self._new_task)
        self.tasks_dialog.taskStop.connect(self._task_stop)
        self.tasks_dialog.taskCancel.connect(self._task_cancel)
        self.tasks_dialog.taskEdit.connect(self._task_edit)
        self.tasks_dialog.taskDelete.connect(self._task_delete)
        self.tasks_dialog.taskDeleteSelected.connect(self._task_delete_selected)
        self.tasks_dialog.taskOpenFile.connect(self._task_open_file)
        self.tasks_dialog.taskOpenDir.connect(self._task_open_dir)

        self.recorder.taskChanged.connect(self._on_task_changed)
        self.recorder.tasksChanged.connect(self._refresh_tasks)
        self.recorder.message.connect(lambda text: self._update_status(text))
        # v1.0.9：浮动抽屉的关闭按钮会触发 visibilityChanged。必须同步内部
        # _playlist_visible，否则关闭后状态仍是 True，控制栏列表按钮再点一次
        # 只是把它置 False（看似关不掉），要再点一次才重新显示。
        self.dock.visibilityChanged.connect(self._on_dock_visibility)

        self.i18n.languageChanged.connect(self._on_language_changed_tray)
        self.i18n.languageChanged.connect(lambda _: self.apply_appearance())
        self.metrics.scaleChanged.connect(lambda _: self.apply_appearance())

        self._load_channels()
        self._refresh_tasks()

    def _init_player(self) -> None:
        log_info(f"[启动] _init_player 执行，native_id={self.player_widget.native_id()}")
        ok = self.player.init(self.player_widget.native_id())
        if not ok:
            self._update_status(tr("播放内核未就绪") + ": libmpv-2.dll")
            log_error("[启动] _init_player 失败，libmpv 不可用")
        else:
            self.player.set_volume(self.settings.volume)
            # macOS 的 QOpenGLWidget.initializeGL 可能早于 mpv 实例创建。
            # 内核就绪后补建渲染上下文，否则文件能加载但画面不会显示。
            ensure = getattr(self.player_widget, "ensure_render_context", None)
            if callable(ensure):
                ensure()
            self._update_status(tr("未打开视频"))
            log_info("[启动] _init_player 成功")

    # ---------- 外观与同步 ----------
    def apply_appearance(self) -> None:
        # 语言切换只改文案，不应改动用户当前看到的播放列表宽度。
        # 只在语言真的变化时记录宽度；切换 UI 缩放时则允许抽屉跟随缩放重排。
        language_changed = getattr(self, "_applied_language", None) != self.settings.language
        self._applied_language = self.settings.language
        dock_width = (
            self.dock.width()
            if language_changed and self.dock.isVisible() and not self._fullscreen
            else None
        )
        app = QApplication.instance()
        apply_theme(app, self.settings.theme, self.metrics)
        self.metrics.apply_font(app)
        self.dock.set_stable_width(self.metrics.s(300))
        # 停靠态下 QMainWindow 按内容控件的尺寸提示分配宽度，会忽略抽屉自身的
        # sizeHint（实测普通窗口被撑到 361、最大化压到 210）。固定内容宽度，
        # 让普通窗口 / 最大化 / 全屏三种状态都稳定在 300。
        self.dock_contents.setFixedWidth(self.metrics.s(300))
        self.dock.setWindowTitle(tr("播放列表"))
        install_qt_translator(app, self.settings.language)
        self.setWindowTitle(tr("应用名称"))
        self.title_bar.apply_scale()
        self.control.apply_scale()
        self.title_bar.scale_label.setText(f"UI {self._scale_text()}")
        self.title_bar.scale_label.setToolTip(tr("缩放状态提示"))
        self.progress.setToolTip(tr("进度"))
        auto_retranslate(self)
        self._walk_retranslate(self)
        self._retranslate_menus()
        self.control.refresh_icons()
        self.osd.refresh_geometry()
        self.osd.update()
        self.control.effects_btn.setChecked(self.osd.isVisible())
        self._style_dock_close_button()
        if dock_width is not None:
            self._restore_dock_width(dock_width)
            # 布局可能在事件循环下一轮才按新 sizeHint 重排，再恢复一次保证宽度不变。
            QTimer.singleShot(0, lambda width=dock_width: self._restore_dock_width(width))

    def _restore_dock_width(self, width: int) -> None:
        """语言切换后恢复播放列表抽屉宽度（保留用户手动拖出的宽度）。"""
        if (width <= 0 or not self.dock.isVisible() or self._fullscreen
                or self.dock.width() == width):
            return
        self.dock.resize(width, self.dock.height())

    def _style_dock_close_button(self) -> None:
        """抽屉关闭按钮用纯白加粗 X（原生/普通亮色图标在深色标题栏上仍偏灰）。"""
        button = self.dock.findChild(QAbstractButton, "qt_dockwidget_closebutton")
        if button is None:
            return
        white = icon("close_bold", "#ffffff")
        button.setIcon(white)
        button.setIconSize(QSize(18, 18))
        # 明确各状态的图标，避免样式把 Normal 态图标置灰
        button.setToolTip(tr("关闭"))

    def _position_status_toast(self) -> None:
        """把状态浮层放在视频区下方居中。"""
        toast = getattr(self, "status_toast", None)
        if toast is None or not self.player_widget:
            return
        m = self.metrics
        w = self.player_widget.width()
        h = self.player_widget.height()
        if w <= 0 or h <= 0:
            return
        toast_w = min(w - m.s(24), m.s(560))
        toast_h = m.s(44)
        toast.setGeometry((w - toast_w) // 2, h - toast_h - m.s(12), toast_w, toast_h)

    def _scale_text(self) -> str:
        mode = tr("手动") if self.settings.ui_scale_mode == "manual" else tr("自动")
        return f"{mode} / {int(round(self.metrics.scale * 100))}%"

    def _retranslate_menus(self) -> None:
        # `_action()` 创建的 QAction parent 是主窗口，而非菜单栏 / 菜单，
        # 因此不能用 `_menubar.findChildren(QAction)`——那样只会命中菜单栏直属的
        # 菜单标题动作，所有一/二/三级菜单项都不会更新。改为遍历每个菜单的 actions()，
        # 递归覆盖子菜单，并用 source_text 属性取回源文案重新翻译。
        menus = [self._menubar, *self._menubar.findChildren(QMenu)]
        for menu in menus:
            source = menu.property("source_title")
            if source:
                menu.setTitle(tr(str(source)))
            for action in menu.actions():
                a_source = action.property("source_text")
                # 子菜单的入口 action 由 menu.setTitle 负责，此处跳过带子菜单的项
                if a_source and action.menu() is None:
                    action.setText(tr(str(a_source)))

    def _walk_retranslate(self, widget: QWidget) -> None:
        retranslate = getattr(widget, "retranslate", None)
        if callable(retranslate):
            try:
                retranslate()
            except Exception as exc:
                log_error(f"retranslate failed: {exc}")
        for child in widget.findChildren(QWidget):
            method = getattr(child, "retranslate", None)
            if callable(method):
                try:
                    method()
                except Exception:
                    pass

    # ---------- 播放 ----------
    def _open_files(self) -> None:
        paths, _ = get_open_files(
            self, tr("选择视频文件"), "",
            tr("媒体文件 (*.mp4 *.mkv *.mov *.avi *.ts *.flv *.webm *.m4v *.wmv *.m2ts *.mpg *.3gp "
            "*.aac *.mp3 *.flac *.wav);;所有文件 (*.*)"),
            self.metrics,
        )
        if paths:
            self._open_paths(paths)

    def _open_folder(self) -> None:
        path = get_existing_directory(self, tr("选择文件夹"), metrics=self.metrics)
        if not path:
            return
        try:
            names = sorted(os.listdir(path))
        except OSError as exc:
            log_error(f"[打开文件夹] 读取目录失败 {path}: {exc}")
            return
        self._open_paths([
            os.path.join(path, name) for name in names
            if os.path.splitext(name)[1].lower() in PlayerWidget.VIDEO_EXTS
        ])

    def queue_launch_files(self, paths: list[str]) -> None:
        """文件关联/命令行传入的文件先入队；内核就绪后再播放。

        libmpv 通过 QTimer.singleShot(0) 在事件循环首轮才初始化，若在主窗口
        show() 后立即 open()，内核尚未就绪会被直接忽略，只剩标题栏被设置。
        """
        log_info(f"[启动] 收到命令行文件 {len(paths)} 个，内核就绪={self.player.available}: {paths}")
        if self.player.available:
            log_info("[启动] 内核已就绪，立即打开")
            self._open_paths(paths)
        else:
            self._pending_launch_files.extend(paths)
            log_info(f"[启动] 内核未就绪，已入队等待 readyChanged: {self._pending_launch_files}")

    def _flush_pending_launch(self) -> None:
        paths = list(self._pending_launch_files)
        self._pending_launch_files.clear()
        if paths:
            log_info(f"[启动] readyChanged 后播放排队文件 {len(paths)} 个: {paths}")
            self._open_paths(paths)

    @staticmethod
    def _sibling_videos(paths: list[str]) -> list[str]:
        """打开视频时，把文件所在目录下的全部视频一起加入播放列表。

        列表按文件名顺序展示，当前播放文件不再置顶（仍由 highlight 高亮）。
        去重使用规范化绝对路径作为 key——正斜杠 / 与反斜杠 \\、大小写差异
        都指向同一文件，否则当前播放视频会被重复加入。
        """
        def key(p: str) -> str:
            return os.path.normcase(os.path.abspath(p))

        folders: list[str] = []
        for path in paths:
            if path and os.path.isfile(path):
                folder = os.path.dirname(os.path.abspath(path))
                if folder not in folders:
                    folders.append(folder)

        # 按目录、文件名顺序统一收集；用规范化 key 去重
        result: list[str] = []
        seen: set[str] = set()
        for folder in folders:
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                continue
            for name in names:
                full = os.path.join(folder, name)
                k = key(full)
                if (os.path.isfile(full)
                        and os.path.splitext(name)[1].lower() in PlayerWidget.VIDEO_EXTS
                        and k not in seen):
                    seen.add(k)
                    result.append(full)

        # 非本地路径（URL 等）无法归入目录扫描，原样追加在前，保证不丢失
        for path in paths:
            if path and not os.path.isfile(path) and key(path) not in seen:
                seen.add(key(path))
                result.append(path)
        return result

    def _on_files_dropped(self, paths: list[str]) -> None:
        """视频区拖放：视频照常打开；字幕仅在已有视频时添加，否则整体忽略。"""
        if not paths:
            return
        videos: list[str] = []
        subtitles: list[str] = []
        for path in paths:
            if os.path.splitext(path)[1].lower() in SUBTITLE_EXTS:
                subtitles.append(path)
            else:
                videos.append(path)
        # 同批拖入视频与字幕时，先切到新视频，再把字幕挂到新视频上。
        if videos:
            self._open_paths(videos)
            for path in subtitles:
                self.player.add_external_subtitle(path)
            return
        if not subtitles:
            return
        if self._has_media() and not self._stopped:
            for path in subtitles:
                self.player.add_external_subtitle(path)
            self._update_status(tr("已添加字幕"))
        # 没有打开视频时直接忽略字幕拖拽：不打开媒体、不新开窗口。

    def _open_m3u_files(self, paths: list[str], play: bool = True) -> None:
        """打开 m3u/m3u8：把频道加入普通播放列表并显示该列表。

        play=True（打开/拖放/文件关联）时打开播放列表并播放首个频道；
        play=False（仅加入列表）只加入播放列表，不切换面板也不播放。
        IPTV 面板与已保存频道不受影响。
        """
        # 每次打开 m3u/m3u8 都是一次新的列表：先清空旧播放列表，
        # 再载入本次选择的文件（多选时合并为一个新列表）。
        self.playlist_panel.clear()
        all_channels: list[Channel] = []
        imported, skipped = 0, 0
        for path in paths:
            result = parse_m3u(path)
            all_channels.extend(result.channels)
            imported += len(result.channels)
            skipped += len(result.skipped)
        self.playlist_panel.add_channels(all_channels)
        self.playlist = self.playlist_panel.paths
        if play:
            self._set_playlist_visible(True)
            self.dock_contents.setCurrentIndex(0)  # 普通播放列表
            if all_channels:
                self._play_channel(all_channels[0])
        self._update_status(
            f"{tr('成功')}: {imported} {tr('条')}, {tr('跳过')}: {skipped} {tr('条')}"
        )

    def _open_paths(self, paths: list[str], play: bool | None = True) -> None:
        if not paths:
            return
        # v1.1.0：打开 m3u/m3u8 文件时，把文件里的全部频道加入普通播放列表，
        # 打开播放列表并播放第一个频道；IPTV 面板不受影响。
        # 不再把 m3u 当作单个媒体路径交给 mpv（那样只能看第一个频道）。
        playlist_files = [
            p for p in paths
            if os.path.splitext(p)[1].lower() in (".m3u", ".m3u8") and os.path.isfile(p)
        ]
        if playlist_files:
            self._open_m3u_files(playlist_files, play=play is not False)
            remaining = [p for p in paths if p not in playlist_files]
            if not remaining:
                return
            paths = remaining
        had_media = bool(getattr(self, "_current_path", ""))
        # 播放目标始终是用户实际打开的第一个文件，与列表展示顺序无关
        target = paths[0]
        # 打开/拖放/文件关联（play=True）：先把旧列表（含 m3u 频道）清空，
        # 再刷新为本次视频所在目录的文件列表，避免残留上一份 m3u/视频列表。
        # play=None（播放列表「添加文件」）不清空、不扩展，只追加所选文件。
        if play is True:
            self.playlist_panel.clear()
        listing = self._sibling_videos(paths) if play is True else paths
        self.playlist_panel.add_paths(listing)
        self.playlist = self.playlist_panel.paths
        # play=True（打开/拖放）：无论当前是否已有视频都立即切换；
        # play=None（加入播放列表）：已有视频时只入列，空闲时才自动播放。
        if play is True or (play is None and not had_media):
            self._play_path(target)

    def _save_playback_position(self) -> None:
        """保存当前本地文件的播放位置；仅在开启设置且确实播放过时写入。"""
        if not self.settings.remember_position or not self._position_observed:
            return
        path = getattr(self, "_current_path", "")
        if not path or getattr(self, "_live", False) or not os.path.isfile(path):
            return
        state = self.player.state
        pos = max(0.0, float(state.time_pos or 0.0))
        duration = max(0.0, float(state.duration or 0.0))
        if duration > 0 and duration - pos <= 3.0:
            self.settings.clear_playback_position(path)
            log_info(f"[记忆位置] 已播完，清除记录: {os.path.basename(path)}")
            return
        if pos < 1.0:
            # 用户拖回开头后切换，视为从头开始，清掉旧记录
            self.settings.clear_playback_position(path)
            return
        self.settings.set_playback_position(path, pos)

    def _clear_playback_position(self) -> None:
        """播放自然结束时清除记录，使下次从头开始。"""
        path = getattr(self, "_current_path", "")
        if path and not getattr(self, "_live", False):
            self.settings.clear_playback_position(path)
            log_info(f"[记忆位置] 播放结束，清除记录: {os.path.basename(path)}")

    def _play_path(self, path: str) -> None:
        log_info(f"[打开] _play_path: {path}，内核就绪={self.player.available}")
        if not os.path.isfile(path):
            self._update_status(tr("文件不存在"))
            log_error(f"[打开] 文件不存在: {path}")
            return
        # 切换文件前先保存上一个文件的进度（此时 _current_path 仍是旧文件）
        self._save_playback_position()
        start_pos = 0.0
        if self.settings.remember_position:
            start_pos = self.settings.get_playback_position(path)
            if start_pos > 0:
                log_info(f"[记忆位置] 恢复 {os.path.basename(path)} 到 {start_pos:.1f}s")
        self._position_observed = False
        self._live = False
        self._stopped = False
        self._current_path = path
        self._osd_details = {}
        self.player_widget.set_has_media(True)
        self.control.set_has_media(True)
        self.player.open(path, start_pos=start_pos)
        self.playlist_panel.highlight(path)
        self.info_cache.probe_with_player(path, self.player)
        self.control.set_live(False)
        self.title_bar.set_media_name(os.path.basename(path))
        self._update_tray_tooltip()

    def _play_channel(self, channel: Channel) -> None:
        if not channel.enabled:
            return
        self._save_playback_position()
        self._position_observed = False
        self._live = True
        self._stopped = False
        self._current_path = channel.url
        self._osd_details = {}
        self.player_widget.set_has_media(True)
        self.control.set_has_media(True)
        self.player.open(channel.url, live=True)
        self.playlist_panel.highlight(channel.url)
        self.control.set_live(True)
        self.osd.set_info(self.player.state, channel.name, {})
        self.info_cache.probe_with_player(channel.url, self.player, live=True)
        self.title_bar.set_media_name(f"{tr('直播')} · {channel.name}")
        self._update_tray_tooltip()

    def _has_media(self) -> bool:
        """是否已打开媒体（视频/音频/直播）。控制栏禁用之外，菜单/快捷键也据此拦截空操作。"""
        return bool(getattr(self, "_current_path", ""))

    def _toggle_play(self) -> None:
        diag("槽._toggle_play", f"进入 has_media={self._has_media()} path={getattr(self, '_current_path', '')!r}")
        if not self._has_media():
            diag("槽._toggle_play", "被 _has_media() 拦截，直接返回")
            return
        self.player.play_pause()

    def _stop(self) -> None:
        self._save_playback_position()
        self.player.stop()
        self._stopped = True
        self.control.set_has_media(False)
        self.control.set_time(0, 0)
        self.title_bar.set_media_name("")
        self.progress.blockSignals(True)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.blockSignals(False)
        self._update_tray_tooltip()
        self._update_status(tr("停止"))

    def _rewind(self) -> None:
        if not self._has_media() or getattr(self, "_live", False):
            return
        self.player.seek(-self.settings.seek_step, absolute=False)

    def _forward(self) -> None:
        if not self._has_media() or getattr(self, "_live", False):
            return
        self.player.seek(self.settings.seek_step, absolute=False)

    def _toggle_mute(self) -> None:
        self.player.set_mute(not self.player.state.muted)

    def _apply_progress(self, pos: float, duration: float) -> None:
        """把播放位置/时长写入进度条；直播或未播放时锁在起点。拖拽时不打断用户操作。"""
        if self._scrubbing_active:
            diag_every("UI._apply_progress", f"被 scrubbing 拦截 pos={pos:.2f}", 2.0)
            return
        if self._live:
            self.progress.blockSignals(True)
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.progress.blockSignals(False)
            return
        # 以 0.1 秒为刻度，进度条范围与时长严格对应
        maximum = max(1, int(round(duration * 10))) if duration > 0 else 1
        self.progress.blockSignals(True)
        self.progress.setRange(0, maximum)
        self.progress.setValue(min(maximum, max(0, int(round(pos * 10)))))
        self.progress.blockSignals(False)

    def _on_time(self, pos: float, duration: float) -> None:
        diag_every("槽.timeChanged(observe)", f"pos={pos:.2f} dur={duration:.2f}", 2.0)
        if pos >= 1.0:
            self._position_observed = True
        self.control.set_time(pos, duration, self._live)
        self._apply_progress(pos, duration)

    def _apply_kernel_snapshot(self, pos: float, duration: float,
                               paused: bool, volume: int, muted: bool) -> None:
        """GUI 线程：用后台采样到的内核快照同步全部控制栏状态。

        v1.1.3 热修复「关进托盘再恢复后进度条/按钮/音量冻结」：所有状态来自
        后台线程直读内核（不经 observe 回调），observe 停摆也不影响；同步 IPC
        在后台线程完成，GUI 线程只做纯控件赋值，不会卡顿。
        """
        if not self._has_media() or getattr(self, "_stopped", False):
            diag_every(
                "槽.kernelSnapshot",
                f"被拦截 has_media={self._has_media()} stopped={getattr(self, '_stopped', False)} "
                f"pos={pos:.2f} paused={paused}",
                2.0,
            )
            return
        diag_every(
            "槽.kernelSnapshot",
            f"已应用 pos={pos:.2f} paused={paused} vol={volume} muted={muted}",
            2.0,
            key="ks_applied",
        )
        self.control.set_time(pos, duration, self._live)
        self.control.set_volume(volume, muted)
        self.control.set_playing(not paused)
        self._apply_progress(pos, duration)

    def _sync_progress_from_state(self) -> None:
        """兼容入口：托盘恢复后立即用后台缓存刷新一次（纯内存读，无阻塞）。

        真正周期刷新由 player.kernelSnapshot 信号驱动；这里仅为「恢复瞬间」
        提供一次即时同步，避免等下一个 200ms 采样周期。
        """
        if not self._has_media() or getattr(self, "_stopped", False):
            diag("槽.托盘恢复同步", f"被拦截 has_media={self._has_media()} stopped={getattr(self, '_stopped', False)}")
            return
        snapshot = self.player.cached_snapshot()
        if not snapshot:
            diag("槽.托盘恢复同步", "缓存快照为空 cached_snapshot()=None，无法同步")
            return
        pos, duration, paused, volume, muted = snapshot
        diag("槽.托盘恢复同步", f"进度兜底 pos={pos:.2f} paused={paused} vol={volume} muted={muted}（仅同步进度/时间）")
        # v1.1.5：兜底只负责「进度条/时间」——这本来就是它加进来的唯一目的。
        # 播放/静音/音量按钮状态由 observe 即时回调 + kernelSnapshot(200ms) 负责；
        # 这里若也重设按钮，会与点击后的即时反馈打架、造成图标反复跳动（v1.1.4
        # 诊断日志 #000842 抓到旧缓存把 pause 图标回写成 play）。
        self.control.set_time(pos, duration, self._live)
        self._apply_progress(pos, duration)

    def _sync_controls_from_snapshot(self, force_playing: bool = False) -> None:
        """托盘恢复专用：从内核缓存一次性回写全部控制栏状态。

        旧的 _sync_progress_from_state() 只回写时间和进度条，因为 v1.1.5 发现
        它会和点击后的即时反馈打架。但托盘恢复是一个完整的状态切换点，必须
        同时回写播放/静音/音量，否则「进托盘暂停、恢复续播」后按钮仍停在上一个
        状态。force_playing=True 用于续播已下发、后台缓存尚未追上内核的窗口期。
        """
        if not self._has_media() or getattr(self, "_stopped", False):
            diag("托盘.状态同步", "被拦截：无媒体或已停止")
            return
        snapshot = self.player.cached_snapshot()
        if not snapshot:
            diag("托盘.状态同步", "缓存快照为空，无法同步")
            return
        pos, duration, paused, volume, muted = snapshot
        if force_playing:
            paused = False
        diag(
            "托盘.状态同步",
            f"pos={pos:.2f} dur={duration:.2f} paused={paused} "
            f"vol={volume} muted={muted} force_playing={force_playing}",
        )
        self.control.set_time(pos, duration, self._live)
        self.control.set_volume(volume, muted)
        self.control.set_playing(not paused)
        self._apply_progress(pos, duration)

    def _diag_heartbeat(self) -> None:
        """诊断心跳（GUI 线程）：证明事件循环存活并输出各链路状态快照。

        全部为内存/控件属性读取，不做同步内核 IPC。若日志中此心跳停止，
        说明 GUI 线程被阻塞；若心跳在但采样 ticks 不变，说明后台线程停了；
        若内核快照在变但控件 icon/滑块不变，说明 UI 同步槽被拦截或未投递。
        """
        self._diag_tick_count += 1
        try:
            snap = self.player.cached_snapshot()
            ticks = getattr(self.player, "_diag_ticks", -1)
            errors = getattr(self.player, "_diag_errors", -1)
            thread = getattr(self.player, "_snapshot_thread", None)
            thread_alive = bool(thread and thread.is_alive())
            snap_txt = (
                "None" if not snap else
                f"pos={snap[0]:.2f} dur={snap[1]:.2f} paused={snap[2]} "
                f"vol={snap[3]} muted={snap[4]}"
            )
            diag(
                "心跳",
                f"#{self._diag_tick_count} visible={self.isVisible()} "
                f"has_media={self._has_media()} stopped={getattr(self, '_stopped', False)} "
                f"scrubbing={self._scrubbing_active} | "
                f"采样线程 alive={thread_alive} ticks={ticks} errors={errors} | "
                f"快照 {snap_txt} | "
                f"进度条 {self.progress.value()}/{self.progress.maximum()} "
                f"播放icon={self.control.play_btn._icon_name} "
                f"静音icon={self.control.mute_btn._icon_name} "
                f"滑块={self.control.volume_slider.value()}",
            )
        except Exception as exc:
            diag("心跳", f"心跳输出异常: {exc}")

    def _on_scrub_started(self) -> None:
        self._scrubbing_active = True

    def _on_scrub_finished(self) -> None:
        self._scrubbing_active = False
        if not self._has_media() or self.player.state.duration <= 0:
            # 未打开媒体 / 已停止 / 时长未知时点击进度条，不向 mpv 发送 seek。
            self.progress.blockSignals(True)
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.progress.blockSignals(False)
            return
        if self._live:
            self.progress.setValue(0)
            return
        value = self.progress.value() / 10.0
        self.player.seek(value, absolute=True)

    def _choose_speed(self, value: float) -> None:
        self.player.set_speed(value)
        action = self.speed_actions.get(value)
        if action is not None and not action.isChecked():
            action.setChecked(True)

    def _show_speed_menu(self) -> None:
        """右上角倍速徽标：就地弹出速度菜单，选中即生效。"""
        menu = QMenu(self)
        for action in self.speed_actions.values():
            menu.addAction(action)
        button = self.title_bar.speed_btn
        menu.exec(button.mapToGlobal(QPoint(0, button.height())))

    def _sync_speed_action(self, value: float) -> None:
        for speed, action in self.speed_actions.items():
            if abs(speed - value) < 1e-3:
                if not action.isChecked():
                    action.setChecked(True)
                return

    def _rescale_window(self, old_scale: float, new_scale: float) -> None:
        """UI 缩放变化时按比例调整窗口尺寸，视频/截图/录制输出不受影响。"""
        if abs(new_scale - old_scale) < 1e-6 or old_scale <= 0:
            return
        if self.isMaximized() or self._fullscreen:
            return
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        ratio = new_scale / old_scale
        width = int(round(self.width() * ratio))
        height = int(round(self.height() * ratio))
        width = max(self.minimumWidth(), width)
        height = max(self.minimumHeight(), height)
        if available is not None:
            width = min(width, available.width())
            height = min(height, available.height())
        self.resize(width, height)

    def _toggle_osd(self) -> None:
        """Tab 快捷键 / 右下角按钮统一入口，保持按钮选中态与浮层一致。"""
        self.osd.toggle()
        self.control.effects_btn.setChecked(self.osd.isVisible())

    def _on_playback_restarted(self) -> None:
        """mpv 重建视频表面后重新置顶 OSD，避免浮层被视频覆盖。"""
        if self.osd.isVisible():
            self.osd.raise_()
            self.osd.update()
        # 直播流首帧前轨道为空，首次探测会退到 ffprobe；首帧后 video-frame-info
        # 与 track-list 已就绪，重取一次让 Tab OSD / 属性窗口显示扫描方式。
        if getattr(self, "_live", False):
            self._reprobe_current_info()

    def _on_file_loaded(self, path: str) -> None:
        self.progress.set_chapters([], 0)
        # 每次加载新文件都重置字幕默认：主字幕第一条，次级字幕关闭。
        self.player.select_default_subtitle()
        if path and not self._live:
            self._current_path = path
            self.title_bar.set_media_name(os.path.basename(path))
        self._osd_details = {}
        self.osd.set_info(self.player.state, os.path.basename(path), {})

    def _on_end(self) -> None:
        self.control.set_playing(False)
        self._clear_playback_position()
        self._update_status(tr("播放结束"))

    def _on_error(self, message: str) -> None:
        self._update_status(message[:120])
        log_error(message)

    def _on_ready(self, ready: bool) -> None:
        if ready:
            self._update_status(tr("libmpv 就绪"))
            log_info("[启动] libmpv readyChanged(True)")
            if self._render_ready:
                self._flush_pending_launch()

    def _on_render_ready(self) -> None:
        """macOS 的 OpenGL 渲染上下文就绪后才允许播放命令行传入的文件。"""
        self._render_ready = True
        if self.player.available:
            self._flush_pending_launch()

    def _on_state(self, state) -> None:
        details = getattr(self, "_osd_details", {})
        self.osd.set_info(state, os.path.basename(self._current_path), details)

    def _reprobe_current_info(self) -> None:
        """轨道/字幕就绪后再刷新一次，避免首次 open 时 track-list 为空导致字幕缺失。

        用单次定时器做防抖：视频/音频/字幕轨道会先后到达，取最后一次为准。
        """
        path = getattr(self, "_current_path", "")
        if not path:
            return
        timer = getattr(self, "_info_reprobe_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._do_reprobe)
            self._info_reprobe_timer = timer
        # 等 mpv 把 track-list / chapter-list 全部填充完成
        timer.start(150)

    def _do_reprobe(self) -> None:
        path = getattr(self, "_current_path", "")
        if not path:
            return
        self.info_cache.invalidate(path)
        self.info_cache.probe_with_player(path, self.player, live=self._live)

    def _on_info_ready(self, info: MediaInfo) -> None:
        current = getattr(self, "_current_path", "") or ""
        incoming = getattr(info, "path", "") or ""
        if current and incoming and incoming != current:
            same = False
            try:
                same = (
                    os.path.normcase(os.path.abspath(incoming))
                    == os.path.normcase(os.path.abspath(current))
                )
            except (OSError, ValueError):
                same = False
            if not same:
                # 旧媒体的异步探测结果晚到：忽略，不能用它覆盖当前界面信息。
                return
        self._last_media_info = info
        # 章节刻度必须与进度条 range 使用同一时基（mpv 的 duration，单位秒）。
        # 若信息源时长异常，退回进度条当前 range 换算，避免刻度全部挤在左端。
        chapter_duration = float(getattr(self.player.state, "duration", 0) or 0)
        if chapter_duration <= 0:
            chapter_duration = float(info.duration or 0)
        if chapter_duration <= 0 and self.progress.maximum() > 0:
            chapter_duration = self.progress.maximum() / 10.0
        self.progress.set_chapters(info.chapters, chapter_duration)
        videos = [s for s in info.streams if s.codec_type == "video"]
        audios = [s for s in info.streams if s.codec_type == "audio"]
        vcodec = codec_label(videos[0].codec_name) if videos else "--"
        acodec = codec_label(audios[0].codec_name) if audios else "--"
        self.control.set_codecs(vcodec, acodec)
        from ..core.media_info import format_size

        def _pretty_fps(value: str) -> str:
            try:
                if "/" in value:
                    num, den = value.split("/", 1)
                    fps = float(num) / float(den)
                else:
                    fps = float(value)
                return f"{fps:.3f}" if fps else value
            except (TypeError, ValueError, ZeroDivisionError):
                return value or "--"

        video = videos[0] if videos else None
        audio = audios[0] if audios else None
        vp = info.video_params or {}
        vraw = (video.raw if video else {}) or {}
        araw = (audio.raw if audio else {}) or {}
        vbitrate = str(getattr(video, "bit_rate", "") or vraw.get("demux-bitrate", ""))
        abitrate = str(getattr(audio, "bit_rate", "") or araw.get("demux-bitrate", ""))
        def _kbps(value: str) -> str:
            try:
                return f"{int(float(value) / 1000)} kb/s" if float(value) else "--"
            except (TypeError, ValueError):
                return "--"

        def _aspect(stream) -> str:
            from math import gcd

            if not stream or not stream.width or not stream.height:
                return ""
            divisor = gcd(stream.width, stream.height)
            return f"{stream.width // divisor}:{stream.height // divisor}"

        details = {
            "video_codec": vcodec,
            "audio_codec": acodec,
            "resolution": f"{video.width}x{video.height}" if video and video.width else "--",
            "fps": _pretty_fps(video.r_frame_rate if video else ""),
            "pix_fmt": video.pix_fmt if video else "--",
            "sample_rate": audio.sample_rate if audio else "--",
            "channels": str(audio.channels) if audio else "--",
            "format": info.format_name or "--",
            "size": format_size(info.size),
            "duration": info.duration,
            "overall_bitrate": _kbps(info.overall_bitrate),
            "video_bitrate": _kbps(vbitrate),
            "audio_bitrate": _kbps(abitrate),
            "scan": getattr(info, "scan_type", "") or "--",
            "aspect": vp.get("aspect-name", "") or _aspect(video) or "--",
            "colormatrix": str(vp.get("colormatrix", "") or "").upper() or "--",
            "sub_count": str(len([s for s in info.streams if s.codec_type == "sub"])),
            "chapter_count": str(len(info.chapters)),
        }
        self._osd_details = details
        self.osd.set_info(self.player.state, info.name, details)
        properties = getattr(self, "_properties_dialog", None)
        if properties is not None and properties.isVisible():
            properties.set_info(info)

    def _update_track_menus(self, tracks: dict) -> None:
        self._current_tracks = tracks
        # QAction.triggered 会透传一个 checked 布尔参数，所有回调都保留该形参，
        # 否则 PySide 因签名不匹配而不调用（曾导致音轨/字幕选择点击无反应）。
        self.audio_menu.clear()
        audio_group = QActionGroup(self.audio_menu)
        audio_group.setExclusive(True)
        disable_audio = self._action(
            "禁用音频", lambda checked=False: self.player.set_audio_track(0), checkable=True
        )
        disable_audio.setProperty("track_id", 0)
        audio_group.addAction(disable_audio)
        self.audio_menu.addAction(disable_audio)
        for track in tracks.get("audio", []):
            act = self._action(
                track.label(),
                lambda checked=False, index=track.index: self.player.set_audio_track(index),
                checkable=True,
            )
            act.setProperty("track_id", track.index)
            audio_group.addAction(act)
            self.audio_menu.addAction(act)
        self.audio_menu.addSeparator()
        self.audio_menu.addAction(self._action("添加外部音轨", lambda checked=False: self._add_audio()))

        self.sub_menu.clear()
        sub_group = QActionGroup(self.sub_menu)
        sub_group.setExclusive(True)
        disable_sub = self._action(
            "关闭字幕", lambda checked=False: self.player.set_subtitle_track(0), checkable=True
        )
        disable_sub.setProperty("track_id", 0)
        sub_group.addAction(disable_sub)
        self.sub_menu.addAction(disable_sub)
        for track in tracks.get("sub", []):
            act = self._action(
                track.label(),
                lambda checked=False, index=track.index: self.player.set_subtitle_track(index),
                checkable=True,
            )
            act.setProperty("track_id", track.index)
            sub_group.addAction(act)
            self.sub_menu.addAction(act)
        self.sub_menu.addSeparator()
        # 次级字幕：复用同一批字幕轨道，由 libmpv 渲染在视频上方。
        self.secondary_sub_menu = self._menu(self.sub_menu, "次级字幕")
        secondary_group = QActionGroup(self.secondary_sub_menu)
        secondary_group.setExclusive(True)
        disable_secondary = self._action(
            "关闭次级字幕",
            lambda checked=False: self.player.set_secondary_subtitle_track(0),
            checkable=True,
        )
        disable_secondary.setProperty("secondary_track_id", 0)
        secondary_group.addAction(disable_secondary)
        self.secondary_sub_menu.addAction(disable_secondary)
        for track in tracks.get("sub", []):
            act = self._action(
                track.label(),
                lambda checked=False, index=track.index: self.player.set_secondary_subtitle_track(index),
                checkable=True,
            )
            act.setProperty("secondary_track_id", track.index)
            secondary_group.addAction(act)
            self.secondary_sub_menu.addAction(act)
        self.secondary_sub_menu.addSeparator()
        self.secondary_sub_menu.addAction(self._action(
            "添加外部次级字幕", lambda checked=False: self._add_subtitle(secondary=True)
        ))
        self.sub_menu.addSeparator()
        self.sub_menu.addAction(self._action("添加外部字幕", lambda checked=False: self._add_subtitle()))
        # 立即刷新选中态；菜单展开时再刷新一次以反映播放器内部切换。
        self._refresh_track_checks()

    def _refresh_track_checks(self) -> None:
        """按 mpv 当前 aid/sid 勾选对应音轨/字幕项，禁用项在 id=0 时勾选。"""
        cur_audio = self.player.current_audio_track()
        found_audio = False
        for act in self.audio_menu.actions():
            if not act.isCheckable():
                continue
            track_id = int(act.property("track_id") or 0)
            checked = track_id == cur_audio
            if checked:
                found_audio = True
            act.setChecked(checked)
        if not found_audio:
            # 当前 id 不在列表中（如切换文件瞬间）：勾选“禁用音频”
            for act in self.audio_menu.actions():
                if act.isCheckable() and int(act.property("track_id") or 0) == 0:
                    act.setChecked(True)
                    break

        cur_sub = self.player.current_subtitle_track()
        found_sub = False
        for act in self.sub_menu.actions():
            if not act.isCheckable():
                continue
            track_id = int(act.property("track_id") or 0)
            checked = track_id == cur_sub
            if checked:
                found_sub = True
            act.setChecked(checked)
        if not found_sub:
            for act in self.sub_menu.actions():
                if act.isCheckable() and int(act.property("track_id") or 0) == 0:
                    act.setChecked(True)
                    break

        cur_secondary = self.player.current_secondary_subtitle_track()
        found_secondary = False
        for act in self.secondary_sub_menu.actions():
            if not act.isCheckable():
                continue
            track_id = int(act.property("secondary_track_id") or 0)
            checked = track_id == cur_secondary
            if checked:
                found_secondary = True
            act.setChecked(checked)
        if not found_secondary:
            for act in self.secondary_sub_menu.actions():
                if act.isCheckable() and int(act.property("secondary_track_id") or 0) == 0:
                    act.setChecked(True)
                    break

    # ---------- 轨道 / 截图 ----------
    def _add_audio(self) -> None:
        paths, _ = get_open_files(
            self, tr("添加外部音轨"), "",
            tr("音频 (*.aac *.mp3 *.m4a *.flac *.wav *.ogg *.opus *.wma);;所有文件 (*.*)"),
            self.metrics,
        )
        path = paths[0] if paths else ""
        if path:
            self.player.add_external_audio(path)

    def _add_subtitle(self, secondary: bool = False) -> None:
        title = "添加外部次级字幕" if secondary else "添加外部字幕"
        paths, _ = get_open_files(
            self, tr(title), "",
            tr("字幕 (*.srt *.ass *.ssa *.vtt *.sup);;所有文件 (*.*)"),
            self.metrics,
        )
        path = paths[0] if paths else ""
        if path:
            self.player.add_external_subtitle(path, secondary=secondary)

    def _single_snapshot(self) -> None:
        from ..core.screenshot import _stamp, single_snapshot

        name = os.path.splitext(os.path.basename(self._current_path))[0] or "snapshot"
        name = "".join(c for c in name if c not in '\\/:*?"<>|')
        # 默认文件名按设置里的截图格式（png/jpg/webp/bmp）；用户在保存对话框
        # 里改了后缀时以用户输入的后缀为准。核心检测到时间戳后不会重复添加。
        fmt = self.settings.screenshot_format
        default = f"{name}_snapshot_{_stamp()}.{fmt}"
        path, _ = get_save_file(
            self, tr("选择保存位置"), os.path.join(user_data_root(), default),
            tr("图片 (*.png *.jpg *.webp *.bmp)"), self.metrics,
        )
        if path:
            saved = single_snapshot(self.player, path, True, fmt)
            if saved:
                self._update_status(f"{tr('完成')}: {saved}")
            else:
                self._update_status(tr("保存失败"))

    def _thumbnail(self) -> None:
        if not self.player.available:
            self._on_error(tr("播放内核未就绪"))
            return
        dialog = ThumbnailDialog(
            self.metrics, self.player, self, fmt=self.settings.screenshot_format
        )
        dialog.exec()

    def _continuous(self) -> None:
        if not self.player.available:
            self._on_error(tr("播放内核未就绪"))
            return
        dialog = ContinuousDialog(
            self.metrics, self.player, self, fmt=self.settings.screenshot_format
        )
        dialog.exec()

    # ---------- IPTV ----------
    def _load_channels(self) -> None:
        from ..core.iptv_store import ChannelStore

        channels = ChannelStore().load_channels()
        self.iptv_panel.set_channels(channels)

    def _save_channels(self, channels: list[Channel]) -> None:
        from ..core.iptv_store import ChannelStore

        ChannelStore().save_channels(channels)
        self._update_status(f"{tr('频道名称')}: {len(channels)}")

    def _open_iptv_url(self) -> None:
        url, ok = TextInputDialog.get_text(
            self, "IPTV", "URL", metrics=self.metrics
        )
        if ok and url.strip():
            self._play_channel(Channel(name=url.strip(), url=url.strip()))

    def _import_channels(self) -> None:
        paths, _ = get_open_files(
            self, tr("导入频道列表"), "", tr("M3U (*.m3u *.m3u8);;所有文件 (*.*)"),
            self.metrics,
        )
        if paths:
            self._import_paths(paths)

    def _import_paths(self, paths: list[str]) -> None:
        from ..core.iptv_store import ChannelStore

        channels = list(self.iptv_panel._channels)
        imported, skipped = 0, 0
        for path in paths:
            result = parse_m3u(path)
            channels.extend(result.channels)
            imported += len(result.channels)
            skipped += len(result.skipped)
        ChannelStore().save_channels(channels)
        self.iptv_panel.set_channels(channels)
        QMessageBox.information(
            self, tr("提示"), f"{tr('成功')}: {imported} {tr('条')}, {tr('跳过')}: {skipped} {tr('条')}"
        )

    def _export_channels_to(self, path: str) -> None:
        ok = export_m3u(path, self.iptv_panel._channels)
        QMessageBox.information(
            self, tr("提示"), tr("完成") if ok else tr("保存失败")
        )

    def _export_channels(self) -> None:
        path, _ = get_save_file(
            self, tr("导出频道列表"), os.path.join(user_data_root(), "channels.m3u"),
            tr("M3U (*.m3u)"), self.metrics,
        )
        if path:
            self._export_channels_to(path)

    def _edit_channel(self, channel: Channel) -> None:
        name, ok = TextInputDialog.get_text(
            self, tr("编辑频道"), tr("频道名称"), channel.name, self.metrics
        )
        if not ok or not name.strip():
            return
        url, ok = TextInputDialog.get_text(
            self, tr("编辑频道"), "URL", channel.url, self.metrics
        )
        if not ok or not url.strip():
            return
        if not valid_stream_url(url):
            QMessageBox.warning(self, tr("提示"), tr("请输入有效的频道地址"))
            return
        group, ok = TextInputDialog.get_text(
            self, tr("编辑频道"), tr("分组"), channel.group, self.metrics
        )
        if not ok:
            return
        updated = Channel(name=name.strip(), url=url.strip(), group=group.strip() or "默认分组",
                          logo=channel.logo, note=channel.note, enabled=channel.enabled)
        self.iptv_panel.apply_channel_edit(channel, updated)

    def _new_task(self, channel: Optional[Channel] = None) -> None:
        if not isinstance(channel, Channel):
            channel = None  # 兼容 QAction 传参
        dialog = RecordDialog(self.settings, self.iptv_panel._channels,
                              self.metrics, channel=channel, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values
        selected = next(
            (c for c in self.iptv_panel._channels if c.name == values["name"]), None
        )
        if selected is None:
            selected = Channel(name=values["name"], url=values["url"])
        task, error = self.recorder.add_task(
            selected, values["content"], values["start_time"], values["end_time"],
            values["record_dir"], values["record_format"],
            frequency=values.get("frequency", "once"),
            weekdays=values.get("weekdays", ""),
            custom_dates=values.get("custom_dates", ""),
            time_start=values.get("time_start", ""),
            time_end=values.get("time_end", ""),
        )
        if error:
            QMessageBox.warning(self, tr("错误"), tr(error))
        else:
            self._refresh_tasks()

    def _task_stop(self, task_id: str) -> None:
        task = self.recorder.find(task_id)
        if task is None:
            return
        if task.status != TaskStatus.RECORDING.value:
            QMessageBox.warning(self, tr("提示"), tr("只有录制中的任务才能停止"))
            return
        error = self.recorder.stop_task(task_id)
        if error:
            QMessageBox.warning(self, tr("提示"), error)

    def _task_cancel(self, task_id: str) -> None:
        error = self.recorder.cancel_task(task_id)
        if error:
            QMessageBox.warning(self, tr("提示"), error)

    def _task_edit(self, task_id: str) -> None:
        task = self.recorder.find(task_id)
        if task is None:
            return
        dialog = RecordDialog(self.settings, self.iptv_panel._channels,
                              self.metrics, task=task, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dict(dialog.values)
        # 对话框用 name 表示频道名，内核字段为 channel。
        values["channel"] = values.pop("name", task.channel)
        error = self.recorder.update_task(task_id, **values)
        if error:
            QMessageBox.warning(self, tr("提示"), tr(error))

    def _task_delete(self, task_id: str) -> None:
        error = self.recorder.remove_task(task_id)
        if error:
            QMessageBox.warning(self, tr("提示"), error)

    def _task_delete_selected(self, task_ids: list[str]) -> None:
        """批量删除勾选任务；录制中的任务由内核拒绝，跳过并提示。"""
        skipped: list[str] = []
        errors: list[str] = []
        for task_id in task_ids:
            task = self.recorder.find(task_id)
            if task is None:
                continue
            if task.status == TaskStatus.RECORDING.value:
                skipped.append(task.channel)
                continue
            error = self.recorder.remove_task(task_id)
            if error:
                errors.append(error)
        if skipped:
            QMessageBox.warning(
                self, tr("提示"),
                f"{tr('录制中的任务已跳过')}：{', '.join(skipped)}",
            )
        elif errors:
            QMessageBox.warning(self, tr("提示"), errors[0])

    def _task_open_file(self, task_id: str) -> None:
        """按输出目录 + 文件名拼接完整路径后打开（列表里只展示文件名）。"""
        task = self.recorder.find(task_id)
        if not task or not task.output:
            return
        directory = os.path.dirname(task.output) or task.record_dir
        filename = os.path.basename(task.output)
        full_path = os.path.join(directory, filename) if directory and filename else task.output
        if os.path.isfile(full_path):
            self._open_folder_of(full_path, open_file=True)

    def _task_open_dir(self, task_id: str) -> None:
        """打开任务目录：任何任务都可用，无输出文件时回退到任务/全局录制目录。"""
        task = self.recorder.find(task_id)
        if not task:
            return
        target = os.path.dirname(task.output) if task.output else ""
        target = target or task.record_dir or self.settings.record_dir
        if not target:
            self._update_status(tr("文件不存在"))
            return
        try:
            os.makedirs(target, exist_ok=True)
        except OSError:
            pass
        self._open_folder_of(target)

    def _open_folder_of(self, path: str, open_file: bool = False) -> None:
        if not os.path.exists(path):
            self._update_status(tr("文件不存在"))
            return
        # 传入的 path 可能本身就是目录（任务录制目录），此时不应再取父目录。
        target = path if open_file or os.path.isdir(path) else os.path.dirname(path)
        if sys.platform.startswith("win"):
            os.startfile(target)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target])

    def _refresh_tasks(self) -> None:
        self.tasks_dialog.set_tasks(list(self.recorder.tasks))

    def _show_record_tasks(self) -> None:
        """IPTV → 显示录制任务：打开独立任务列表窗口。"""
        self._refresh_tasks()
        self.tasks_dialog.exec()

    def _on_task_changed(self, task_id: str) -> None:
        self._refresh_tasks()

    # ---------- 右键菜单 ----------
    def _fill_context_track_menu(self, menu: QMenu, kind: str, current_id: int,
                                 setter, disable_text: str) -> None:
        """给右键菜单的轨道子菜单填入互斥选项，勾选态取自 libmpv 当前值。"""
        group = QActionGroup(menu)
        group.setExclusive(True)
        disable = self._action(
            disable_text, lambda checked=False, s=setter: s(0), checkable=True
        )
        group.addAction(disable)
        menu.addAction(disable)
        for track in self._current_tracks.get(kind, []):
            action = self._action(
                track.label(),
                lambda checked=False, index=track.index, s=setter: s(index),
                checkable=True,
            )
            group.addAction(action)
            menu.addAction(action)
            action.setChecked(track.index == current_id)
        disable.setChecked(current_id == 0)

    def _build_context_menu(self) -> QMenu:
        """构造视频区域右键菜单：常用播放、轨道、视图、截图入口。"""
        menu = QMenu(self)
        menu.setObjectName("videoContextMenu")

        def add(text: str, slot, shortcut: str = "") -> QAction:
            action = menu.addAction(tr(text))
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(lambda _checked=False, s=slot: s())
            return action

        add("播放 / 暂停", self._toggle_play)
        add("停止", self._stop)
        menu.addSeparator()
        add("快退", self._rewind)
        add("快进", self._forward)
        menu.addSeparator()
        # 播放速度：复用菜单栏与右上角倍速徽标同一组 QAction，勾选态自动同步。
        speed_menu = menu.addMenu(tr("播放速度"))
        for action in self.speed_actions.values():
            speed_menu.addAction(action)
        menu.addSeparator()
        # 轨道：与菜单栏「轨道」同源，直接复用 libmpv 的 track-list 与当前 aid/sid。
        track_menu = menu.addMenu(tr("轨道"))
        audio_menu = track_menu.addMenu(tr("音轨"))
        self._fill_context_track_menu(
            audio_menu, "audio", self.player.current_audio_track(),
            self.player.set_audio_track, "禁用音频"
        )
        audio_menu.addSeparator()
        audio_menu.addAction(self._action("添加外部音轨", self._add_audio))

        sub_menu = track_menu.addMenu(tr("字幕"))
        self._fill_context_track_menu(
            sub_menu, "sub", self.player.current_subtitle_track(),
            self.player.set_subtitle_track, "关闭字幕"
        )
        secondary_menu = sub_menu.addMenu(tr("次级字幕"))
        self._fill_context_track_menu(
            secondary_menu, "sub", self.player.current_secondary_subtitle_track(),
            self.player.set_secondary_subtitle_track, "关闭次级字幕"
        )
        secondary_menu.addSeparator()
        secondary_menu.addAction(self._action(
            "添加外部次级字幕", lambda checked=False: self._add_subtitle(secondary=True)
        ))
        sub_menu.addSeparator()
        sub_menu.addAction(self._action("添加外部字幕", self._add_subtitle))
        menu.addSeparator()
        add("全屏", self._toggle_fullscreen)
        add("播放列表", self._toggle_playlist_dock)
        add("录制任务", self._show_record_tasks)
        add("属性信息", self._show_properties)
        menu.addSeparator()
        shots = menu.addMenu(tr("截图"))
        for label, slot in (
            ("单张截图", self._single_snapshot),
            ("缩略图", self._thumbnail),
            ("连续截图", self._continuous),
        ):
            action = shots.addAction(tr(label))
            action.triggered.connect(lambda _checked=False, s=slot: s())
        return menu

    def _show_context_menu(self, global_pos) -> None:
        menu = self._build_context_menu()
        menu.exec(global_pos)
        menu.deleteLater()

    # ---------- 对话框 ----------
    def _show_properties(self) -> None:
        self._show_properties_for(self._current_path)

    def _show_properties_for(self, path: str) -> None:
        dialog = getattr(self, "_properties_dialog", None)
        if dialog is None or not dialog.isVisible():
            dialog = PropertiesDialog(
                self.metrics, lambda: self.player.snapshot_state(),
                lambda: self._last_media_info, self
            )
            self._properties_dialog = dialog
        dialog.show()
        dialog.raise_()
        info = self.info_cache.get(path)
        if info:
            dialog.set_info(info)
        else:
            self.info_cache.probe_with_player(path, self.player, live=self._live)

    def _show_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self.metrics, self)
        dialog.applied.connect(self._on_settings_applied)
        dialog.exec()

    def _show_cache_cleanup(self) -> None:
        """设置 → 缓存清理：手动查看并清理 cxp_ 残留缓存。"""
        from .cleanup_dialog import CleanupDialog
        CleanupDialog("cache", self.metrics, self).exec()

    def _show_log_cleanup(self) -> None:
        """设置 → 日志清理：手动查看并清理 log 目录下的日志。"""
        from .cleanup_dialog import CleanupDialog
        CleanupDialog("log", self.metrics, self).exec()

    def _on_settings_applied(self) -> None:
        """设置确认后：切换全局语言并重算缩放，同步主题、图标等全部界面。"""
        removed = init_loggers(self.settings.log_retention_days)
        if removed:
            log_info(f"[日志] 清理 {removed} 个超过 {self.settings.log_retention_days} 天的日志文件")
        init_i18n(self.settings.language)
        self.i18n = i18n()
        old_scale = self.metrics.scale
        self.metrics.recompute()
        self.apply_appearance()
        self._rescale_window(old_scale, self.metrics.scale)
        self._position_status_toast()

    # ---------- 在线更新（v1.0.8） ----------
    def _check_update(self) -> None:
        """帮助 → 更新：打开更新弹窗，显示版本 / GitHub 地址 / 检查更新。"""
        from .update_dialog import UpdateDialog

        dialog = UpdateDialog(self.metrics, self)
        dialog.exec()

    def _about(self) -> None:
        from PySide6.QtWidgets import QDialog

        dialog = QDialog(self)
        set_window_icon(dialog)
        dialog.setWindowTitle(tr("关于"))
        dialog.setMinimumWidth(self.metrics.s(400))
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(self.metrics.s(24), self.metrics.s(20),
                                  self.metrics.s(24), self.metrics.s(18))
        layout.setSpacing(self.metrics.s(8))

        logo = QLabel()
        logo.setPixmap(app_pixmap(self.metrics.s(64)))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name = QLabel(tr("应用名称"))
        name.setObjectName("titleText")
        name.setProperty("source_text", "应用名称")
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        version = QLabel(APP_VERSION)
        version.setObjectName("versionText")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark_dynamic(version)
        text = QLabel(tr("关于文本").format(version=APP_VERSION)
                      + "\n\nPySide6 · libmpv · FFmpeg\nLGPL")
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        ok = compact_button(QPushButton(tr("确定")), self.metrics)
        ok.setObjectName("primaryButton")
        ok.clicked.connect(dialog.accept)
        buttons = centered_buttons(ok)

        layout.addWidget(logo)
        layout.addWidget(name)
        layout.addWidget(version)
        layout.addWidget(text)
        layout.addLayout(buttons)
        lock_dialog_size(dialog)
        dialog.exec()

    # ---------- 窗口与快捷键 ----------
    def _on_video_size(self, width: int, height: int) -> None:
        """视频分辨率就绪：锁定宽高比，并按真实分辨率调整窗口（超屏则最大化）。

        本地文件、在线播放与 IPTV 频道最终都经 mpv 的 video-params 触发此回调，
        因此三类播放共用同一套窗口适配逻辑。
        """
        if width <= 0 or height <= 0:
            return
        aspect = width / float(height)
        self._video_aspect = aspect
        self._aspect_locked = True
        log_info(f"[窗口] 视频显示尺寸 {width}x{height} 比例 {aspect:.4f}")
        if self._fullscreen:
            return
        self.fit_window_to_video(width, height)

    def fit_window_to_video(self, width: int, height: int) -> None:
        """按视频真实分辨率设置窗口，物理像素先按屏幕 DPI 换算后比较可用区。

        mpv 报告的 dw/dh 是视频的物理像素；Qt 的窗口几何是设备无关的逻辑像素。
        在 2560x1440 / 125% 缩放下，逻辑可用区只有 2048x1112，若直接拿 1920x1080
        与逻辑区比较会误判为“超屏”而最大化。除以 devicePixelRatio 后，视频区按
        1:1 物理像素显示，1920x1080 视频在 1440p 屏幕上就能正常开窗。
        """
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        dpr = float(screen.devicePixelRatio() or 1.0)
        if dpr <= 0:
            dpr = 1.0
        # 视频区之外的固定尺寸：标题栏 + 菜单栏 + 进度条 + 控制栏（右侧抽屉如显示也计入）
        chrome_h = max(0, self.height() - self.player_widget.height())
        chrome_w = max(0, self.width() - self.centralWidget().width())
        video_w = max(1, int(round(width / dpr)))
        video_h = max(1, int(round(height / dpr)))
        win_w = video_w + chrome_w
        win_h = video_h + chrome_h
        # 换算后的视频真实尺寸（含界面 chrome）仍超出屏幕可用区域时才最大化
        if win_w > avail.width() or win_h > avail.height():
            if not self.isMaximized():
                self.showMaximized()
                log_info(f"[窗口] 视频 {width}x{height} 超出屏幕可用区，最大化")
            return
        if self.isMaximized():
            self.showNormal()
        win_w = max(self.minimumWidth(), win_w)
        win_h = max(self.minimumHeight(), win_h)
        # 以原窗口中心为锚点重设位置
        center = self.geometry().center()
        x = center.x() - win_w // 2
        y = center.y() - win_h // 2
        x = max(avail.left(), min(x, avail.right() - win_w))
        y = max(avail.top(), min(y, avail.bottom() - win_h))
        self.setGeometry(x, y, win_w, win_h)
        log_info(f"[窗口] 按视频真实分辨率重排: {win_w}x{win_h} "
                 f"video={video_w}x{video_h}/{width}x{height} dpr={dpr:.2f}")

    # ---------- 无边框窗口缩放/移动（Qt 事件过滤器） ----------
    def eventFilter(self, obj, event):  # noqa: N802
        """四边/四角拖拽缩放，以及视频区/下方工具栏拖拽移动窗口。

        只处理鼠标指针落在主窗口范围内的事件；子控件事件向上传播时同样可见。
        最小化/最大化/全屏时禁用，避免与系统窗口管理冲突。
        """
        if self._fullscreen:
            if event.type() == QEvent.Type.MouseMove:
                self._update_fullscreen_overlays(event.globalPosition().toPoint())
            return False
        if self.isMaximized() or self.isMinimized():
            return False
        etype = event.type()
        # 缩放拖拽中：鼠标可能移出窗口，先于归属过滤处理，避免中断
        if etype == QEvent.Type.MouseMove and self._resize_edge:
            self._resize_by_drag(event.globalPosition().toPoint())
            return True
        if etype == QEvent.Type.MouseButtonRelease and self._resize_edge:
            self._resize_edge = ""
            self._resize_origin = None
            self.unsetCursor()
            return True
        # 移动拖拽中：同样先处理，保证鼠标移出窗口后仍能跟随。
        # 但弹出菜单等窗口不属于本窗口，其鼠标事件不能吞掉，否则菜单无法交互。
        if (etype == QEvent.Type.MouseMove and self._move_dragging
                and (obj is self or (isinstance(obj, QWidget) and self.isAncestorOf(obj)))):
            pos = event.globalPosition().toPoint()
            dx = pos.x() - self._move_global.x()
            dy = pos.y() - self._move_global.y()
            if not self._move_active and abs(dx) + abs(dy) > self.metrics.s(4):
                self._move_active = True
            if self._move_active:
                if not (event.buttons() & Qt.MouseButton.LeftButton):
                    self._move_dragging = False
                    self._move_active = False
                    return False
                self.move(self._move_origin + QPoint(dx, dy))
                return True
        if etype == QEvent.Type.MouseButtonRelease and self._move_dragging:
            self._move_dragging = False
            self._move_active = False
            # 不吞掉 release，保留子控件正常的点击/双击行为
        # 全局过滤器会收到所有窗口/弹窗的事件，只处理本窗口及其子控件。
        if obj is not self and not (isinstance(obj, QWidget) and self.isAncestorOf(obj)):
            return False
        if etype == QEvent.Type.MouseMove:
            self._update_resize_cursor(event.globalPosition().toPoint())
        elif etype == QEvent.Type.MouseButtonPress:
            # 按钮不触发缩放/移动（右上角窗口按钮、倍速徽标等）
            if isinstance(obj, QPushButton):
                return False
            pos = event.globalPosition().toPoint()
            if event.button() == Qt.MouseButton.LeftButton:
                edge = self._edge_at(pos)
                if edge:
                    self._resize_edge = edge
                    self._resize_origin = QRect(self.geometry())
                    self._resize_global = QPoint(pos)
                    # 按下时固定非视频区高度，避免拖动中布局实时变化导致比例累积误差
                    self._resize_chrome_h = max(0, self.height() - self.player_widget.height())
                    return True
                if self._move_drag_source(obj):
                    self._move_dragging = True
                    self._move_active = False
                    self._move_origin = self.pos()
                    self._move_global = QPoint(pos)
        return False

    def _move_drag_source(self, obj) -> bool:
        """判断控件是否属于可拖拽移动窗口的区域（视频区/菜单栏/下方工具栏）。"""
        if not isinstance(obj, QWidget):
            return False
        # 交互控件保持自身行为（按钮、滑块、输入框、下拉框、滚动条）
        if isinstance(obj, (QAbstractButton, QAbstractSlider, QAbstractSpinBox,
                            QComboBox, QLineEdit, QScrollBar)):
            return False
        # OSD 浮层、状态提示、右侧抽屉不参与窗口移动
        if obj is self.osd or self.osd.isAncestorOf(obj):
            return False
        if obj is self.status_toast:
            return False
        if obj is self.dock or self.dock.isAncestorOf(obj):
            return False
        # 编解码标签保留点击查看属性的行为
        if obj.objectName() == "codec":
            return False
        for host in (self.player_widget, self.control):
            if obj is host or host.isAncestorOf(obj):
                return True
        return False

    def _edge_at(self, global_pos: QPoint) -> str:
        """把全局坐标映射到窗口边缘，返回 l/r/t/b 及两字母角落组合。"""
        p = self.mapFromGlobal(global_pos)
        m = self._resize_margin
        w, h = self.width(), self.height()
        left = p.x() <= m
        right = p.x() >= w - m
        top = p.y() <= m
        bottom = p.y() >= h - m
        if top and left:
            return "tl"
        if top and right:
            return "tr"
        if bottom and left:
            return "bl"
        if bottom and right:
            return "br"
        if left:
            return "l"
        if right:
            return "r"
        if top:
            return "t"
        if bottom:
            return "b"
        return ""

    def _update_resize_cursor(self, global_pos: QPoint) -> None:
        """根据命中边缘设置方向光标；非边缘恢复默认光标。"""
        edge = self._edge_at(global_pos)
        cursors = {
            "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
            "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
            "tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
            "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
        }
        if edge:
            self.setCursor(QCursor(cursors[edge]))
        elif self.cursor().shape() != Qt.CursorShape.ArrowCursor:
            self.unsetCursor()

    def _resize_by_drag(self, global_pos: QPoint) -> None:
        """按鼠标位移调整窗口；打开视频后锁定视频显示区宽高比。"""
        if self._resize_origin is None:
            return
        dx = global_pos.x() - self._resize_global.x()
        dy = global_pos.y() - self._resize_global.y()
        origin = self._resize_origin
        left, top = origin.left(), origin.top()
        right, bottom = origin.right(), origin.bottom()
        min_w, min_h = self.minimumWidth(), self.minimumHeight()
        edge = self._resize_edge

        if "l" in edge:
            left = min(right - min_w, left + dx)
        if "r" in edge:
            right = max(left + min_w, right + dx)
        if "t" in edge:
            top = min(bottom - min_h, top + dy)
        if "b" in edge:
            bottom = max(top + min_h, bottom + dy)

        # 锁定视频区比例（保持视频无黑边填充）：
        # 拖左右边/四角以宽度为基准反算高度；只拖上下边时以高度为基准反算宽度，
        # 否则上下边拖动会因宽度未变而无法改变窗口尺寸。
        if self._aspect_locked:
            chrome_h = getattr(self, "_resize_chrome_h", 0)
            horiz = "l" in edge or "r" in edge
            if horiz:
                new_w = max(min_w, right - left)
                video_h = int(round(new_w / self._video_aspect))
                target_h = max(min_h, video_h + chrome_h)
                if "t" in edge:
                    top = bottom - target_h
                else:
                    bottom = top + target_h
            else:
                new_h = max(min_h, bottom - top)
                video_h = max(1, new_h - chrome_h)
                target_w = max(min_w, int(round(video_h * self._video_aspect)))
                if "l" in edge:
                    left = right - target_w
                else:
                    right = left + target_w

        new_w = max(min_w, right - left)
        new_h = max(min_h, bottom - top)
        self.setGeometry(left, top, new_w, new_h)

    def _toggle_maximize(self) -> None:
        # 全屏时右上角按钮作为“退出全屏并恢复原窗口状态”使用。
        if self._fullscreen:
            self._toggle_fullscreen()
            return
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _toggle_fullscreen(self) -> None:
        if self._fullscreen:
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def _enter_fullscreen(self) -> None:
        """全屏：把标题栏/进度条/控制栏从布局中取出，作为不影响视频尺寸的浮层。"""
        central = self.centralWidget()
        layout = central.layout()
        self._was_maximized_before_fullscreen = self.isMaximized()
        self._dock_visible_before_fullscreen = self.dock.isVisible()
        self._normal_geometry = self.saveGeometry()
        # 先把抽屉收回停靠态（若曾为浮动），再移出停靠布局按浮层处理。
        # 这段显隐是模式切换的内部动作，屏蔽 visibilityChanged，避免 hide()
        # 把 _playlist_visible 误复位、退出全屏后播放列表无法恢复。
        dock_blocker = QSignalBlocker(self.dock)
        self._place_playlist()
        # 全屏时把播放列表从 QMainWindow 停靠布局移出，作为 central 的浮层子控件：
        # 停靠部件会覆盖视频区右侧整列并压住底部控制栏的列表按钮，导致无法再次收缩。
        self.removeDockWidget(self.dock)
        self.dock.setParent(central)
        self.dock.hide()
        del dock_blocker

        # 记录移除前的真实索引，退出时按原顺序插回。
        # 不能硬编码：player_widget 占据索引 2，进度条/控制栏在其后（3、4），
        # 写错会让底部控制栏退出全屏后跑到视频区上方。
        overlay_widgets = [self.title_bar, self._menubar, self.progress, self.control]
        self._full_overlay_widgets = [(w, layout.indexOf(w)) for w in overlay_widgets]
        for widget, _index in self._full_overlay_widgets:
            layout.removeWidget(widget)
            widget.setParent(central)
            widget.hide()

        self._fs_top_visible = False
        self._fs_bottom_visible = False
        self._fullscreen = True
        self.showFullScreen()
        QApplication.processEvents()
        self._layout_fullscreen_overlays()

    def _layout_fullscreen_overlays(self) -> None:
        """按当前窗口尺寸重算浮层位置；隐藏时停在屏幕外，动画只改位置不改布局。"""
        if not self._fullscreen:
            return
        central = self.centralWidget()
        width, height = central.width(), central.height()
        top_h = self.title_bar.height()
        progress_h = self.progress.height()
        control_h = self.control.height()
        if progress_h <= 1:
            progress_h = self.metrics.s(16)
        if control_h <= 1:
            control_h = self.metrics.s(34)
        self._fs_top_h = top_h
        self._fs_bottom_h = progress_h + control_h

        top_y = 0 if self._fs_top_visible else -top_h
        progress_y = (height - self._fs_bottom_h) if self._fs_bottom_visible else height
        control_y = (height - control_h) if self._fs_bottom_visible else height
        self.title_bar.setGeometry(0, top_y, width, top_h)
        self.progress.setGeometry(0, progress_y, width, progress_h)
        self.control.setGeometry(0, control_y, width, control_h)
        # 全屏播放列表浮层：停靠右侧，底边止于进度条上方，绝不覆盖底部控制栏，
        # 因此列表按钮始终可见可点，可再次点击收缩。
        if self._fullscreen:
            # v1.0.9：与普通窗口浮动抽屉统一宽度（都取 sizeHint=300）。
            # 仅当窗口本身窄于播放列表时才收窄，不再按 1/3 宽度计算。
            dock_w = min(self.dock.sizeHint().width(), width)
            dock_h = max(self.metrics.s(160), height - self._fs_bottom_h)
            self.dock.setGeometry(width - dock_w, 0, dock_w, dock_h)
            self.dock.raise_()
        if self._fs_top_visible:
            self.title_bar.raise_()
        if self._fs_bottom_visible:
            self.progress.raise_()
            self.control.raise_()

    def _slide_widget(self, widget: QWidget, visible: bool, shown_y: int, hidden_y: int) -> None:
        """用位置动画滑入/滑出浮层，不触碰布局，视频区尺寸保持不变。"""
        anim = getattr(widget, "_fs_anim", None)
        if anim is not None:
            anim.stop()
        if visible:
            widget.show()
            widget.raise_()
        animation = QPropertyAnimation(widget, b"pos")
        animation.setDuration(180)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(QPoint(widget.x(), widget.y()))
        animation.setEndValue(QPoint(widget.x(), shown_y if visible else hidden_y))
        if not visible:
            animation.finished.connect(lambda target=widget: target.hide())
        animation.start()
        widget._fs_anim = animation

    def _show_fullscreen_top(self) -> None:
        if self._fs_top_visible:
            return
        self._fs_top_visible = True
        self._slide_widget(self.title_bar, True, 0, -self._fs_top_h)

    def _hide_fullscreen_top(self) -> None:
        if not self._fs_top_visible:
            return
        self._fs_top_visible = False
        self._slide_widget(self.title_bar, False, 0, -self._fs_top_h)

    def _show_fullscreen_bottom(self) -> None:
        if self._fs_bottom_visible:
            return
        self._fs_bottom_visible = True
        height = self.centralWidget().height()
        self._slide_widget(
            self.progress, True, height - self._fs_bottom_h, height
        )
        self._slide_widget(
            self.control, True, height - self.control.height(), height
        )

    def _hide_fullscreen_bottom(self) -> None:
        if not self._fs_bottom_visible:
            return
        self._fs_bottom_visible = False
        height = self.centralWidget().height()
        self._slide_widget(
            self.progress, False, height - self._fs_bottom_h, height
        )
        self._slide_widget(
            self.control, False, height - self.control.height(), height
        )

    def _update_fullscreen_overlays(self, global_pos: QPoint) -> None:
        rect = self.geometry()
        if not rect.contains(global_pos):
            self._hide_fullscreen_top()
            self._hide_fullscreen_bottom()
            return
        top_zone = max(self._fs_top_h, self.metrics.s(48))
        bottom_zone = max(self._fs_bottom_h, self.metrics.s(56))
        if global_pos.y() <= rect.top() + top_zone:
            self._show_fullscreen_top()
        else:
            self._hide_fullscreen_top()
        if global_pos.y() >= rect.bottom() - bottom_zone:
            self._show_fullscreen_bottom()
        else:
            self._hide_fullscreen_bottom()

    def _exit_fullscreen(self) -> None:
        """退出全屏并恢复进入前的最大化/普通窗口状态。"""
        for widget, _index in self._full_overlay_widgets:
            anim = getattr(widget, "_fs_anim", None)
            if anim is not None:
                anim.stop()
        self._fs_top_visible = False
        self._fs_bottom_visible = False
        self._fullscreen = False

        self.showNormal()
        if self._was_maximized_before_fullscreen:
            self.showMaximized()
        elif self._normal_geometry:
            self.restoreGeometry(self._normal_geometry)

        central = self.centralWidget()
        layout = central.layout()
        # 按原始索引从小到大插回，保证视频区仍在进度条/控制栏之上方，
        # 退出全屏后恢复 title → menubar → 视频 → 进度 → 控制栏的顺序。
        for widget, index in sorted(self._full_overlay_widgets, key=lambda item: item[1]):
            widget.setParent(central)
            layout.insertWidget(index, widget)
            widget.show()
        self._full_overlay_widgets = []

        # 退出全屏：把浮层形态的播放列表重新停靠回右侧，并恢复进入前的可见性。
        # addDockWidget 会触发 visibilityChanged(False)，同样屏蔽，避免把
        # _playlist_visible 改错导致播放列表再也不显示。
        dock_blocker = QSignalBlocker(self.dock)
        self.dock.setParent(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self._sync_playlist_placement()
        del dock_blocker
        self.control.list_btn.setChecked(self._playlist_visible)
        self._position_status_toast()
        if self.osd.isVisible():
            self.osd.refresh_geometry()
            self.osd.raise_()

    def _escape(self) -> None:
        if self._fullscreen:
            self._toggle_fullscreen()
        elif self.osd.isVisible():
            self.osd.hide_osd()
            self.control.effects_btn.setChecked(False)

    def _on_dock_visibility(self, visible: bool) -> None:
        """抽屉可见性变化（含标题栏关闭按钮）时同步按钮与内部状态。

        用户点浮动抽屉的 X 关闭时 visibilityChanged(False) 会进这里；此时把
        _playlist_visible 复位，避免控制栏列表按钮需要点两次才重新显示。
        """
        if getattr(self, "_dock_visibility_syncing", False):
            return
        self.control.list_btn.setChecked(bool(visible))
        if bool(visible) != getattr(self, "_playlist_visible", False):
            self._playlist_visible = bool(visible)

    def _toggle_playlist_dock(self) -> None:
        self._set_playlist_visible(not getattr(self, "_playlist_visible", False))

    def _set_playlist_visible(self, visible: bool) -> None:
        self._playlist_visible = bool(visible)
        # 显隐抽屉会触发 visibilityChanged；用 QSignalBlocker 屏蔽，避免它把
        # 刚设置好的状态按旧的可见性改回去。
        blocker = QSignalBlocker(self.dock)
        self._place_playlist()
        del blocker
        self.control.list_btn.setChecked(visible)

    def _place_playlist(self) -> None:
        """v1.0.10：播放列表统一停靠在右侧，普通窗口与最大化/全屏处理一致。

        旧版在普通窗口把抽屉浮起成独立 Tool 窗口放到主窗口右边；现在改为
        始终留在 QMainWindow 的右侧停靠区，随主窗口缩放、不会被拖成悬浮窗。
        全屏下抽屉已由 _enter_fullscreen 移出停靠布局作为浮层，此处只负责显隐。
        """
        if self.dock.isFloating():
            self.dock.setFloating(False)
            # 还原顺序不能颠倒：先回到停靠态，再恢复标志。
            self.dock.setWindowFlags(self._dock_window_flags)
        if self._playlist_visible:
            self.dock.show()
            self.dock.raise_()
            if self._fullscreen:
                self._layout_fullscreen_overlays()
                self.progress.raise_()
                self.control.raise_()
        else:
            self.dock.hide()

    def _sync_playlist_placement(self) -> None:
        self._place_playlist()

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)

    def _show_iptv_panel(self) -> None:
        self._set_playlist_visible(True)
        self.dock_contents.setCurrentIndex(1)

    def _update_status(self, message: str) -> None:
        toast = getattr(self, "status_toast", None)
        if toast is None:
            return
        toast.setText(message[:160])
        self._position_status_toast()
        toast.raise_()
        toast.show()
        self._toast_timer.start(2600)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_playlist_placement()
        self._position_status_toast()
        if self._fullscreen:
            self._layout_fullscreen_overlays()
        # 窗口尺寸变化（最大化/拉伸）后重算 Tab OSD 几何，避免信息行被裁切。
        if self.osd.isVisible():
            self.osd.refresh_geometry()
            self.osd.raise_()

    # ---------- 系统托盘（v1.1.0 / v1.1.3） ----------
    def _current_media_name(self) -> str:
        """当前打开媒体的展示名：直播取频道名，本地文件取文件名，无媒体返回空。"""
        if not self._has_media() or getattr(self, "_stopped", False):
            return ""
        title = ""
        try:
            title = self.title_bar.media_name.text() or ""
        except Exception:
            title = ""
        if title:
            return title
        path = getattr(self, "_current_path", "") or ""
        return os.path.basename(path) if path else ""

    def _update_tray_tooltip(self) -> None:
        """托盘悬浮提示：有打开的视频显示视频名，否则显示应用名。"""
        if not hasattr(self, "_tray"):
            return
        name = self._current_media_name()
        self._tray.setToolTip(name if name else tr("应用名称"))

    def _on_language_changed_tray(self, _language: str = "") -> None:
        """语言切换后同步托盘菜单与提示文案。"""
        if not hasattr(self, "_tray"):
            return
        self._tray_show_action.setText(tr("显示主窗口"))
        self._tray_quit_action.setText(tr("退出程序"))
        self._update_tray_tooltip()

    def _on_tray_activated(self, reason) -> None:
        """双击托盘图标恢复窗口（单击只弹菜单，不做动作）。"""
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick,
                      QSystemTrayIcon.ActivationReason.Trigger):
            self._restore_from_tray()

    def _rebuild_window_surface(self) -> None:
        """用一次真实尺寸变更重建顶层窗口合成表面（托盘冻结的根治动作）。

        像素级诊断（build_tools/diag_isolate.py、diag_fix.py）已证明：托盘
        hide()/show() 之后，Qt 控件后续的 update() 只更新 backing store，
        不再触发 Windows 屏幕重合成，表现为"点了按钮但屏幕图标不变"。
        在所有候选动作中，只有一次真实的窗口尺寸变更能持久恢复这条更新链——
        它令 Qt 重建顶层窗口表面。这与用户"打开设置对话框后恢复"一致：
        设置确认会走 _rescale_window() 改窗口尺寸，等价于这次 resize。

        实现为 ±1px 再还原，肉眼不可见；最大化窗口跳过（resize 对其无效，
        且最大化态下 showMaximized 本身已重建表面）。
        """
        if not self.isVisible() or self.isMaximized() or self._fullscreen:
            return
        try:
            geom = self.geometry()
            w, h = geom.width(), geom.height()
            # 缩小 1px 再还原：强制 Qt 走一次 resizeEvent → 重建窗口表面。
            self.resize(w - 1, h)
            QApplication.processEvents()
            self.resize(w, h)
            QApplication.processEvents()
            diag("托盘.恢复", f"重建窗口表面：resize ({w}x{h}) -> ({w - 1}x{h}) -> ({w}x{h})")
        except Exception as exc:
            diag("托盘.恢复", f"重建窗口表面异常: {exc}")

    def _force_foreground(self) -> None:
        """强制把本窗口设为 Windows 前台活动窗口（绕过前台锁定规则）。

        根因：托盘双击恢复时，用户上一次点击落在 explorer 托盘区，前台进程是
        explorer；Windows 的 SetForegroundWindow 前台锁定规则禁止后台进程随意
        抢前台，导致 Qt 的 activateWindow() 失效——窗口显示了却不是活动窗口。
        用户第一次点击只被系统用于激活窗口（"闪一下"），第二次才到达按钮。

        绕过方法：把本线程临时 AttachThreadInput 到当前前台线程，此时
        SetForegroundWindow 被视为同一输入队列而成功；抢到前台后立即分离。
        失败时回退到模拟 ALT 按键（用户按 ALT 视为合法输入，解除前台锁）。
        """
        if sys.platform != "win32":
            self.raise_()
            self.activateWindow()
            return
        try:
            import ctypes
            from ctypes import wintypes

            u32 = ctypes.windll.user32
            k32 = ctypes.windll.kernel32  # GetCurrentThreadId 属于 kernel32，不是 user32
            hwnd = int(self.winId())

            u32.GetForegroundWindow.restype = wintypes.HWND
            u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
            u32.GetWindowThreadProcessId.restype = wintypes.DWORD
            k32.GetCurrentThreadId.restype = wintypes.DWORD
            u32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
            u32.AttachThreadInput.restype = wintypes.BOOL
            u32.SetForegroundWindow.argtypes = [wintypes.HWND]
            u32.SetForegroundWindow.restype = wintypes.BOOL
            u32.BringWindowToTop.argtypes = [wintypes.HWND]
            u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            u32.SetActiveWindow.argtypes = [wintypes.HWND]

            fg = u32.GetForegroundWindow()
            fg_tid = u32.GetWindowThreadProcessId(fg, None)
            cur_tid = k32.GetCurrentThreadId()
            attached = False
            if fg_tid and fg_tid != cur_tid:
                attached = bool(u32.AttachThreadInput(cur_tid, fg_tid, True))
            try:
                u32.ShowWindow(hwnd, 9)  # SW_RESTORE
                u32.BringWindowToTop(hwnd)
                u32.SetActiveWindow(hwnd)
                if not u32.SetForegroundWindow(hwnd):
                    # 回退：模拟一次 ALT 按下/抬起解除前台锁，再试一次。
                    u32.keybd_event(0x12, 0, 0, 0)       # VK_MENU down
                    u32.keybd_event(0x12, 0, 0x0002, 0)  # VK_MENU up
                    u32.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    u32.AttachThreadInput(cur_tid, fg_tid, False)

            fg_after = u32.GetForegroundWindow()
            diag(
                "托盘.恢复",
                f"强制前台: before={hex(fg)} after={hex(fg_after)} "
                f"target={hex(hwnd)} ok={fg_after == hwnd}",
            )
        except Exception as exc:
            diag("托盘.恢复", f"强制前台异常（回退 activateWindow）: {exc}")
            self.raise_()
            self.activateWindow()
        # Qt 层也同步激活，保证内部焦点状态一致。
        self.raise_()
        self.activateWindow()

    def _pulse_window_activation(self) -> None:
        """制造一次真实的「取消激活 → 重新激活」过渡，不显示任何弹窗。

        托盘 hide/show 时窗口 HWND 一直是前台且 Qt 也认为自己是 active，因此
        show() 不会产生 WM_ACTIVATE；Qt 控件缓存停留在隐藏前的绘制状态。用户
        打开属性/设置再关闭之所以有效，不是主题重算，而是窗口经历了
        active → inactive → active，Windows/Qt 借这次过渡重放了控件绘制。

        SetActiveWindow(None)/合成 WM_ACTIVATE 都无效（Qt 不认），所以这里用
        一个完全透明、放在屏幕外的 Tool 窗口短暂接管前台，再立刻交还给主窗口。
        用户看不到任何窗口，但主窗口会收到真实的 WindowDeactivate/WindowActivate。
        """
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            u32 = ctypes.windll.user32
            u32.GetForegroundWindow.argtypes = []
            u32.GetForegroundWindow.restype = wintypes.HWND
            u32.SetForegroundWindow.argtypes = [wintypes.HWND]
            u32.SetForegroundWindow.restype = wintypes.BOOL

            hwnd = int(self.winId())
            before = u32.GetForegroundWindow()
            helper = getattr(self, "_activation_helper", None)
            if helper is None:
                helper = QWidget(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
                helper.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                helper.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                helper.setWindowOpacity(0.0)
                helper.setGeometry(-10000, -10000, 1, 1)
                self._activation_helper = helper
            helper.setGeometry(-10000, -10000, 1, 1)
            helper.show()
            helper.raise_()
            u32.SetForegroundWindow(int(helper.winId()))
            QApplication.processEvents()
            helper.hide()
            self.raise_()
            self.activateWindow()
            u32.SetForegroundWindow(hwnd)
            QApplication.processEvents()
            after = u32.GetForegroundWindow()
            diag(
                "托盘.恢复",
                f"激活脉冲: before={hex(before) if before else 'None'} "
                f"after={hex(after) if after else 'None'} "
                f"target={hex(hwnd)} ok={after == hwnd}",
            )
        except Exception as exc:
            diag("托盘.恢复", f"激活脉冲异常（回退 activateWindow）: {exc}")
            self.raise_()
            self.activateWindow()

    def _restore_from_tray(self) -> None:
        """从托盘恢复：把进托盘时改变的状态逐项对称恢复。

        进托盘实际做了四件事：① 若正在播放则暂停；② 记录窗口形态；③ hide()；
        ④ 托盘提示改成视频名。恢复必须对应地：① 若暂停由进托盘造成则续播；
        ② 还原最大化/普通窗口，而不是无条件 showNormal()；③ 重新显示、激活；
        ④ 从内核快照一次性同步时间、进度、播放、静音、音量全部控件。
        以前只显示窗口并做合成层猜测，遗漏了「续播」和「全部控件回写」，
        所以进度条会停住、按钮图标看起来不变。
        """
        resume_after_restore = bool(getattr(self, "_paused_by_tray", False))
        state = getattr(self, "_tray_restore_state", None)
        self._paused_by_tray = False
        self._tray_restore_state = None
        diag(
            "托盘.恢复",
            f"进入 visible={self.isVisible()} has_media={self._has_media()} "
            f"resume={resume_after_restore} state={state} "
            f"采样ticks={getattr(self, '_diag_ticks', -1)}",
        )

        # ① 窗口形态：最大化窗口不能被 showNormal() 降成普通窗口。
        self.show()
        if isinstance(state, dict) and bool(state.get("maximized")):
            self.showMaximized()
        else:
            self.showNormal()
            if isinstance(state, dict) and state.get("geometry") is not None:
                try:
                    self.restoreGeometry(state["geometry"])
                except Exception as exc:
                    diag("托盘.恢复", f"还原几何异常: {exc}")
        self.raise_()
        self.activateWindow()
        # Windows 前台锁定会让 activateWindow() 失效，首击只用于激活窗口。
        self._force_foreground()
        diag("托盘.恢复", f"show 后 visible={self.isVisible()} active={self.isActiveWindow()}")

        # ★★★ 真正的根因修复（像素级诊断证实）★★★
        # 现象：托盘 hide()/show() 之后，点击播放/静音/音量/进度条时控件属性确实变化、
        # grab() 离屏像素也正确，但"屏幕"显示的始终是旧合成帧——必须打开一次设置
        # 对话框（里面 _rescale_window 会改窗口尺寸）才会恢复。
        # 像素级隔离实验结论：
        #   - 单纯 hide()/show() 就能稳定复现冻结；pause/resume 无关；
        #   - update()/repaint()/RedrawWindow/raise_/polish/最小化/window flag 切换
        #     都"只刷新当时"，阻止不了下一次点击再次冻结；
        #   - 唯一能持久修复的，是一次真实的窗口尺寸变更：Qt 借此重建顶层窗口的
        #     合成表面，之后控件的 update() 又能正确推送到屏幕。
        # 因此这里在 show 之后做一次 ±1px 的无害 resize，重建合成表面。
        self._rebuild_window_surface()

        # ② 交互瞬态：hide() 会吞掉 sliderReleased，导致拖拽标志卡住。
        self._scrubbing_active = False
        self.progress._dragging = False

        # ③ 内核状态：恢复由托盘造成的暂停，再同步全部控件（不只是进度）。
        if self._has_media() and not getattr(self, "_stopped", False):
            if resume_after_restore:
                diag("托盘.恢复", "续播：进托盘时由程序暂停，恢复时下发 pause(False)")
                try:
                    self.player.pause(False)
                except Exception as exc:
                    diag("托盘.恢复", f"续播异常: {exc}")
            self._sync_controls_from_snapshot(force_playing=resume_after_restore)

        # ④ 视觉状态完整恢复：日志已证明内核、信号、控件属性和前台焦点都正常，
        # 剩下的是 Qt 样式/pixmap 缓存和顶层 HWND 合成缓存没有随 hide/show 一起恢复。
        # 用户实测「打开设置再关闭后恢复」正是因为设置确认会 apply_appearance() 并
        # 重新 polish 全窗口样式。这里在代码层做同一件事，不弹任何窗口。
        self._restore_visual_state()

        # ⑤ 绘制兜底：进程恢复后的第一轮 paint 事件需要重新投递。
        self._force_raise_controls()
        QTimer.singleShot(0, self._force_raise_controls)
        QTimer.singleShot(120, self._force_raise_controls)
        self._rebuild_compositing()
        diag("托盘.恢复", f"恢复流程结束 resume={resume_after_restore}")

    def _rebuild_compositing(self) -> None:
        """托盘恢复后补一次真实激活过渡，重放 Qt 控件绘制（无弹窗）。

        原生窗口诊断确认：恢复后控制栏/进度条 HWND 可见、Z 序正常，内核状态和
        Qt 控件属性也全部正确；唯一缺的是 active → inactive → active 过渡。
        用户打开属性/设置再关闭之所以有效，正是这次过渡触发 WindowActivate
        重绘，而不是主题重算或 Z 序变化。

        分 0/350ms 两次：第二次覆盖 mpv 视频层在 show() 后才完成 resize 的时机。
        """
        if not self.isVisible():
            return
        QTimer.singleShot(0, self._refresh_after_tray)
        QTimer.singleShot(350, self._refresh_after_tray)

    def _refresh_after_tray(self) -> None:
        """一次托盘恢复后的刷新脉冲：核心是补上真实激活过渡。

        诊断证明恢复后窗口本来就是前台且 active=True，所以继续调
        SetForegroundWindow 不会改变任何状态。控件视觉恢复依赖的是
        active → inactive → active，而不是前台归属。
        """
        if not self.isVisible():
            return
        # 0) 数据源保活：采样线程在托盘切换时可能因 libmpv 原生属性 access
        #    violation 崩溃退出，导致 kernelSnapshot 停发。死了立即重启。
        try:
            self.player.ensure_snapshot_thread()
        except Exception as exc:
            diag("托盘.恢复", f"采样线程保活异常: {exc}")
        # 采样线程刚重启时缓存可能还是旧值，这里再同步一次全部控件状态。
        self._sync_controls_from_snapshot()
        # 1) 真正的恢复动作：制造一次 active → inactive → active 过渡。
        #    日志证明托盘 hide/show 后窗口本来就是前台且 active=True，所以单纯
        #    SetForegroundWindow 什么也没改变；属性/设置弹窗能让控件恢复，靠的
        #    正是关闭弹窗时这一次 WM_ACTIVATE。这里直接补上，不弹窗。
        self._pulse_window_activation()
        # 2) 重新 polish 样式并投递 paint 事件，处理积压。
        self._polish_widget_tree()
        self._redraw_top_level_native()
        for w in (self.title_bar, self.progress, self.control, self.osd, self.centralWidget()):
            try:
                w.update()
            except Exception:
                pass
        QApplication.processEvents()
        diag("托盘.恢复", f"刷新脉冲完成 active={self.isActiveWindow()}")

    def _restore_visual_state(self) -> None:
        """重建样式/pixmap 缓存并强制原生重绘（辅助动作）。

        真正让控件恢复的是 _pulse_window_activation() 产生的激活过渡；这里
        重新应用外观和 polish 只是把缓存一并清干净，避免旧 pixmap 残留。
        """
        try:
            self.apply_appearance()
            diag("托盘.恢复", "已重新应用主题/文案/图标（等价设置确认后的视觉重建）")
        except Exception as exc:
            diag("托盘.恢复", f"重新应用外观异常: {exc}")
        self._polish_widget_tree()
        self._redraw_top_level_native()

    def _polish_widget_tree(self) -> None:
        """重新 polish 主窗口及所有关键交互控件，清掉 Qt 样式缓存里的旧绘制结果。"""
        widgets = [
            self,
            self.centralWidget(),
            self.title_bar,
            self.progress,
            self.control,
            self.osd,
            self.dock,
        ]
        app = QApplication.instance()
        style = app.style() if app is not None else None
        if style is not None:
            for widget in widgets:
                try:
                    style.unpolish(widget)
                except Exception:
                    pass
            for widget in widgets:
                try:
                    style.polish(widget)
                except Exception:
                    pass
        for widget in widgets:
            try:
                widget.update()
            except Exception:
                pass

    def _redraw_top_level_native(self) -> None:
        """让 Windows 立即重绘整个顶层窗口及全部子窗口，清掉 hide/show 合成缓存。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            u32 = ctypes.windll.user32
            u32.RedrawWindow.argtypes = [
                wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT
            ]
            u32.RedrawWindow.restype = wintypes.BOOL
            hwnd = int(self.winId())
            flags = 0x0001 | 0x0004 | 0x0080 | 0x0100  # INVALIDATE|ERASE|ALLCHILDREN|UPDATENOW
            ok = bool(u32.RedrawWindow(hwnd, None, None, flags))
            diag("托盘.恢复", f"RedrawWindow target={hex(hwnd)} ok={ok}")
        except Exception as exc:
            diag("托盘.恢复", f"RedrawWindow 异常: {exc}")

    def _force_raise_controls(self) -> None:
        """把进度条/控制栏/标题栏抬到视频层之上并重绘，修复托盘恢复后的视觉冻结。"""
        if not self.isVisible():
            return
        for widget in (self.title_bar, self.progress, self.control, self.osd):
            try:
                widget.raise_()
                widget.repaint()
            except Exception as exc:
                diag("托盘.恢复", f"抬升控件异常 [{widget.objectName()}]: {exc}")
        try:
            self.centralWidget().repaint()
        except Exception:
            pass

    def _quit_app(self) -> None:
        """结束 Qt 事件循环；单独拆出便于测试与避免重复调用。"""
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _finalize_exit(self, stop_recordings: bool = True) -> None:
        """真正退出前的统一清理：收起托盘、保存进度、停录制/播放器。

        每一步独立容错：任一步异常都不能阻断后续清理与事件循环退出，
        避免用户点了退出却残留进程或丢失清理机会。
        """
        if getattr(self, "_exit_finalized", False):
            return
        self._exit_finalized = True
        if hasattr(self, "_tray"):
            try:
                self._tray.hide()
            except Exception as exc:
                log_error(f"[退出] 隐藏托盘失败：{exc}")
        try:
            self._save_playback_position()
        except Exception as exc:
            log_error(f"[退出] 保存播放位置失败：{exc}")
        try:
            self.recorder.shutdown(stop_recordings=stop_recordings)
        except Exception as exc:
            log_error(f"[退出] 停止录制失败：{exc}")
        try:
            self.player.shutdown()
        except Exception as exc:
            log_error(f"[退出] 停止播放器失败：{exc}")
        self._quit_app()

    def _quit_from_tray(self) -> None:
        """托盘菜单「退出」：绕过最小化配置，真正结束进程。"""
        self._force_quit = True
        # 隐藏窗口下 close() 未必产生 closeEvent，因此 close 后检查标记；
        # 若 closeEvent 已执行（含取消录制确认），_force_quit 会被清掉或已最终化。
        self.close()
        if getattr(self, "_force_quit", False):
            self._finalize_exit()

    def closeEvent(self, event) -> None:  # noqa: N802
        # v1.1.0：点窗口关闭按钮/X 时按配置决定行为。托盘菜单退出用
        # _force_quit 标记绕过，保证用户总能真正退出。
        if (not getattr(self, "_force_quit", False)
                and self.settings.close_action == "minimize"
                and self._tray.isVisible()):
            diag(
                "托盘.进托盘",
                f"closeEvent 命中最小化分支 close_action={self.settings.close_action} "
                f"has_media={self._has_media()} 采样ticks={getattr(self.player, '_diag_ticks', -1)}",
            )
            # 有录制任务时仍先询问，避免用户以为退出实则后台继续录。
            active = [task for task in self.recorder.tasks
                      if task.status == TaskStatus.RECORDING.value]
            if active:
                answer = QMessageBox.question(
                    self, tr("提示"),
                    f"{len(active)} {tr('录制中')}，最小化到托盘后录制仍会继续。",
                    QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                if answer != QMessageBox.StandardButton.Ok:
                    self._force_quit = False
                    event.ignore()
                    return
            # v1.1.3：最小化到托盘前，若正在播放则先暂停，避免后台继续播放声音/耗资源。
            # v1.1.5 补上对称恢复：只有「确实由进托盘动作暂停」才置 _paused_by_tray，
            # 恢复时续播；用户原本暂停的不动。
            self._paused_by_tray = False
            try:
                mpv_paused = self.player.property("pause")
                if mpv_paused is None:
                    mpv_paused = bool(self.player.state.paused)
                if self._has_media() and not bool(mpv_paused):
                    diag("托盘.进托盘", f"下发达进托盘暂停 pause(True)，此前 mpv_paused={mpv_paused}")
                    self.player.pause(True)
                    self._paused_by_tray = True
                    diag("托盘.进托盘", "已记录 paused_by_tray=True，恢复时应续播")
                else:
                    diag("托盘.进托盘", f"未暂停 mpv_paused={mpv_paused} has_media={self._has_media()}")
            except Exception as exc:
                self._paused_by_tray = False
                diag("托盘.进托盘", f"暂停逻辑异常: {exc}")
            # 记录窗口形态；hide() 本身不改最大化状态，但旧恢复流程无条件
            # showNormal() 会把最大化窗口还原成普通窗口。
            try:
                self._tray_restore_state = {
                    "maximized": bool(self.isMaximized()),
                    "geometry": self.saveGeometry(),
                }
                diag("托盘.进托盘", f"记录窗口状态 maximized={self._tray_restore_state['maximized']}")
            except Exception as exc:
                self._tray_restore_state = None
                diag("托盘.进托盘", f"记录窗口状态异常: {exc}")
            self._update_tray_tooltip()
            self.hide()
            diag("托盘.进托盘", f"hide 后 visible={self.isVisible()} paused_by_tray={self._paused_by_tray}")
            self._update_status(tr("托盘提示"))
            event.ignore()
            return
        active = [task for task in self.recorder.tasks if task.status == TaskStatus.RECORDING.value]
        keep_recording = False
        if active:
            answer = QMessageBox.question(
                self, tr("提示"),
                f"{len(active)} {tr('录制中')}，是否停止录制并保存？\n"
                f"{tr('是')} = 停止并保存；{tr('否')} = 保持当前任务（进程退出后视为中断）",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer not in (QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No):
                # 取消（含点窗口关闭 X / Esc）→ 放弃退出。
                self._force_quit = False
                event.ignore()
                return
            # 否：保持录制任务状态为「录制中」直接退出，下次启动由 _restore()
            # 标记为「程序中断」，而不是像「是」那样收尾保存为已完成。
            keep_recording = answer == QMessageBox.StandardButton.No
        self._finalize_exit(stop_recordings=not keep_recording)
        event.accept()
