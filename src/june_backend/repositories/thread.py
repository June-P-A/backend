from june_backend.exceptions import NotFoundError
from june_backend.models.thread import Thread


class ThreadRepository:
    async def get(self, thread_id: str) -> Thread | None:
        return await Thread.get(thread_id)

    async def get_or_raise(self, thread_id: str) -> Thread:
        thread = await self.get(thread_id)
        if thread is None:
            raise NotFoundError(f"Thread {thread_id} not found")
        return thread

    async def recent(self, limit: int) -> list[Thread]:
        return await Thread.find_all().sort("-updated_at").limit(limit).to_list()

    async def add(self, thread: Thread) -> Thread:
        return await thread.insert()

    async def save(self, thread: Thread) -> Thread:
        return await thread.save()

    async def delete(self, thread: Thread) -> None:
        await thread.delete()
