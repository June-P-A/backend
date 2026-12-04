from typing import Annotated

from fastapi import APIRouter, Query

from june_backend.controllers import calendar as controller
from june_backend.schemas.calendar import EventCreate, EventQuery, EventResponse, EventUpdate, FreeSlot
from june_backend.schemas.common import LocalDateTime

router = APIRouter(prefix="/calendar", tags=["calendar"])


@router.get("/events", response_model=list[EventResponse])
async def list_events(query: Annotated[EventQuery, Query()]) -> list[EventResponse]:
    """Events between `start` and `end` (at most 31 days). A time without an offset is on the user's clock."""
    return await controller.list_events(query)


@router.get("/free-slots", response_model=list[FreeSlot])
async def free_slots(
    start: Annotated[LocalDateTime, Query()],
    end: Annotated[LocalDateTime, Query()],
    minutes: Annotated[int, Query(ge=15, le=480)] = 60,
) -> list[FreeSlot]:
    return await controller.find_free_slots(start, end, minutes)


@router.get("/events/{event_id}", response_model=EventResponse)
async def get_event(event_id: str) -> EventResponse:
    return await controller.get_event(event_id)


@router.post("/events", response_model=EventResponse, status_code=201)
async def create_event(data: EventCreate) -> EventResponse:
    """Adds the event to the user's own calendar. No invitations are sent."""
    return await controller.create_event(data)


@router.patch("/events/{event_id}", response_model=EventResponse)
async def update_event(event_id: str, data: EventUpdate) -> EventResponse:
    return await controller.update_event(event_id, data)


@router.delete("/events/{event_id}", status_code=204)
async def delete_event(event_id: str) -> None:
    await controller.delete_event(event_id)
