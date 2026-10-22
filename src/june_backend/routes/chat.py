from fastapi import APIRouter
from fastapi.sse import EventSourceResponse, ServerSentEvent
from src.june_backend.models.chat import ChatRequest
from collections.abc import AsyncIterable

router = APIRouter()

@router.post("/chat/stream", response_class=EventSourceResponse)
async def chat_stream(req:ChatRequest)->AsyncIterable[ServerSentEvent]:
        print(f"Received message: {req.message}")
      # Temporary example; replace with your Coordinator Agent.
        yield ServerSentEvent(
            data={"status": "Thinking..."},
            event="status",
        )
        response = f"You said: {req.message}"

        for word in response.split():
            yield ServerSentEvent(
                data={"text": word + " "},
                event="token",
            )
        yield ServerSentEvent(
            data={"status": "completed"},
            event="done",
        )
