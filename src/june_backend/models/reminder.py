from datetime import datetime
from enum import StrEnum

from pydantic import Field
from pymongo import IndexModel

from june_backend.models.base import TimestampedDocument


class ReminderStatus(StrEnum):
    PENDING = "pending"  # waiting for its time
    SENDING = "sending"  # claimed by the sender; reclaimed if it never finishes
    SENT = "sent"
    FAILED = "failed"  # gave up after repeated attempts
    CANCELLED = "cancelled"


class Repeat(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"


class Reminder(TimestampedDocument):
    """A message to send to the user at a given time, once or repeatedly."""

    text: str = Field(min_length=1, max_length=500)
    due_at: datetime
    repeat: Repeat | None = None
    status: ReminderStatus = ReminderStatus.PENDING
    claimed_at: datetime | None = None
    attempts: int = 0
    sent_at: datetime | None = None
    late: bool = False  # the last send happened well after its time, e.g. the computer was off

    class Settings:
        name = "reminders"
        indexes = [IndexModel([("status", 1), ("due_at", 1)], name="ix_status_due")]
