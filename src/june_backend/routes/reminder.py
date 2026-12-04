from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from june_backend.controllers import reminder as controller
from june_backend.models.reminder import ReminderStatus
from june_backend.schemas.reminder import ReminderCreate, ReminderResponse, ReminderSnooze

router = APIRouter(prefix="/reminders", tags=["reminders"])


@router.post("", response_model=ReminderResponse, status_code=201)
async def create(data: ReminderCreate) -> ReminderResponse:
    return await controller.create_reminder(data)


@router.get("", response_model=list[ReminderResponse])
async def list_all(
    status: Annotated[ReminderStatus | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ReminderResponse]:
    return await controller.list_reminders(status, limit)


@router.get("/delivery")
async def delivery() -> dict[str, bool]:
    """Whether reminders can be sent (Telegram is set up)."""
    return {"configured": controller.delivery_is_set_up()}


@router.post("/delivery/test", status_code=204)
async def test_delivery() -> None:
    """Send a test message to the Telegram chat."""
    await controller.send_test_message()


@router.get("/{reminder_id}", response_model=ReminderResponse)
async def get_one(reminder_id: UUID) -> ReminderResponse:
    return await controller.get_reminder(reminder_id)


@router.post("/{reminder_id}/snooze", response_model=ReminderResponse)
async def snooze(reminder_id: UUID, data: ReminderSnooze) -> ReminderResponse:
    return await controller.snooze_reminder(reminder_id, data.until)


@router.delete("/{reminder_id}", response_model=ReminderResponse)
async def cancel(reminder_id: UUID) -> ReminderResponse:
    """Cancel a reminder that has not been sent. It is kept, as cancelled."""
    return await controller.cancel_reminder(reminder_id)
