from collections.abc import Mapping, Sequence
from typing import Annotated, Any

from langchain.agents import create_agent
from langchain.messages import HumanMessage
from langchain.tools import tool
from langchain_core.tools import BaseTool
from pydantic import Field

from june_backend.agent.middleware import AgentModelMiddleware, instructions, privacy, run_limits, tool_safety
from june_backend.agent.models import NO_MODEL
from june_backend.agent.tools import approvals
from june_backend.models.llm import AgentName

_MAX_TOOLS = 8


def build_dynamic_agent(job: str, tools: Sequence[BaseTool]) -> Any:
    """A helper made for one job: the Coordinator's description of it, and only the tools it named.

    Every write asks the user first, with no exceptions (the specialists skip approval for a few everyday
    writes; this one does not). It has no way to call other agents, and tight limits.
    """
    return create_agent(
        NO_MODEL,
        tools=list(tools),
        middleware=[
            AgentModelMiddleware(AgentName.DYNAMIC),
            instructions("dynamic", values={"{job}": job}),
            *approvals(tools),  # before tool_safety, so it wraps it
            *tool_safety(),
            *run_limits(model_calls=8, tool_calls=10),
            *privacy(),  # last: it sees exactly what is sent
        ],
        name="dynamic",
    )


def run_dynamic_agent(catalog: Mapping[str, BaseTool]) -> BaseTool:
    """The Coordinator's way to hand a job to a helper it describes itself, using tools from `catalog`.

    `catalog` is every tool a specialist may use, and nothing else: the helper cannot be given anything
    outside it, however it is asked. It is built when called, from the arguments, so after an approval pause the
    same helper is rebuilt.
    """
    names = ", ".join(sorted(catalog))
    description = (
        "Hand a job to a helper that you describe yourself, when the job crosses several areas and no single "
        "specialist (Money Manager, Memorizer, Task Manager) covers it. Prefer a specialist whenever one fits. "
        f"`instructions` says what the helper is and how to do the job. `tool_names` are the tools it may use, at most "
        f"{_MAX_TOOLS}, chosen from: {names}. `task` is the job, with every detail it needs, since it cannot see this "
        "conversation. The app asks the user to approve changes, so do not ask for confirmation. Returns its answer."
    )

    @tool("run_dynamic_agent", description=description)
    async def run(
        instructions: Annotated[str, Field(min_length=1, max_length=2000)],
        tool_names: Annotated[list[str], Field(min_length=1, max_length=_MAX_TOOLS)],
        task: Annotated[str, Field(min_length=1, max_length=4000)],
    ) -> str:
        unknown = sorted({name for name in tool_names if name not in catalog})
        if unknown:
            # Returned, not raised, so the Coordinator reads it and can choose again.
            return f"Not available: {', '.join(unknown)}. Choose from: {names}."
        chosen = [catalog[name] for name in dict.fromkeys(tool_names)]
        result = await build_dynamic_agent(instructions, chosen).ainvoke({"messages": [HumanMessage(content=task)]})
        return result["messages"][-1].text or "It gave no answer."

    return run
