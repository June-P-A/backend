from pymongo.errors import DuplicateKeyError

from june_backend.models.calendar_alert import CalendarAlert


class CalendarAlertRepository:
    async def claim(self, key: str) -> bool:
        """Take the right to send this message. False when it was already taken, so it is never sent twice."""
        try:
            await CalendarAlert(id=key).insert()
        except DuplicateKeyError:
            return False
        return True

    async def release(self, key: str) -> None:
        """Give the claim back after a failed send, so the next check tries again."""
        await CalendarAlert.get_pymongo_collection().delete_one({"_id": key})
