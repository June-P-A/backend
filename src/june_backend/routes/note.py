from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from june_backend.controllers import note as controller
from june_backend.schemas.note import NoteCreate, NoteResponse, NoteUpdate

router = APIRouter(prefix="/notes", tags=["notes"])


@router.post("", response_model=NoteResponse, status_code=201)
async def create(data: NoteCreate) -> NoteResponse:
    return await controller.create_note(data)


@router.get("", response_model=list[NoteResponse])
async def list_all(
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    pinned: Annotated[bool | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[NoteResponse]:
    if q:
        return await controller.search_notes(q, limit)
    return await controller.list_notes(pinned, limit)


@router.get("/{note_id}", response_model=NoteResponse)
async def get_one(note_id: UUID) -> NoteResponse:
    return await controller.get_note(note_id)


@router.patch("/{note_id}", response_model=NoteResponse)
async def update(note_id: UUID, data: NoteUpdate) -> NoteResponse:
    return await controller.update_note(note_id, data)


@router.delete("/{note_id}", status_code=204)
async def delete(note_id: UUID) -> None:
    await controller.delete_note(note_id)
