from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field

from june_backend.schemas.common import PatchModel, RequestModel, ResponseModel

Tag = Annotated[str, Field(min_length=1, max_length=30)]
Content = Annotated[str, Field(min_length=1, max_length=2000)]
Tags = Annotated[list[Tag], Field(max_length=10)]


class NoteCreate(RequestModel):
    content: Content
    tags: Tags = []
    pinned: bool = False


class NoteUpdate(PatchModel):
    content: Content | None = None
    tags: Tags | None = None
    pinned: bool | None = None


class NoteResponse(ResponseModel):
    id: UUID
    content: str
    tags: list[str]
    pinned: bool
    created_at: datetime
    updated_at: datetime
