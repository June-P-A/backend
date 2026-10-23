from langchain.messages import SystemMessage, ToolMessage

from june_backend.agent.llm import model_with_tools
from june_backend.agent.prompts.prompts import SYSTEM_PROMPT
from june_backend.agent.state import AgentState
from june_backend.agent.tools import tools_by_name


async def llm_call(state: AgentState) -> dict:
    """LLM decides whether to call a tool or not."""
    response = await model_with_tools.ainvoke(
        [SystemMessage(content=SYSTEM_PROMPT)] + state["messages"]
    )
    return {
        "messages": [response],
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


async def tool_node(state: AgentState) -> dict:
    """Performs the tool calls requested by the last LLM message.

    A failing or unknown tool becomes an error ToolMessage, so the model can
    recover and the UI can show what went wrong.
    """
    result = []
    for tool_call in state["messages"][-1].tool_calls:
        tool = tools_by_name.get(tool_call["name"])
        if tool is None:
            result.append(
                ToolMessage(
                    content=f"Unknown tool: {tool_call['name']}",
                    tool_call_id=tool_call["id"],
                    status="error",
                )
            )
            continue
        try:
            observation = await tool.ainvoke(tool_call["args"])
        except Exception as exc:
            result.append(
                ToolMessage(
                    content=str(exc) or type(exc).__name__,
                    tool_call_id=tool_call["id"],
                    status="error",
                )
            )
            continue
        result.append(
            ToolMessage(content=str(observation), tool_call_id=tool_call["id"])
        )
    return {"messages": result}
