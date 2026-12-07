"""Alembic environment. Uses DATABASE_URL and the models of every cog."""

from __future__ import annotations

import asyncio
import importlib
import os
import pkgutil
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection

from bot import cogs
from bot.core import models as core_models  # noqa: F401 - registers core tables
from bot.db.base import Base, create_engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

DEFAULT_URL = "sqlite+aiosqlite:///data/puszek.db"
database_url = os.environ.get("DATABASE_URL", DEFAULT_URL)


def _import_cog_models() -> None:
    """Import ``bot.cogs.<name>.models`` for each cog so tables register on Base."""
    for module in pkgutil.iter_modules(cogs.__path__):
        if module.ispkg and not module.name.startswith("_"):
            try:
                importlib.import_module(f"{cogs.__name__}.{module.name}.models")
            except ModuleNotFoundError as exc:
                if exc.name != f"{cogs.__name__}.{module.name}.models":
                    raise


_import_cog_models()
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,  # SQLite needs batch mode for ALTER TABLE
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_engine(database_url)
    async with engine.connect() as connection:
        await connection.run_sync(_do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
