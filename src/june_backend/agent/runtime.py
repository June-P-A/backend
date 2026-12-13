"""Builds the agents on first use, because MCP tools can only be loaded asynchronously.

Not at startup: on Vercel every cold start would pay for loading the agent libraries and connecting the MCP
servers, and most requests (the finance pages) never use the agent. The first chat message pays instead, once
per process.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from june_backend import config

logger = logging.getLogger(__name__)

_CHECKPOINTS = "agent_checkpoints"
_CHECKPOINT_WRITES = "agent_checkpoint_writes"

_agent: Any = None
_stack: AsyncExitStack | None = None
_lock = asyncio.Lock()


async def ready_agent() -> Any:
    """The coordinator agent, built on the first call; later calls get the same one."""
    global _agent
    if _agent is None:
        async with _lock:
            if _agent is None:
                _agent = await _build()
    return _agent


async def _build() -> Any:
    """Connect the agents to the MCP servers (in this process, so no network or API key) and build them.

    Conversations are saved in MongoDB, so they survive a restart.
    """
    global _stack
    # Imported here: these libraries take seconds to load, which only the chat should pay for.
    from langchain.mcp import MCPAdapter
    from langgraph.checkpoint.mongodb import MongoDBSaver

    from june_backend.agent.agents import (
        ask_memorizer,
        ask_money_manager,
        ask_task_manager,
        build_coordinator,
        build_memorizer_agent,
        build_money_agent,
        build_task_agent,
        memorizer,
        money,
        run_dynamic_agent,
        task,
    )
    from june_backend.agent.tools import allowed
    from june_backend.mcp_server import SERVER_BUILDERS
    from june_backend.services.llm import llm_service

    await llm_service.seed_default()
    stack = AsyncExitStack()
    try:
        checkpointer = stack.enter_context(
            MongoDBSaver.from_conn_string(
                config.MONGODB_URI,
                db_name=config.MONGODB_DB,
                checkpoint_collection_name=_CHECKPOINTS,
                writes_collection_name=_CHECKPOINT_WRITES,
            )
        )
        mcp_tools = {}
        for name, build_server in SERVER_BUILDERS.items():
            adapter = await stack.enter_async_context(MCPAdapter(build_server(secured=False)))
            mcp_tools[name] = await adapter.list_tools()
        money_tools = allowed(mcp_tools["finance"], money.TOOLS)
        logger.info("Money Manager tools: %s", ", ".join(tool.name for tool in money_tools))
        memorizer_tools = allowed(mcp_tools["notes"], memorizer.TOOLS)
        logger.info("Memorizer tools: %s", ", ".join(tool.name for tool in memorizer_tools))
        task_tools = allowed(mcp_tools["calendar"], task.TOOLS)
        logger.info("Task Manager tools: %s", ", ".join(tool.name for tool in task_tools))
        agent = build_coordinator(
            [
                ask_money_manager(build_money_agent(money_tools)),
                ask_memorizer(build_memorizer_agent(memorizer_tools)),
                ask_task_manager(build_task_agent(task_tools)),
                run_dynamic_agent({tool.name: tool for tool in [*money_tools, *memorizer_tools, *task_tools]}),
            ],
            checkpointer,
        )
    except BaseException:
        await stack.aclose()
        raise
    _stack = stack
    return agent


@asynccontextmanager
async def agent_lifespan() -> AsyncIterator[None]:
    """Nothing to start: the agent is built on first use. On shutdown, close what building it opened."""
    global _agent, _stack
    try:
        yield
    finally:
        _agent = None
        if _stack is not None:
            stack, _stack = _stack, None
            await stack.aclose()
