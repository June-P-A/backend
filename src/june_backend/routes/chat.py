from collections.abc import AsyncIterable

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent

from june_backend.controllers.chat import stream_chat
from june_backend.controllers.ui_stream import stream_ui_chat
from june_backend.models.chat import ChatRequest, UIChatRequest

router = APIRouter()


@router.post("/chat/stream", response_class=EventSourceResponse)
async def chat_stream(req: ChatRequest) -> AsyncIterable[ServerSentEvent]:
    async for event in stream_chat(req.message):
        yield event


@router.post("/chat/ui-stream")
async def chat_ui_stream(req: UIChatRequest) -> StreamingResponse:
    """Chat endpoint for the AI SDK `useChat` hook (UI Message Stream protocol)."""
    return StreamingResponse(
        stream_ui_chat(req.messages),
        media_type="text/event-stream",
        headers={
            "x-vercel-ai-ui-message-stream": "v1",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
