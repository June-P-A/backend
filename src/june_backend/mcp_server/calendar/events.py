from datetime import datetime
from typing import Annotated

from fastmcp import Context
from pydantic import Field

from june_backend.controllers import calendar as controller
from june_backend.mcp_server.core.args import changes
from june_backend.mcp_server.core.confirm import confirm_destructive
from june_backend.mcp_server.core.toolkit import Toolkit
from june_backend.schemas.calendar import (
    Description,
    EventCreate,
    EventQuery,
    EventResponse,
    EventUpdate,
    FreeSlot,
    Location,
    Summary,
)

EventId = Annotated[str, Field(min_length=1, max_length=1024, description="Id of the event, from list_events")]
When = Annotated[datetime, Field(description="Date and time with the UTC offset, e.g. 2026-11-03T15:00:00+05:30")]


def register(kit: Toolkit) -> None:
    @kit.read
    async def list_events(
        start: When,
        end: When,
        query: Annotated[str | None, Field(min_length=1, max_length=200, description="Words in the title")] = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 25,
    ) -> list[EventResponse]:
        """List the events that happen between start and end (at most 31 days), in time order."""
        return await controller.list_events(EventQuery(start=start, end=end, query=query, limit=limit))

    @kit.read
    async def find_free_slots(
        start: When,
        end: When,
        minutes: Annotated[int, Field(ge=5, le=480, description="How long the free time must be")] = 30,
    ) -> list[FreeSlot]:
        """Find free time of at least `minutes` between start and end (at most 14 days), 08:00 to 20:00 each day."""
        return await controller.find_free_slots(start, end, minutes)

    @kit.write
    async def create_event(
        summary: Summary,
        start: When,
        end: When,
        all_day: Annotated[bool, Field(description="A whole-day event; only the dates of start and end are used")] = False,
        description: Description | None = None,
        location: Location | None = None,
    ) -> EventResponse:
        """Add an event to the calendar. Asks the user to approve it first. Sends no invitations."""
        data = EventCreate(
            summary=summary, start=start, end=end, all_day=all_day, description=description, location=location
        )
        return await controller.create_event(data)

    @kit.write
    async def update_event(
        event_id: EventId,
        summary: Summary | None = None,
        start: When | None = None,
        end: When | None = None,
        description: Description | None = None,
        location: Location | None = None,
    ) -> EventResponse:
        """Change an event's title, time (give both start and end), description or location. Asks the user to approve."""
        data = EventUpdate(
            **changes(summary=summary, start=start, end=end, description=description, location=location)
        )
        return await controller.update_event(event_id, data)

    @kit.destructive
    async def delete_event(event_id: EventId, ctx: Context) -> dict[str, str]:
        """Delete an event. Asks the user to confirm."""
        event = await controller.get_event(event_id)
        await confirm_destructive(ctx, f"Delete the event \"{event.summary}\" ({event.when})?")
        await controller.delete_event(event_id)
        return {"status": "deleted", "id": event_id}
