from collections.abc import Sequence
from typing import Any

from langchain.agents import create_agent
from langchain_core.tools import BaseTool

from june_backend.agent.middleware import AgentModelMiddleware, instructions, privacy, run_limits, tool_safety
from june_backend.agent.models import NO_MODEL
from june_backend.agent.tools import approvals, ask_agent
from june_backend.models.llm import AgentName

# What this agent may use from the calendar MCP server: all of it. Looking things up runs straight away; creating
# or changing an event asks the user to approve it, and deleting one asks them to confirm (see `approvals`).
TOOLS = ("list_events", "find_free_slots", "create_event", "update_event", "delete_event")

_ASK = (
    "Ask the Task Manager to look at, add, change or remove events in the user's Google Calendar, or to find free "
    "time. Use it for meetings, appointments and anything with a time on the calendar. It cannot see this "
    "conversation, so write the task with everything it needs: what the event is, and the exact date and time "
    "worked out, with how long it lasts. The app asks the user to approve additions, changes and deletions, so do "
    "not ask for confirmation in the task. Returns its answer as text."
)


def build_task_agent(tools: Sequence[BaseTool]) -> Any:
    return create_agent(
        NO_MODEL,
        tools=list(tools),
        middleware=[
            AgentModelMiddleware(AgentName.TASK),
            instructions("task"),
            *approvals(tools),  # before tool_safety, so it wraps it
            *tool_safety(),
            *run_limits(model_calls=10, tool_calls=10),
            *privacy(),  # last: it sees exactly what is sent
        ],
        name="task",
    )


def ask_task_manager(agent: Any) -> BaseTool:
    return ask_agent("ask_task_manager", _ASK, agent)
