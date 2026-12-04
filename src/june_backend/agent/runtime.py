"""Builds the agents once at startup, because MCP tools can only be loaded asynchronously."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from langchain.mcp import MCPAdapter
from langchain_core.tools import BaseTool
from langgraph.checkpoint.mongodb import MongoDBSaver

from june_backend import config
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

logger = logging.getLogger(__name__)

_CHECKPOINTS = "agent_checkpoints"
_CHECKPOINT_WRITES = "agent_checkpoint_writes"

_agent = None


def get_agent():
    if _agent is None:
        raise RuntimeError("The agent is not ready; it is built when the app starts")
    return _agent


@asynccontextmanager
async def agent_lifespan() -> AsyncIterator[None]:
    """Connect the agents to the MCP servers (in this process, so no network or API key) and build them.

    Conversations are saved in MongoDB, so they survive a restart.
    """
    global _agent
    await llm_service.seed_default()
    async with AsyncExitStack() as stack:
        checkpointer = stack.enter_context(
            MongoDBSaver.from_conn_string(
                config.MONGODB_URI,
                db_name=config.MONGODB_DB,
                checkpoint_collection_name=_CHECKPOINTS,
                writes_collection_name=_CHECKPOINT_WRITES,
            )
        )
        mcp_tools: dict[str, list[BaseTool]] = {}
        for name, build_server in SERVER_BUILDERS.items():
            adapter = await stack.enter_async_context(MCPAdapter(build_server(secured=False)))
            mcp_tools[name] = await adapter.list_tools()
        money_tools = allowed(mcp_tools["finance"], money.TOOLS)
        logger.info("Money Manager tools: %s", ", ".join(tool.name for tool in money_tools))
        memorizer_tools = allowed(mcp_tools["notes"], memorizer.TOOLS)
        logger.info("Memorizer tools: %s", ", ".join(tool.name for tool in memorizer_tools))
        task_tools = allowed(mcp_tools["calendar"], task.TOOLS)
        logger.info("Task Manager tools: %s", ", ".join(tool.name for tool in task_tools))
        _agent = build_coordinator(
            [
                ask_money_manager(build_money_agent(money_tools)),
                ask_memorizer(build_memorizer_agent(memorizer_tools)),
                ask_task_manager(build_task_agent(task_tools)),
                run_dynamic_agent({tool.name: tool for tool in [*money_tools, *memorizer_tools, *task_tools]}),
            ],
            checkpointer,
        )
        try:
            yield
        finally:
            _agent = None
