import logging
from collections.abc import AsyncIterable

from fastapi.sse import ServerSentEvent
from langchain.messages import HumanMessage

from june_backend.agent import get_agent, trace_config

logger = logging.getLogger(__name__)


def _status(text: str) -> ServerSentEvent:
    return ServerSentEvent(data={"status": text}, event="status")


async def stream_chat(message: str) -> AsyncIterable[ServerSentEvent]:
    """Run the agent on `message` and translate its stream into SSE events."""
    yield _status("Thinking...")

    try:
        async for mode, payload in get_agent().astream(
            {"messages": [HumanMessage(content=message)]},
            stream_mode=["messages", "updates"],
            config=trace_config(),
        ):
            if mode == "messages":
                chunk, metadata = payload
                if metadata.get("langgraph_node") == "llm_call" and chunk.text:
                    yield ServerSentEvent(data={"text": chunk.text}, event="token")
            elif "llm_call" in payload:
                for tool_call in payload["llm_call"]["messages"][-1].tool_calls:
                    yield _status(f"Using tool: {tool_call['name']}")
            elif "tool_node" in payload:
                yield _status("Thinking...")
    except Exception:
        logger.exception("Agent run failed")
        yield ServerSentEvent(
            data={"detail": "The agent failed to produce a response."},
            event="error",
        )
        return

    yield ServerSentEvent(data={"status": "completed"}, event="done")
