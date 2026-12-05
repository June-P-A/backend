from datetime import datetime

from beanie import Document
from pydantic import BaseModel

from june_backend.models.chat import Answer


class PendingDeletion(BaseModel):
    """A message with an account number, to be removed from the chat at `delete_at`."""

    message_id: int
    delete_at: datetime


class TelegramState(Document):
    """What the Telegram chat must remember between restarts, and between webhook calls (each may run in a fresh
    process). There is only one, with id "telegram"."""

    id: str = "telegram"
    # The conversation messages go to. A new day, or /new, starts another.
    thread_id: str | None = None
    # Where the last message went, so an approval button pressed after midnight still finds its conversation.
    last_thread_id: str | None = None
    pending_deletions: list[PendingDeletion] = []
    # Approval answers given so far, kept until every open question has one.
    answers: dict[str, Answer] = {}
    # The newest webhook update handled, so one Telegram sends again is not handled twice.
    last_update_id: int | None = None

    class Settings:
        name = "telegram_state"
