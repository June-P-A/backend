from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastmcp import Context
from pydantic import Field

from june_backend.controllers import reminder as controller
from june_backend.mcp_server.core.confirm import confirm_destructive
from june_backend.mcp_server.core.toolkit import Toolkit
from june_backend.models.reminder import ReminderStatus, Repeat
from june_backend.schemas.reminder import ReminderCreate, ReminderResponse

ReminderId = Annotated[UUID, Field(description="Id of the reminder, from list_reminders")]
When = Annotated[
    datetime, Field(description="Date and time with the UTC offset, e.g. 2026-11-03T15:00:00+05:30")
]


class ReminderCreated(ReminderResponse):
    will_be_sent: bool  # false until Telegram is set up


def register(kit: Toolkit) -> None:
    @kit.read
    async def list_reminders(
        status: ReminderStatus | None = ReminderStatus.PENDING, limit: Annotated[int, Field(ge=1, le=50)] = 20
    ) -> list[ReminderResponse]:
        """List reminders by time. Only the waiting ones unless a status is given (null lists all)."""
        return await controller.list_reminders(status, limit)

    @kit.write
    async def create_reminder(
        text: Annotated[str, Field(min_length=1, max_length=500, description="What to remind the user of")],
        due_at: When,
        repeat: Annotated[Repeat | None, Field(description="Omit to remind once")] = None,
    ) -> ReminderCreated:
        """Remind the user at a given time, once or repeating. The reminder is sent to their Telegram."""
        reminder = await controller.create_reminder(ReminderCreate(text=text, due_at=due_at, repeat=repeat))
        return ReminderCreated(**reminder.model_dump(), will_be_sent=controller.delivery_is_set_up())

    @kit.write
    async def snooze_reminder(reminder_id: ReminderId, until: When) -> ReminderResponse:
        """Move a reminder that has not been sent yet to a later time."""
        return await controller.snooze_reminder(reminder_id, until)

    @kit.destructive
    async def cancel_reminder(reminder_id: ReminderId, ctx: Context) -> ReminderResponse:
        """Cancel a reminder that has not been sent. Asks the user to confirm."""
        reminder = await controller.get_reminder(reminder_id)
        await confirm_destructive(ctx, f"Cancel the reminder \"{reminder.text}\" ({reminder.due_local})?")
        return await controller.cancel_reminder(reminder_id)
