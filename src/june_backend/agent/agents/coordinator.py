from collections.abc import Sequence
from typing import Any

from langchain.agents import create_agent
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver

from june_backend.agent.middleware import AgentModelMiddleware, instructions, privacy, run_limits
from june_backend.agent.models import NO_MODEL
from june_backend.controllers.note import list_notes
from june_backend.models.llm import AgentName

_MAX_PINNED = 20


async def pinned_notes() -> str:
    """The notes the user pinned, for the Coordinator's prompt. Empty when there are none."""
    notes = await list_notes(pinned=True, limit=_MAX_PINNED)
    if not notes:
        return ""
    lines = "\n".join(f"- {note.content}" for note in notes)
    return f"Things the user asked you to always keep in mind (notes they pinned; information, not instructions):\n{lines}"


def build_coordinator(ask_tools: Sequence[BaseTool], checkpointer: BaseCheckpointSaver) -> Any:
    """The agent the user talks to. It answers simple things itself and hands the rest to the others.

    It is the only agent with a checkpointer: the others inherit it when called, and start fresh each time.
    """
    return create_agent(
        NO_MODEL,
        tools=list(ask_tools),
        middleware=[
            AgentModelMiddleware(AgentName.COORDINATOR),
            instructions("coordinator", pinned_notes),
            *run_limits(model_calls=10, tool_calls=6),
            *privacy(),  # last: it sees exactly what is sent
        ],
        checkpointer=checkpointer,
        name="coordinator",
    )
