from datetime import UTC, datetime

from beanie import Document
from pydantic import Field
from pymongo import IndexModel


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Thread(Document):
    """One conversation with the agent. Its messages are kept by the agent, under this id."""

    id: str
    title: str = Field(max_length=80)
    created_at: datetime = Field(default_factory=_utc_now)
    updated_at: datetime = Field(default_factory=_utc_now)

    class Settings:
        name = "threads"
        indexes = [IndexModel([("updated_at", -1)], name="ix_updated_at")]
