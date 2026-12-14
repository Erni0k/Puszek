from __future__ import annotations

import pytest

ENV_VARS = (
    "DISCORD_TOKEN",
    "GUILD_ID",
    "DATABASE_URL",
    "LOG_LEVEL",
    "CONFIG_PATH",
    "TICKET_HASH_SALT",
    "NVD_API_KEY",
    "HEARTBEAT_URL",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Isolate tests from the developer's environment and .env file."""
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
