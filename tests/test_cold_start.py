"""A cold start does only what every request needs, so the first page after a quiet spell loads in time."""

import asyncio
import subprocess
import sys

import pytest

from june_backend import config
from june_backend.agent import runtime
from june_backend.db import connection


@pytest.fixture
def beanie_calls(monkeypatch):
    calls = []

    async def init_beanie(**kwargs):
        calls.append(kwargs.get("skip_indexes", False))

    monkeypatch.setattr(connection, "init_beanie", init_beanie)
    monkeypatch.setattr(connection, "AsyncMongoClient", lambda *args, **kwargs: {config.MONGODB_DB: object()})
    monkeypatch.setattr(config, "MONGODB_URI", "mongodb://test")
    monkeypatch.setattr(connection, "_client", None)
    monkeypatch.setattr(connection, "_indexes_ensured", False)
    return calls


@pytest.mark.parametrize("serverless", [True, False])
async def test_indexes_are_checked_at_startup_only_off_vercel(monkeypatch, beanie_calls, serverless):
    monkeypatch.setattr(config, "SERVERLESS", serverless)
    await connection.connect_db()
    assert beanie_calls == [serverless]  # skip_indexes on Vercel
    # The cron hook makes up for it once per process, and only where startup skipped it.
    assert await connection.ensure_indexes() is serverless
    assert await connection.ensure_indexes() is False
    assert beanie_calls == ([True, False] if serverless else [False])


async def test_the_agent_is_built_once_on_first_use(monkeypatch):
    builds = []

    async def build():
        builds.append(1)
        await asyncio.sleep(0.01)  # two requests arrive while it builds
        return object()

    monkeypatch.setattr(runtime, "_build", build)
    monkeypatch.setattr(runtime, "_agent", None)
    first, second = await asyncio.gather(runtime.ready_agent(), runtime.ready_agent())
    assert first is second is await runtime.ready_agent()
    assert builds == [1]


def test_starting_the_app_does_not_load_the_agent_libraries():
    code = (
        "import sys, june_backend.main; "
        "print(','.join(m for m in ('langchain.mcp', 'june_backend.agent.agents', 'langgraph.checkpoint.mongodb') "
        "if m in sys.modules))"
    )
    loaded = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip()
    assert loaded == ""
