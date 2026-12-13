from datetime import datetime
from uuid import UUID

from june_backend.models.reminder import ReminderStatus
from june_backend.schemas.reminder import ReminderCreate, ReminderResponse
from june_backend.services.calendar_alerts import CalendarRun, calendar_alert_service
from june_backend.services.reminder import reminder_service
from june_backend.services.reminder_delivery import deliver_due
from june_backend.services.telegram import telegram_service


async def create_reminder(data: ReminderCreate) -> ReminderResponse:
    return ReminderResponse.model_validate(await reminder_service.create(data))


async def list_reminders(status: ReminderStatus | None, limit: int = 50) -> list[ReminderResponse]:
    reminders = await reminder_service.search(status, limit)
    return [ReminderResponse.model_validate(reminder) for reminder in reminders]


async def get_reminder(reminder_id: UUID) -> ReminderResponse:
    return ReminderResponse.model_validate(await reminder_service.get(reminder_id))


async def snooze_reminder(reminder_id: UUID, until: datetime) -> ReminderResponse:
    return ReminderResponse.model_validate(await reminder_service.snooze(reminder_id, until))


async def cancel_reminder(reminder_id: UUID) -> ReminderResponse:
    return ReminderResponse.model_validate(await reminder_service.cancel(reminder_id))


def delivery_is_set_up() -> bool:
    """Whether reminders can reach the user at all."""
    return telegram_service.configured


async def deliver_due_reminders() -> int:
    """Send the reminders that are due now. For a scheduler to call where nothing runs in the background."""
    if not telegram_service.configured:
        return 0
    return await deliver_due(reminder_service, telegram_service)


async def deliver_calendar_alerts() -> CalendarRun:
    """Send the calendar alerts and morning agenda that are due now, and say why when nothing went out.
    For a scheduler, like `deliver_due_reminders`."""
    return await calendar_alert_service.deliver_due()


async def send_test_message() -> None:
    await telegram_service.send("June can reach you here. Reminders will arrive in this chat.")
