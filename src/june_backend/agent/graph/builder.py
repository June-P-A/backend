from collections.abc import Sequence

from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph

from june_backend.agent.graph.edges import should_continue
from june_backend.agent.graph.nodes import make_llm_call, make_tool_node
from june_backend.agent.llm import model
from june_backend.agent.state import AgentState


def build_agent(tools: Sequence[BaseTool]):
    builder = StateGraph(AgentState)

    builder.add_node("llm_call", make_llm_call(model, tools))
    builder.add_node("tool_node", make_tool_node(tools))

    builder.add_edge(START, "llm_call")
    builder.add_conditional_edges("llm_call", should_continue, ["tool_node", END])
    builder.add_edge("tool_node", "llm_call")

    return builder.compile()
