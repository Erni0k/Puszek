"""Module (cog) enable/disable state."""

from __future__ import annotations

from discord import app_commands
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from bot import cogs
from bot.core.models import ModuleState

# Modules that cannot be disabled: without them the bot cannot be managed.
PROTECTED_MODULES = frozenset({"admin", "system"})

_PREFIX = f"{cogs.__name__}."

AnyCommand = app_commands.Command | app_commands.Group | app_commands.ContextMenu


def module_of(obj: object) -> str | None:
    """Return the module name (``bot.cogs.<name>``) an object's class belongs to."""
    path = type(obj).__module__
    if not path.startswith(_PREFIX):
        return None
    return path[len(_PREFIX) :].split(".", 1)[0]


def command_module(command: AnyCommand) -> str | None:
    """Return the module a top-level app command or group belongs to."""
    if isinstance(command, app_commands.Group):
        command = next(c for c in command.walk_commands() if isinstance(c, app_commands.Command))
    return module_of(getattr(command, "binding", None))


class ModuleRegistry:
    """Cached module states. Modules without a stored state are enabled."""

    def __init__(self, session_factory: async_sessionmaker) -> None:
        self._session_factory = session_factory
        self._disabled: set[str] = set()

    async def load(self) -> None:
        async with self._session_factory() as session:
            rows = (await session.scalars(select(ModuleState))).all()
        self._disabled = {row.module for row in rows if not row.enabled}

    def is_enabled(self, module: str | None) -> bool:
        if module is None or module in PROTECTED_MODULES:
            return True
        return module not in self._disabled

    def is_enabled_for(self, obj: object) -> bool:
        """Whether the module that ``obj`` (a cog, view, ...) belongs to is enabled."""
        return self.is_enabled(module_of(obj))

    async def set_enabled(self, module: str, enabled: bool, *, actor_id: int | None = None) -> None:
        if module in PROTECTED_MODULES and not enabled:
            raise ValueError(f"Module {module} cannot be disabled")
        async with self._session_factory() as session, session.begin():
            row = await session.get(ModuleState, module)
            if row is None:
                row = ModuleState(module=module)
                session.add(row)
            row.enabled = enabled
            row.updated_by = actor_id
        if enabled:
            self._disabled.discard(module)
        else:
            self._disabled.add(module)
