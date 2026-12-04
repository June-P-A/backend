from collections.abc import Sequence
from typing import Any

from langchain.agents import create_agent
from langchain_core.tools import BaseTool

from june_backend.agent.middleware import AgentModelMiddleware, instructions, privacy, run_limits, tool_safety
from june_backend.agent.models import NO_MODEL
from june_backend.agent.tools import approvals, ask_agent
from june_backend.models.llm import AgentName

# What this agent may use from the notes MCP server: all of it. Reads, saving a note and the reminders run
# straight away; changing a note asks the user first, and deleting a note or cancelling a reminder asks them
# to confirm (see `approvals`).
TOOLS = (
    "list_notes",
    "search_notes",
    "save_note",
    "update_note",
    "delete_note",
    "list_reminders",
    "create_reminder",
    "snooze_reminder",
    "cancel_reminder",
)

# Saving a note or setting a reminder is what the user just asked for, and both can be undone afterwards.
_WITHOUT_APPROVAL = ("save_note", "create_reminder", "snooze_reminder")

_ASK = (
    "Ask the Memorizer to keep something the user told you to remember, to find or change what was kept, or to "
    "remind the user of something at a given time (once or repeating, sent to their Telegram). Use it only when "
    "the user wants something remembered or to be reminded, or asks about what they told you before. It cannot "
    "see this conversation, so write the task with everything it needs: the exact words to keep, and for a "
    "reminder what and when, with the date worked out. The app asks the user to approve changes and deletions, "
    "so do not ask for confirmation in the task. Returns its answer as text."
)


def build_memorizer_agent(tools: Sequence[BaseTool]) -> Any:
    return create_agent(
        NO_MODEL,
        tools=list(tools),
        middleware=[
            AgentModelMiddleware(AgentName.MEMORIZER),
            instructions("memorizer"),
            *approvals(tools, without=_WITHOUT_APPROVAL),  # before tool_safety, so it wraps it
            *tool_safety(),
            *run_limits(model_calls=10, tool_calls=10),
            *privacy(),  # last: it sees exactly what is sent
        ],
        name="memorizer",
    )


def ask_memorizer(agent: Any) -> BaseTool:
    return ask_agent("ask_memorizer", _ASK, agent)
