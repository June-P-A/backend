import asyncio
import logging

from june_backend.models.reminder import Reminder
from june_backend.services.reminder import ReminderService
from june_backend.services.telegram import Button, TelegramService

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 30


def reminder_buttons(reminder: Reminder) -> list[Button]:
    """Under a delivered reminder: remind again later, or mark it done. Handled by `TelegramChat`, not the AI."""
    return [
        ("⏰ 10 min", f"r:{reminder.id}:a10"),
        ("1 hour", f"r:{reminder.id}:a60"),
        ("Tomorrow 9:00", f"r:{reminder.id}:atm"),
        ("✅ Done", f"r:{reminder.id}:d"),
    ]


async def deliver_reminders(reminders: ReminderService, telegram: TelegramService) -> None:
    """Send due reminders to Telegram until cancelled. Reminders due while the app was off go out at startup."""

    async def send(text: str, reminder: Reminder) -> None:
        await telegram.send(text, reminder_buttons(reminder))

    while True:
        try:
            await reminders.deliver_due(send)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Checking reminders failed")
        await asyncio.sleep(INTERVAL_SECONDS)
