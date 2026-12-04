from uuid import UUID

from june_backend.models.note import Note
from june_backend.repositories.note import NoteRepository
from june_backend.schemas.note import NoteCreate, NoteUpdate
from june_backend.services.base import build, patched


class NoteService:
    def __init__(self, notes: NoteRepository | None = None) -> None:
        self._notes = notes or NoteRepository()

    async def create(self, data: NoteCreate) -> Note:
        """Save a note. Saving the same text again returns the note it already has."""
        existing = await self._notes.same_content(data.content)
        if existing is not None:
            return existing
        return await self._notes.add(build(Note, data.model_dump()))

    async def recent(self, pinned: bool | None = None, limit: int = 50) -> list[Note]:
        return await self._notes.recent(pinned, limit)

    async def search(self, query: str, limit: int = 20) -> list[Note]:
        return await self._notes.search(query, limit)

    async def get(self, note_id: UUID) -> Note:
        return await self._notes.get_or_raise(note_id)

    async def update(self, note_id: UUID, data: NoteUpdate) -> Note:
        return await self._notes.save(patched(await self._notes.get_or_raise(note_id), data))

    async def delete(self, note_id: UUID) -> None:
        await self._notes.delete(await self._notes.get_or_raise(note_id))


note_service = NoteService()
