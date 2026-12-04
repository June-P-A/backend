import asyncio
import logging

from june_backend.services.reminder import ReminderService
from june_backend.services.telegram import TelegramService

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 30


async def deliver_reminders(reminders: ReminderService, telegram: TelegramService) -> None:
    """Send due reminders to Telegram until cancelled. Reminders due while the app was off go out at startup."""
    while True:
        try:
            await reminders.deliver_due(telegram.send)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Checking reminders failed")
        await asyncio.sleep(INTERVAL_SECONDS)
