from __future__ import annotations

from types import SimpleNamespace

import pytest

from bot.utils.channels import channel_scope_ids, in_channels


def make_channel(channel_id: int, **attributes: object) -> SimpleNamespace:
    return SimpleNamespace(id=channel_id, **attributes)


def test_scope_of_a_thread() -> None:
    thread = make_channel(1, parent_id=2, parent=SimpleNamespace(category_id=3))
    assert channel_scope_ids(thread) == {1, 2, 3}


@pytest.mark.parametrize(
    "channel",
    [
        make_channel(700),
        make_channel(501, parent_id=700),  # thread in a listed channel
        make_channel(502, category_id=700),  # channel in a listed category
        make_channel(503, parent_id=600, parent=SimpleNamespace(category_id=700)),
    ],
)
def test_in_channels(channel) -> None:
    assert in_channels(channel, [700])
    assert not in_channels(channel, [999])
