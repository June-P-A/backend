from datetime import UTC, datetime

from langchain.messages import AnyMessage
from langgraph.types import Interrupt

from june_backend.agent import is_running, ready_agent, run_config
from june_backend.agent.approvals import waiting_on
from june_backend.exceptions import ConflictError
from june_backend.models.thread import Thread
from june_backend.repositories.thread import ThreadRepository

_TITLE_LENGTH = 60


def _title(first_message: str) -> str:
    text = " ".join(first_message.split())
    return text if len(text) <= _TITLE_LENGTH else f"{text[: _TITLE_LENGTH - 1]}…"


class ThreadService:
    def __init__(self, threads: ThreadRepository | None = None) -> None:
        self._threads = threads or ThreadRepository()

    async def begin(self, thread_id: str, message: str) -> None:
        """Record that the thread is being used; the first message names a new thread."""
        thread = await self._threads.get(thread_id)
        if thread is None:
            await self._threads.add(Thread(id=thread_id, title=_title(message)))
        else:
            thread.updated_at = datetime.now(UTC)
            await self._threads.save(thread)

    async def recent(self, limit: int = 50) -> list[Thread]:
        return await self._threads.recent(limit)

    async def state(self, thread_id: str) -> tuple[list[AnyMessage], list[Interrupt]]:
        """The conversation, and the questions it is still waiting for the user to answer."""
        await self._threads.get_or_raise(thread_id)
        state = await (await ready_agent()).aget_state(run_config(thread_id))
        return state.values.get("messages", []), waiting_on(state)

    async def delete(self, thread_id: str) -> None:
        thread = await self._threads.get_or_raise(thread_id)
        if is_running(thread_id):
            raise ConflictError("This conversation is still running. Wait for it to finish, then delete it.")
        await (await ready_agent()).checkpointer.adelete_thread(thread_id)
        await self._threads.delete(thread)


thread_service = ThreadService()
