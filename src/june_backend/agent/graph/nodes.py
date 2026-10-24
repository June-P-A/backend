import json
import logging
from collections.abc import Awaitable, Callable, Sequence

from langchain.messages import SystemMessage, ToolMessage
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool

from june_backend.agent.prompts.prompts import SYSTEM_PROMPT
from june_backend.agent.state import AgentState

logger = logging.getLogger(__name__)

Node = Callable[[AgentState], Awaitable[dict]]


def _result_text(message: ToolMessage) -> str:
    """The tool result as text. An empty MCP result (e.g. an empty list) has no text, only structured data."""
    if message.text:
        return message.text
    structured = (message.artifact or {}).get("structured_content") if isinstance(message.artifact, dict) else None
    if structured is None:
        return "No result."
    # MCP wraps non-object results (lists) as {"result": ...}; the text form of a result is unwrapped.
    if isinstance(structured, dict) and set(structured) == {"result"}:
        structured = structured["result"]
    return json.dumps(structured)


def make_llm_call(model: BaseChatModel, tools: Sequence[BaseTool]) -> Node:
    model_with_tools = model.bind_tools(tools)

    async def llm_call(state: AgentState) -> dict:
        """LLM decides whether to call a tool or not."""
        response = await model_with_tools.ainvoke(
            [SystemMessage(content=SYSTEM_PROMPT)] + state["messages"]
        )
        return {
            "messages": [response],
            "llm_calls": state.get("llm_calls", 0) + 1,
        }

    return llm_call


def make_tool_node(tools: Sequence[BaseTool]) -> Node:
    tools_by_name = {item.name: item for item in tools}

    async def tool_node(state: AgentState) -> dict:
        """Performs the tool calls requested by the last LLM message.

        A failing or unknown tool becomes an error ToolMessage, so the model can
        recover and the UI can show what went wrong.
        """
        result = []
        for tool_call in state["messages"][-1].tool_calls:
            tool = tools_by_name.get(tool_call["name"])
            if tool is None:
                logger.warning("Model called unknown or disallowed tool %r", tool_call["name"])
                result.append(
                    ToolMessage(
                        content=f"Unknown tool: {tool_call['name']}",
                        tool_call_id=tool_call["id"],
                        status="error",
                    )
                )
                continue
            try:
                # Invoking with the whole tool call returns a ToolMessage that already says
                # whether the tool failed (MCP tools report failures that way).
                observation = await tool.ainvoke(tool_call)
            except Exception as exc:
                logger.warning("Tool %s raised", tool_call["name"], exc_info=exc)
                result.append(
                    ToolMessage(
                        content=str(exc) or type(exc).__name__,
                        tool_call_id=tool_call["id"],
                        status="error",
                    )
                )
                continue
            # Results are flattened to text, which the UI stream parses back into JSON.
            result.append(
                ToolMessage(
                    content=_result_text(observation),
                    tool_call_id=tool_call["id"],
                    status=observation.status,
                )
            )
        return {"messages": result}

    return tool_node
