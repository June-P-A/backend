from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from pymongo import ReturnDocument

from june_backend.models.reminder import Reminder, ReminderStatus
from june_backend.repositories.base import BaseRepository

MAX_ATTEMPTS = 5
# A sender that claimed a reminder and never finished (the app stopped) is assumed dead after this long.
STUCK_AFTER = timedelta(minutes=5)


class ReminderRepository(BaseRepository[Reminder]):
    model = Reminder

    async def search(self, status: ReminderStatus | None, limit: int) -> list[Reminder]:
        conditions = [] if status is None else [Reminder.status == status]
        return await Reminder.find_many(*conditions).sort("due_at").limit(limit).to_list()

    async def same_pending(self, text: str, due_at: datetime) -> Reminder | None:
        return await Reminder.find_one(
            Reminder.text == text, Reminder.due_at == due_at, Reminder.status == ReminderStatus.PENDING
        )

    async def update_pending(self, reminder_id: UUID, changes: dict[str, Any]) -> bool:
        """Change a reminder only if nothing has started sending it. False means it was too late."""
        result = await Reminder.get_pymongo_collection().update_one(
            {"_id": reminder_id, "status": ReminderStatus.PENDING}, {"$set": changes}
        )
        return result.modified_count == 1

    async def claim_due(self, now: datetime) -> Reminder | None:
        """Take the oldest reminder that is due, atomically, so two senders never send the same one.

        Also takes one whose sender stopped halfway (claimed long ago and still unfinished), up to a limit
        of attempts.
        """
        document = await Reminder.get_pymongo_collection().find_one_and_update(
            {
                "attempts": {"$lt": MAX_ATTEMPTS},
                "$or": [
                    {"status": ReminderStatus.PENDING, "due_at": {"$lte": now}},
                    {"status": ReminderStatus.SENDING, "claimed_at": {"$lte": now - STUCK_AFTER}},
                ],
            },
            {"$set": {"status": ReminderStatus.SENDING, "claimed_at": now}, "$inc": {"attempts": 1}},
            sort=[("due_at", 1)],
            return_document=ReturnDocument.AFTER,
        )
        return None if document is None else Reminder.model_validate(document)

    async def finish(self, reminder_id: UUID, changes: dict[str, Any]) -> bool:
        """Record the outcome of a send, if this sender still holds the reminder."""
        result = await Reminder.get_pymongo_collection().update_one(
            {"_id": reminder_id, "status": ReminderStatus.SENDING}, {"$set": changes}
        )
        return result.modified_count == 1

    async def fail_exhausted(self, now: datetime) -> int:
        """Give up on reminders that were tried too often and are stuck."""
        result = await Reminder.get_pymongo_collection().update_many(
            {
                "status": ReminderStatus.SENDING,
                "attempts": {"$gte": MAX_ATTEMPTS},
                "claimed_at": {"$lte": now - STUCK_AFTER},
            },
            {"$set": {"status": ReminderStatus.FAILED}},
        )
        return result.modified_count
