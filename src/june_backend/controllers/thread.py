from june_backend.controllers.ui_stream import to_ui_messages, with_approvals
from june_backend.models.chat import UIMessage
from june_backend.schemas.thread import ThreadResponse
from june_backend.services.thread import thread_service


async def list_threads() -> list[ThreadResponse]:
    return [ThreadResponse.model_validate(thread) for thread in await thread_service.recent()]


async def get_thread_messages(thread_id: str) -> list[UIMessage]:
    messages, waiting = await thread_service.state(thread_id)
    return with_approvals(to_ui_messages(messages), waiting)


async def delete_thread(thread_id: str) -> None:
    await thread_service.delete(thread_id)
