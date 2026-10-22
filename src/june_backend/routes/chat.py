from collections.abc import AsyncIterable

from fastapi import APIRouter
from fastapi.sse import EventSourceResponse, ServerSentEvent

from june_backend.controllers.chat import stream_chat
from june_backend.models.chat import ChatRequest

router = APIRouter()


@router.post("/chat/stream", response_class=EventSourceResponse)
async def chat_stream(req: ChatRequest) -> AsyncIterable[ServerSentEvent]:
    async for event in stream_chat(req.message):
        yield event
