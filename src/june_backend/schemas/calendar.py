from datetime import datetime, timedelta
from typing import Annotated, Self

from pydantic import Field, model_validator

from june_backend.schemas.common import LocalDateTime, PatchModel, RequestModel, ResponseModel

Summary = Annotated[str, Field(min_length=1, max_length=200)]
Description = Annotated[str, Field(max_length=2000)]
Location = Annotated[str, Field(max_length=200)]

MAX_SEARCH_DAYS = 31


class EventCreate(RequestModel):
    summary: Summary
    start: LocalDateTime
    end: LocalDateTime
    all_day: bool = False
    description: Description | None = None
    location: Location | None = None

    @model_validator(mode="after")
    def _ends_after_it_starts(self) -> Self:
        if not self.all_day and self.end <= self.start:
            raise ValueError("The event must end after it starts")
        return self


class EventUpdate(PatchModel):
    """Change an event. Moving it needs both `start` and `end`."""

    nullable_fields = frozenset({"description", "location"})

    summary: Summary | None = None
    start: LocalDateTime | None = None
    end: LocalDateTime | None = None
    description: Description | None = None
    location: Location | None = None

    @model_validator(mode="after")
    def _moved_as_a_whole(self) -> Self:
        if (self.start is None) != (self.end is None):
            raise ValueError("To move an event give both start and end")
        if self.start and self.end and self.end <= self.start:
            raise ValueError("The event must end after it starts")
        return self


class EventQuery(RequestModel):
    start: LocalDateTime
    end: LocalDateTime
    query: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    limit: Annotated[int, Field(ge=1, le=50)] = 25

    @model_validator(mode="after")
    def _sensible_range(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        if self.end - self.start > timedelta(days=MAX_SEARCH_DAYS):
            raise ValueError(f"Look at no more than {MAX_SEARCH_DAYS} days at a time")
        return self


class EventResponse(ResponseModel):
    id: str
    summary: str
    when: str  # the time on the user's clock, in words
    start: str  # ISO 8601 on the user's clock, or a date for an all-day event
    end: str
    all_day: bool
    description: str | None = None
    location: str | None = None
    link: str | None = None


class FreeSlot(ResponseModel):
    when: str
    start: datetime
    end: datetime
    minutes: int
