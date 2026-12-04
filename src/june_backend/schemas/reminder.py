from datetime import datetime
from uuid import UUID

from pydantic import Field, computed_field

from june_backend import config
from june_backend.models.reminder import ReminderStatus, Repeat
from june_backend.schemas.common import LocalDateTime, RequestModel, ResponseModel


class ReminderCreate(RequestModel):
    text: str = Field(min_length=1, max_length=500)
    due_at: LocalDateTime
    repeat: Repeat | None = None


class ReminderSnooze(RequestModel):
    until: LocalDateTime


class ReminderResponse(ResponseModel):
    id: UUID
    text: str
    due_at: datetime
    repeat: Repeat | None
    status: ReminderStatus
    sent_at: datetime | None
    late: bool
    created_at: datetime

    @computed_field
    @property
    def due_local(self) -> str:
        """`due_at` on the user's clock, for people and models that shouldn't do time zone sums."""
        local = self.due_at.astimezone(config.local_timezone())
        return f"{local:%A %d %B %Y, %H:%M} ({local.tzname()})"
