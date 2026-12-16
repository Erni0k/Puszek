from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import discord
import pytest

from bot.core.bot import discover_cogs
from bot.core.required_permissions import (
    CORE,
    NATIVE_AUTOMOD,
    OPTIONAL_FEATURES,
    REQUIRED_PERMISSIONS,
    all_features,
    invite_permissions,
    invite_url,
)
from bot.tools import invite

COGS = {name.rsplit(".", 1)[1] for name in discover_cogs()}
PERMISSIONS_PAGE = Path(__file__).resolve().parents[1] / "docs" / "permissions.md"


def test_permission_names_are_real() -> None:
    for need in REQUIRED_PERMISSIONS:
        assert getattr(discord.Permissions(**{need.permission: True}), need.permission)


def test_features_are_known() -> None:
    assert all_features() <= COGS | {CORE, "bootstrap"} | OPTIONAL_FEATURES


def test_no_administrator() -> None:
    perms = invite_permissions(optional=OPTIONAL_FEATURES)
    assert not perms.administrator
    assert "administrator" not in {need.permission for need in REQUIRED_PERMISSIONS}


def test_optional_features_are_off_by_default() -> None:
    assert not invite_permissions().manage_guild
    assert invite_permissions(optional=[NATIVE_AUTOMOD]).manage_guild


def test_excluding_everything_leaves_core() -> None:
    perms = invite_permissions(exclude=all_features())
    core = {n.permission for n in REQUIRED_PERMISSIONS if n.features == (CORE,)}
    assert perms == discord.Permissions(**dict.fromkeys(core, True))


def test_permission_stays_while_one_feature_needs_it() -> None:
    perms = invite_permissions(exclude=["events", "automod"])
    assert not perms.create_events
    assert perms.manage_messages  # moderation still needs it


def test_invite_url() -> None:
    url = invite_url(42, discord.Permissions(view_channel=True), guild_id=7)
    query = parse_qs(urlsplit(url).query)
    assert query["client_id"] == ["42"]
    assert query["scope"] == ["bot applications.commands"]
    assert query["permissions"] == [str(discord.Permissions(view_channel=True).value)]
    assert query["guild_id"] == ["7"]
    assert query["disable_guild_select"] == ["true"]


def test_invite_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert invite.main(["42", "--exclude", "events"]) == 0
    out = capsys.readouterr().out
    assert "create_events" not in out
    assert "client_id=42" in out


@pytest.mark.parametrize("need", REQUIRED_PERMISSIONS, ids=lambda n: n.permission)
def test_docs_list_permission(need) -> None:
    name = need.permission.replace("_", " ")
    shown = {"view channel": "view channels", "manage guild": "manage server"}.get(name, name)
    assert shown in PERMISSIONS_PAGE.read_text(encoding="utf-8").lower()
