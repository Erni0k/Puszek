from __future__ import annotations

import asyncio

import pytest

from bot.utils.coalesce import Coalescer


async def test_calls_during_a_run_are_merged_into_one() -> None:
    coalescer = Coalescer()
    release = asyncio.Event()
    runs = []

    async def job() -> None:
        runs.append(1)
        await release.wait()

    first = asyncio.create_task(coalescer.run("poll", job))
    await asyncio.sleep(0)
    for _ in range(50):
        await coalescer.run("poll", job)
    assert len(runs) == 1
    release.set()
    await first
    assert len(runs) == 2
    await coalescer.run("poll", job)
    assert len(runs) == 3


async def test_keys_are_independent_and_errors_free_the_key() -> None:
    coalescer = Coalescer()
    runs = []

    async def fail() -> None:
        raise RuntimeError("boom")

    async def job() -> None:
        runs.append(1)
        await coalescer.run("other", other)

    async def other() -> None:
        runs.append(2)

    with pytest.raises(RuntimeError):
        await coalescer.run("poll", fail)
    await coalescer.run("poll", job)
    assert runs == [1, 2]
