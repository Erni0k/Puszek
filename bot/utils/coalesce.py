"""Merging bursts of the same background job."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Hashable


class Coalescer:
    """Runs at most one job per key at a time.

    Calls that arrive while a job runs are merged into a single further run, so a hundred
    clicks on one poll cause a few message edits instead of a hundred queued ones. Jobs
    must read the current state themselves.
    """

    def __init__(self) -> None:
        # Key -> whether another run was asked for since the current one started
        self._again: dict[Hashable, bool] = {}

    async def run(self, key: Hashable, job: Callable[[], Awaitable[object]]) -> None:
        if key in self._again:
            self._again[key] = True
            return
        self._again[key] = True
        try:
            while self._again[key]:
                self._again[key] = False
                await job()
        finally:
            del self._again[key]
