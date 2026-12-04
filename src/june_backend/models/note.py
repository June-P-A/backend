from pydantic import Field
from pymongo import IndexModel

from june_backend.models.base import TimestampedDocument


class Note(TimestampedDocument):
    """Something the user asked June to remember, e.g. "my passport expires in June"."""

    content: str = Field(min_length=1, max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=10)
    pinned: bool = False  # pinned notes are always in front of the Coordinator

    class Settings:
        name = "notes"
        indexes = [
            IndexModel([("content", "text"), ("tags", "text")], name="ix_text"),
            IndexModel([("pinned", -1), ("updated_at", -1)], name="ix_pinned_recent"),
        ]
