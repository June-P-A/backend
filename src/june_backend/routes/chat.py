from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from june_backend.controllers.ui_stream import stream_ui_chat
from june_backend.models.chat import UIChatRequest

router = APIRouter()


@router.post("/chat/ui-stream")
async def chat_ui_stream(req: UIChatRequest) -> StreamingResponse:
    """Chat endpoint for the AI SDK `useChat` hook (UI Message Stream protocol)."""
    return StreamingResponse(
        stream_ui_chat(req.id, req.message, req.resume),
        media_type="text/event-stream",
        headers={
            "x-vercel-ai-ui-message-stream": "v1",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
