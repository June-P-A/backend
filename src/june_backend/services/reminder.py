import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from dateutil.relativedelta import relativedelta

from june_backend import config
from june_backend.exceptions import BusinessRuleError
from june_backend.models.reminder import Reminder, ReminderStatus, Repeat
from june_backend.repositories.reminder import ReminderRepository
from june_backend.schemas.reminder import ReminderCreate
from june_backend.services.base import build

logger = logging.getLogger(__name__)

# A reminder sent this long after its time is marked late (the computer was off, say) and says so.
LATE_AFTER = timedelta(minutes=5)
# Slack for the time it takes to say "remind me now".
_PAST_GRACE = timedelta(minutes=1)

_STEP = {
    Repeat.DAILY: relativedelta(days=1),
    Repeat.WEEKLY: relativedelta(weeks=1),
    Repeat.MONTHLY: relativedelta(months=1),
    Repeat.YEARLY: relativedelta(years=1),
}


def next_due(due_at: datetime, repeat: Repeat, now: datetime) -> datetime:
    """The first occurrence after `now`, on the same time of day by the user's clock.

    Counted from the original time, so a reminder on the 31st stays on the end of each month and one at 9am
    stays at 9am when the clocks change.
    """
    local = due_at.astimezone(config.local_timezone())
    step, count = _STEP[repeat], 1
    while (candidate := local + step * count) <= now:
        count += 1
    return candidate.astimezone(UTC)


def _check_future(moment: datetime, now: datetime) -> None:
    if moment < now - _PAST_GRACE:
        local_now = now.astimezone(config.local_timezone())
        raise BusinessRuleError(f"That time has already passed. It is now {local_now:%A %d %B %Y, %H:%M}.")


class ReminderService:
    def __init__(self, reminders: ReminderRepository | None = None) -> None:
        self._reminders = reminders or ReminderRepository()

    async def create(self, data: ReminderCreate) -> Reminder:
        _check_future(data.due_at, datetime.now(UTC))
        existing = await self._reminders.same_pending(data.text, data.due_at)
        if existing is not None:
            return existing  # asking twice must not make it ring twice
        return await self._reminders.add(build(Reminder, data.model_dump()))

    async def search(self, status: ReminderStatus | None = ReminderStatus.PENDING, limit: int = 50) -> list[Reminder]:
        return await self._reminders.search(status, limit)

    async def snooze(self, reminder_id: UUID, until: datetime) -> Reminder:
        _check_future(until, datetime.now(UTC))
        reminder = await self._reminders.get_or_raise(reminder_id)
        if not await self._reminders.update_pending(reminder_id, {"due_at": until, "attempts": 0}):
            raise BusinessRuleError("This reminder has already been sent or cancelled.")
        return await self._reminders.get_or_raise(reminder.id)

    async def cancel(self, reminder_id: UUID) -> Reminder:
        reminder = await self._reminders.get_or_raise(reminder_id)
        if not await self._reminders.update_pending(reminder_id, {"status": ReminderStatus.CANCELLED}):
            raise BusinessRuleError("This reminder has already been sent or cancelled.")
        return await self._reminders.get_or_raise(reminder.id)

    async def get(self, reminder_id: UUID) -> Reminder:
        return await self._reminders.get_or_raise(reminder_id)

    async def deliver_due(
        self, send: Callable[[str, Reminder], Awaitable[object]], now: datetime | None = None
    ) -> int:
        """Send every reminder that is due, as `send(text, reminder)`. Returns how many were sent.

        Each one is claimed first (see `claim_due`), so several senders, or a restart in the middle, can't send
        one twice. If sending fails, the claim simply expires and it is tried again, up to a limit. A crash
        between sending and recording it can repeat a message once; for a reminder that is acceptable.
        """
        now = now or datetime.now(UTC)
        if failed := await self._reminders.fail_exhausted(now):
            logger.error("%d reminder(s) could not be sent and were given up on", failed)
        sent = 0
        while (reminder := await self._reminders.claim_due(now)) is not None:
            late = now - reminder.due_at > LATE_AFTER
            try:
                await send(f"Reminder (late): {reminder.text}" if late else f"Reminder: {reminder.text}", reminder)
            except Exception:
                logger.warning("Reminder %s was not sent (attempt %d)", reminder.id, reminder.attempts, exc_info=True)
                continue
            outcome: dict = {"sent_at": now, "late": late, "claimed_at": None}
            if reminder.repeat:
                outcome |= {
                    "status": ReminderStatus.PENDING,
                    "due_at": next_due(reminder.due_at, reminder.repeat, now),
                    "attempts": 0,
                }
            else:
                outcome["status"] = ReminderStatus.SENT
            await self._reminders.finish(reminder.id, outcome)
            sent += 1
        return sent


reminder_service = ReminderService()
