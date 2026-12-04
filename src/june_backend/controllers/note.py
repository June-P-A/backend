from collections.abc import Iterable
from uuid import UUID

from june_backend.models.note import Note
from june_backend.schemas.note import NoteCreate, NoteResponse, NoteUpdate
from june_backend.services.note import note_service


def _responses(notes: Iterable[Note]) -> list[NoteResponse]:
    return [NoteResponse.model_validate(note) for note in notes]


async def create_note(data: NoteCreate) -> NoteResponse:
    return NoteResponse.model_validate(await note_service.create(data))


async def list_notes(pinned: bool | None = None, limit: int = 50) -> list[NoteResponse]:
    return _responses(await note_service.recent(pinned, limit))


async def search_notes(query: str, limit: int = 20) -> list[NoteResponse]:
    return _responses(await note_service.search(query, limit))


async def get_note(note_id: UUID) -> NoteResponse:
    return NoteResponse.model_validate(await note_service.get(note_id))


async def update_note(note_id: UUID, data: NoteUpdate) -> NoteResponse:
    return NoteResponse.model_validate(await note_service.update(note_id, data))


async def delete_note(note_id: UUID) -> None:
    await note_service.delete(note_id)
