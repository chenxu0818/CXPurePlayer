"""v1.0.5 回归：空进度条守卫、列宽、任务栏最小化与次级字幕。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.core.models import MediaState, TrackInfo
from app.core.mpv_player import MpvPlayer, mpv_init_options
from app.core.ui_scale import Metrics
from app.ui.main_window import SUBTITLE_EXTS, MainWindow
from app.ui.record_dialog import RecordTasksDialog


class FakeMpv:
    """只记录命令与属性，避免测试依赖 libmpv 实例。"""

    def __init__(self) -> None:
        self.commands: list[tuple] = []
        self.props: dict = {"sid": "no", "aid": "no", "secondary-sid": "no"}

    @property
    def sid(self):
        return self.props["sid"]

    @property
    def aid(self):
        return self.props["aid"]

    @property
    def track_list(self):
        return self.props.get("track-list")

    @property
    def secondary_sid(self):
        return self.props.get("secondary-sid")

    def command(self, *args) -> None:
        self.commands.append(args)
        if args[0] == "set" and len(args) >= 3:
            self.props[args[1]] = args[2]
        elif args[0] == "sub-add":
            # 模拟 sub-add select：新字幕成为主字幕，稍后由调用方恢复。
            self.props["sid"] = 7

    def get_property(self, name: str):
        return self.props.get(name)


def _make_window() -> MainWindow:
    window = MainWindow()
    return window


def _close_window(window: MainWindow) -> None:
    window.recorder.shutdown()
    window.player.shutdown()
    window.close()


def test_mpv_options_place_secondary_subtitle_on_top() -> None:
    options = mpv_init_options(0)
    assert options["secondary_sid"] == "no"
    assert options["secondary_sub_pos"] == 0


def test_seek_ignored_when_no_media() -> None:
    player = MpvPlayer()
    fake = FakeMpv()
    player._mpv = fake
    player._available = True
    player._state = MediaState(path="", duration=0)

    player.seek(5.0)
    assert fake.commands == []

    player._state = MediaState(path="video.ts", duration=30.0)
    player.seek(5.0)
    assert fake.commands == [("seek", 5.0, "absolute", "exact")]


def test_scrub_finished_ignored_when_no_media(app: QApplication) -> None:
    window = _make_window()
    try:
        calls: list = []
        window.player.seek = lambda *args, **kwargs: calls.append((args, kwargs))
        window._current_path = ""
        window.player.state.duration = 0
        window._scrubbing_active = True
        window.progress.setRange(0, 100)
        window.progress.setValue(50)

        window._on_scrub_finished()

        assert calls == []
        assert window._scrubbing_active is False
        assert window.progress.value() == 0
        assert window.progress.maximum() == 1
    finally:
        _close_window(window)


def test_record_dialog_column_widths(app: QApplication, metrics: Metrics) -> None:
    dialog = RecordTasksDialog(metrics)
    widths = {column: dialog.table.columnWidth(column) for column in range(8)}
    assert widths[dialog.COL_CREATED] == metrics.s(148)
    assert widths[dialog.COL_STATUS] == metrics.s(76)
    assert widths[dialog.COL_FREQ] == metrics.s(86)
    assert widths[dialog.COL_CHANNEL] == metrics.s(120)
    assert widths[dialog.COL_CONTENT] == metrics.s(150)
    assert widths[dialog.COL_TIME] == metrics.s(180)
    assert widths[dialog.COL_OUTPUT_DIR] == metrics.s(180)
    # 输出文件仍是 Stretch 列，频率列增加的 10px 由它让出。
    assert dialog.table.itemDelegateForColumn(dialog.COL_OUTPUT_FILE) is None


def test_taskbar_icon_can_minimize_frameless_window(app: QApplication) -> None:
    window = _make_window()
    try:
        flags = window.windowFlags()
        assert flags & Qt.WindowType.FramelessWindowHint
        assert flags & Qt.WindowType.WindowSystemMenuHint
        assert flags & Qt.WindowType.WindowMinimizeButtonHint
    finally:
        _close_window(window)


def test_secondary_subtitle_player_commands() -> None:
    player = MpvPlayer()
    fake = FakeMpv()
    player._mpv = fake
    player._available = True
    player._state = MediaState(path="video.ts", duration=30.0)

    player.set_secondary_subtitle_track(3)
    assert ("set", "secondary-sid", "3") in fake.commands
    fake.props["secondary-sid"] = 3
    assert player.current_secondary_subtitle_track() == 3

    player.set_secondary_subtitle_track(0)
    assert ("set", "secondary-sid", "no") in fake.commands

    fake.commands.clear()
    fake.props["sid"] = 2
    player.add_external_subtitle(r"D:\subs\english.srt", secondary=True)
    assert fake.commands[0][0] == "sub-add"
    assert fake.commands[0][2] == "select"
    assert ("set", "sid", "2") in fake.commands
    assert ("set", "secondary-sid", "7") in fake.commands


def test_sup_subtitle_is_accepted_and_selected() -> None:
    assert ".sup" in SUBTITLE_EXTS
    player = MpvPlayer()
    fake = FakeMpv()
    player._mpv = fake
    player._available = True
    player._state = MediaState(path="video.ts", duration=30.0)

    path = r"D:\subs\disc.sup"
    player.add_external_subtitle(path)
    assert fake.commands[0] == ("sub-add", path, "select", "disc.sup")


def test_drop_sup_subtitle_adds_when_video_open(app: QApplication) -> None:
    window = _make_window()
    try:
        added: list[str] = []
        window.player.add_external_subtitle = lambda path, **kwargs: added.append(path)
        window._current_path = r"D:\videos\a.mp4"
        window._stopped = False
        sup = r"D:\subs\disc.sup"
        window._on_files_dropped([sup])
        assert added == [sup]
    finally:
        _close_window(window)


def test_default_subtitle_is_first_track_and_secondary_disabled() -> None:
    player = MpvPlayer()
    fake = FakeMpv()
    fake.props["track-list"] = [
        {"type": "video", "id": 1},
        {"type": "sub", "id": 3},
        {"type": "sub", "id": 4},
    ]
    fake.props["sid"] = 4
    fake.props["secondary-sid"] = 7
    player._mpv = fake
    player._available = True

    player.select_default_subtitle()
    assert ("set", "sid", "3") in fake.commands
    assert ("set", "secondary-sid", "no") in fake.commands

    fake.commands.clear()
    fake.props["track-list"] = [{"type": "video", "id": 1}]
    player.select_default_subtitle()
    assert ("set", "sid", "no") in fake.commands
    assert ("set", "secondary-sid", "no") in fake.commands


def test_drop_subtitle_ignored_without_video(app: QApplication) -> None:
    window = _make_window()
    try:
        added: list[str] = []
        opened: list[list[str]] = []
        window.player.add_external_subtitle = lambda path, **kwargs: added.append(path)
        window._open_paths = lambda paths, **kwargs: opened.append(paths)

        srt = r"D:\subs\a.srt"
        video = r"D:\videos\a.mp4"

        window._current_path = ""
        window._stopped = False
        window._on_files_dropped([srt])
        assert added == [] and opened == []

        window._current_path = video
        window._on_files_dropped([srt])
        assert added == [srt] and opened == []

        window._stopped = True
        added.clear()
        window._on_files_dropped([srt])
        assert added == []

        window._current_path = ""
        window._stopped = False
        added.clear()
        window._on_files_dropped([video, srt])
        assert opened == [[video]]
        assert added == [srt]
    finally:
        _close_window(window)


def test_secondary_subtitle_menu(app: QApplication) -> None:
    window = _make_window()
    try:
        calls: list[int] = []
        window.player.set_secondary_subtitle_track = calls.append
        window.player.current_secondary_subtitle_track = lambda: 0
        window._update_track_menus({
            "sub": [TrackInfo(index=4, track_type="sub", language="en", codec="srt")]
        })
        labels = [action.text() for action in window.secondary_sub_menu.actions()]
        assert "关闭次级字幕" in labels
        assert "添加外部次级字幕" in labels
        assert any("4" in label for label in labels)
        action = next(
            action for action in window.secondary_sub_menu.actions()
            if action.property("secondary_track_id") == 4
        )
        action.trigger()
        assert calls == [4]
    finally:
        _close_window(window)
