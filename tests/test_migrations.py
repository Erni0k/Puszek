"""The migrations on an empty database and on one from before modules were removed."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

MIGRATIONS = Path(__file__).resolve().parent.parent / "bot" / "db" / "migrations"
REMOVED_PREFIXES = ("tickets_", "suggestions_", "starboard_", "knowledge_")
# The last revisions of the core and of the removed modules before the removal.
BEFORE_REMOVAL = (
    "4a4bf18d0775",
    "59f09bd0b12a",
    "9da267ed94e1",
    "bc58db380d63",
    "de6e1430e44f",
)
PRIVATE_TEXT = "private ticket text"


@pytest.fixture
def database(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    return path


@pytest.fixture
def alembic_config() -> Config:
    # Built without alembic.ini, whose logging setup would turn off the loggers of other tests.
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    return config


def tables(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as db:
        return {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def fill_old_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.executemany(
            "INSERT INTO tickets_tickets (guild_id, category, author_id, opened_at, closed_at,"
            " transcript) VALUES (1, 'appeal', ?, '2026-01-01', '2026-01-02', ?)",
            [(author, PRIVATE_TEXT * 1000) for author in range(50)],
        )
        db.executemany(
            "INSERT INTO core_settings (key, value_type, value, updated_at)"
            " VALUES (?, 'channel', '5', '2026-01-01')",
            [("channels.suggestions",), ("channels.mod_log",)],
        )
        db.executemany(
            "INSERT INTO core_module_state (module, enabled, updated_at)"
            " VALUES (?, 0, '2026-01-01')",
            [("tickets",), ("feeds",)],
        )
        db.commit()


def test_empty_database(database, alembic_config) -> None:
    command.upgrade(alembic_config, "heads")
    assert {"core_settings", "moderation_cases"} <= tables(database)
    assert not [name for name in tables(database) if name.startswith(REMOVED_PREFIXES)]
    command.check(alembic_config)  # the models and the migrations agree


def test_database_with_removed_modules(database, alembic_config) -> None:
    for revision in BEFORE_REMOVAL:
        command.upgrade(alembic_config, revision)
    fill_old_database(database)
    assert PRIVATE_TEXT.encode() in database.read_bytes()

    command.upgrade(alembic_config, "heads")

    assert not [name for name in tables(database) if name.startswith(REMOVED_PREFIXES)]
    assert PRIVATE_TEXT.encode() not in database.read_bytes()
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT key FROM core_settings").fetchall() == [("channels.mod_log",)]
        assert db.execute("SELECT module FROM core_module_state").fetchall() == [("feeds",)]


def test_interrupted_removal_can_be_repeated(database, alembic_config) -> None:
    for revision in BEFORE_REMOVAL:
        command.upgrade(alembic_config, revision)
    with closing(sqlite3.connect(database)) as db:
        db.execute("DROP TABLE suggestions_votes")
        db.commit()
    command.upgrade(alembic_config, "heads")
    assert not [name for name in tables(database) if name.startswith(REMOVED_PREFIXES)]
