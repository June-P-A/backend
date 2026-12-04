from datetime import datetime

from june_backend.schemas.calendar import EventCreate, EventQuery, EventResponse, EventUpdate, FreeSlot
from june_backend.services.calendar import calendar_service


async def list_events(query: EventQuery) -> list[EventResponse]:
    return await calendar_service.search(query)


async def find_free_slots(start: datetime, end: datetime, minutes: int) -> list[FreeSlot]:
    return await calendar_service.free(start, end, minutes)


async def get_event(event_id: str) -> EventResponse:
    return await calendar_service.get(event_id)


async def create_event(data: EventCreate) -> EventResponse:
    return await calendar_service.create(data)


async def update_event(event_id: str, data: EventUpdate) -> EventResponse:
    return await calendar_service.update(event_id, data)


async def delete_event(event_id: str) -> None:
    await calendar_service.delete(event_id)
