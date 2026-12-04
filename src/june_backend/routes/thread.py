from fastapi import APIRouter

from june_backend.controllers.thread import delete_thread, get_thread_messages, list_threads
from june_backend.models.chat import UIMessage
from june_backend.schemas.thread import ThreadId, ThreadResponse

router = APIRouter(prefix="/threads", tags=["threads"])


@router.get("", response_model=list[ThreadResponse])
async def list_all() -> list[ThreadResponse]:
    """The most recently used conversations first."""
    return await list_threads()


@router.get("/{thread_id}/messages", response_model=list[UIMessage])
async def get_messages(thread_id: ThreadId) -> list[UIMessage]:
    """The conversation as AI SDK UI messages, to show it again."""
    return await get_thread_messages(thread_id)


@router.delete("/{thread_id}", status_code=204)
async def delete(thread_id: ThreadId) -> None:
    """Removes the conversation and its saved messages."""
    await delete_thread(thread_id)
