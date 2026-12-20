from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select

from bot.cogs.panel.models import PanelSession
from bot.cogs.panel.sessions import SessionStore
from bot.db.base import Base, create_engine, create_session_factory
from bot.tools.panel_sessions import main


async def seed(database_url: str, users: list[int]) -> list[str]:
    engine = create_engine(database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    store = SessionStore(create_session_factory(engine), timedelta(hours=8))
    tokens = [(await store.create(user_id)).token for user_id in users]
    await engine.dispose()
    return tokens


async def remaining(database_url: str) -> int:
    engine = create_engine(database_url)
    async with create_session_factory(engine)() as session:
        count = len((await session.scalars(select(PanelSession))).all())
    await engine.dispose()
    return count


def test_revoke_all_ends_every_session(tmp_path, monkeypatch, capsys) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'puszek.db'}"
    asyncio.run(seed(url, [1, 1, 2]))
    monkeypatch.chdir(tmp_path)  # no .env here
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv("GUILD_ID", "1")
    monkeypatch.setenv("DATABASE_URL", url)

    assert main(["--revoke-all"]) == 0
    assert "Ended 3 panel session(s)" in capsys.readouterr().out
    assert asyncio.run(remaining(url)) == 0
    assert main(["--revoke-all"]) == 0
    assert "Ended 0 panel session(s)" in capsys.readouterr().out


def test_revoke_all_is_required(capsys) -> None:
    with pytest.raises(SystemExit):
        main([])


def test_invalid_settings(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    monkeypatch.setenv("GUILD_ID", "1")
    assert main(["--revoke-all"]) == 2
    assert "Invalid settings" in capsys.readouterr().err
