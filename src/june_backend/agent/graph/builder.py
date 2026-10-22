from langgraph.graph import END, START, StateGraph

from june_backend.agent.graph.edges import should_continue
from june_backend.agent.graph.nodes import llm_call, tool_node
from june_backend.agent.state import AgentState


def build_agent():
    builder = StateGraph(AgentState)

    builder.add_node("llm_call", llm_call)
    builder.add_node("tool_node", tool_node)

    builder.add_edge(START, "llm_call")
    builder.add_conditional_edges("llm_call", should_continue, ["tool_node", END])
    builder.add_edge("tool_node", "llm_call")

    return builder.compile()
