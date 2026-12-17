"""v1.1.7 新增：IPTV 频道在分组内上移/下移（严禁跨分组）。

核心不变量：
- 上移/下移只在「同组频道」之间交换位置；
- 组首不能上移、组尾不能下移；
- 交换后其他分组频道的相对位置保持不变；
- 用对象 identity 定位，避免同名/同内容频道被 dataclass 值相等误判。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.core.models import Channel
from app.version import APP_VERSION, APP_VERSION_TAG


def _app():
    return QApplication.instance() or QApplication([])


def _panel(channels):
    from app.core.settings import AppSettings
    from app.core.ui_scale import Metrics
    from app.ui.iptv_panel import IptvPanel

    panel = IptvPanel(Metrics(AppSettings()))
    panel.set_channels(channels)  # 与生产代码一致：同引用，便于验证原列表被就地排序
    _app().processEvents()
    return panel


def _sample():
    """故意让同组频道在列表里不连续，验证排序跨过他组也只动同组。"""
    return [
        Channel(name="A1", url="u1", group="G1"),
        Channel(name="B1", url="u2", group="G2"),
        Channel(name="A2", url="u3", group="G1"),
        Channel(name="A3", url="u4", group="G1"),
        Channel(name="B2", url="u5", group="G2"),
    ]


def _child_item(panel, name):
    for top in range(panel.tree.topLevelItemCount()):
        group = panel.tree.topLevelItem(top)
        for child in range(group.childCount()):
            item = group.child(child)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data is not None and data.name == name:
                return item
    return None


def test_version_is_117():
    assert APP_VERSION == "v1.1.8"
    assert APP_VERSION_TAG == "v1.1.8"


def test_move_up_swaps_only_with_previous_same_group():
    """A2 在列表里紧邻的是 B1，但上移必须跨过 B1 与同组 A1 交换。"""
    app = _app()
    channels = _sample()
    panel = _panel(channels)
    a2 = channels[2]

    panel._move_channel(a2, -1)
    app.processEvents()

    assert [c.name for c in panel._channels] == ["A2", "B1", "A1", "A3", "B2"]
    assert [c.name for c in channels] == ["A2", "B1", "A1", "A3", "B2"]
    panel.close()


def test_move_down_swaps_only_with_next_same_group():
    """A2 下移与同组 A3 交换，B 组频道位置不变。"""
    app = _app()
    channels = _sample()
    panel = _panel(channels)
    a2 = channels[2]

    panel._move_channel(a2, 1)
    app.processEvents()

    assert [c.name for c in panel._channels] == ["A1", "B1", "A3", "A2", "B2"]
    panel.close()


def test_group_head_cannot_move_up_and_tail_cannot_move_down():
    app = _app()
    channels = _sample()
    panel = _panel(channels)
    a1, a3 = channels[0], channels[3]

    assert panel._can_move(a1, -1) is False, "组首不可上移"
    assert panel._can_move(a1, 1) is True
    assert panel._can_move(a3, 1) is False, "组尾不可下移"
    assert panel._can_move(a3, -1) is True

    before = [c.name for c in panel._channels]
    panel._move_channel(a1, -1)  # 越界应无动作
    panel._move_channel(a3, 1)
    app.processEvents()
    assert [c.name for c in panel._channels] == before
    panel.close()


def test_move_emits_channels_changed_for_persistence():
    app = _app()
    channels = _sample()
    panel = _panel(channels)
    changed = []
    panel.channelsChanged.connect(lambda items: changed.append(list(items)))

    panel._move_channel(channels[2], -1)
    app.processEvents()

    assert changed, "排序后必须发出 channelsChanged 以便 ChannelStore 落盘"
    assert [c.name for c in changed[-1]] == ["A2", "B1", "A1", "A3", "B2"]
    panel.close()


def test_identity_prevents_same_named_channels_mislocation():
    """两个完全相同的 Channel 对象，排序必须按传入对象定位，而非值相等。"""
    app = _app()
    first = Channel(name="X", url="u", group="G1")
    second = Channel(name="X", url="u", group="G1")
    channels = [first, second]
    panel = _panel(channels)

    assert panel._can_move(second, -1) is True
    panel._move_channel(second, -1)
    app.processEvents()

    assert panel._channels[0] is second, "应交换传入的 second，而非值相等的 first"
    assert panel._channels[1] is first
    panel.close()


def test_tree_order_follows_list_after_move():
    """组内显示顺序应随排序更新，分组归属不变。"""
    app = _app()
    channels = _sample()
    panel = _panel(channels)

    panel._move_channel(channels[2], -1)  # G1: A1,A2,A3 -> A2,A1,A3
    app.processEvents()

    groups = {}
    for top in range(panel.tree.topLevelItemCount()):
        group_item = panel.tree.topLevelItem(top)
        group_name = group_item.data(0, Qt.ItemDataRole.UserRole + 1)
        groups[group_name] = [
            group_item.child(i).data(0, Qt.ItemDataRole.UserRole).name
            for i in range(group_item.childCount())
        ]
    assert groups["G1"] == ["A2", "A1", "A3"]
    assert groups["G2"] == ["B1", "B2"]
    panel.close()


def test_menu_has_move_actions_and_disables_group_boundary():
    """直接检验菜单构造：动作存在且组首上移禁用（不 exec，避免模态菜单挂起）。"""
    app = _app()
    channels = _sample()
    panel = _panel(channels)
    app.processEvents()

    a1, a3 = channels[0], channels[3]

    head_menu = panel._channel_context_menu(a1)
    head = {action.text(): action.isEnabled() for action in head_menu.actions()}
    assert "上移" in head and "下移" in head
    assert head["上移"] is False, "A1 是 G1 组首，上移应禁用"
    assert head["下移"] is True

    tail_menu = panel._channel_context_menu(a3)
    tail = {action.text(): action.isEnabled() for action in tail_menu.actions()}
    assert tail["下移"] is False, "A3 是 G1 组尾，下移应禁用"
    assert tail["上移"] is True
    panel.close()
