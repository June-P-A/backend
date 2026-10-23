from datetime import UTC, datetime
from uuid import UUID, uuid4

from beanie import Document, Insert, Replace, Save, before_event
from pydantic import Field


def utc_now() -> datetime:
    return datetime.now(UTC)


class FinanceDocument(Document):
    """Base for finance documents: UUID primary key and creation timestamp."""

    id: UUID = Field(default_factory=uuid4)
    created_at: datetime = Field(default_factory=utc_now)


class TimestampedDocument(FinanceDocument):
    """Adds an `updated_at` that is refreshed on every write."""

    updated_at: datetime = Field(default_factory=utc_now)

    @before_event(Insert, Replace, Save)
    def _touch_updated_at(self) -> None:
        self.updated_at = utc_now()
