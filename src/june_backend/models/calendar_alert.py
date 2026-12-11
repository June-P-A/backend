from datetime import datetime

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel

from june_backend.models.base import utc_now

KEEP_SECONDS = 10 * 24 * 60 * 60


class CalendarAlert(Document):
    """A calendar message that was sent to Telegram (an event alert or a day's agenda), kept so it goes out once."""

    id: str  # "alert|<event id>|<start>|<minutes>" or "agenda|<date>"
    sent_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "calendar_alerts"
        # Older than any reminder Google allows to be looked ahead for, so MongoDB can forget them.
        indexes = [IndexModel([("sent_at", ASCENDING)], expireAfterSeconds=KEEP_SECONDS)]
