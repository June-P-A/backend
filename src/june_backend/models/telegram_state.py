from datetime import datetime

from beanie import Document
from pydantic import BaseModel


class PendingDeletion(BaseModel):
    """A message with an account number, to be removed from the chat at `delete_at`."""

    message_id: int
    delete_at: datetime


class TelegramState(Document):
    """What the Telegram chat must remember across restarts. There is only one, with id "telegram"."""

    id: str = "telegram"
    # The conversation messages go to. A new day, or /new, starts another.
    thread_id: str | None = None
    pending_deletions: list[PendingDeletion] = []

    class Settings:
        name = "telegram_state"
