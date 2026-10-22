from typing import Literal

from langgraph.graph import END

from june_backend.agent.state import AgentState


def should_continue(state: AgentState) -> Literal["tool_node", "__end__"]:
    """Route to the tool node if the LLM made a tool call, otherwise finish."""
    if state["messages"][-1].tool_calls:
        return "tool_node"
    return END
