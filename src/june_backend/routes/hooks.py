"""Hooks that outside services call: Telegram's webhook, and a scheduler that sends due reminders.

They live outside /api because the callers can't send June's service key. Each checks its own secret instead,
which can do nothing but this one job, and is answered 404 (as if absent) while that secret isn't set.
"""

import hmac
from typing import Annotated, Any

from fastapi import APIRouter, Body, Header, HTTPException

from june_backend import config
from june_backend.controllers import reminder as reminders
from june_backend.controllers.telegram_chat import TelegramChat
from june_backend.services.telegram import telegram_service

router = APIRouter(prefix="/hooks", include_in_schema=False)

# Nothing runs between requests where these hooks are used, so deletions are left to the scheduler.
_chat = TelegramChat(telegram_service, deletes_later=False)


def _check(secret: str | None, given: str | None) -> None:
    if secret is None:
        raise HTTPException(404)
    if not hmac.compare_digest((given or "").encode(), secret.encode()):
        raise HTTPException(401)


@router.post("/telegram")
async def telegram(
    update: Annotated[dict[str, Any], Body()],
    token: Annotated[str | None, Header(alias="X-Telegram-Bot-Api-Secret-Token")] = None,
) -> dict[str, bool]:
    """Telegram calls this with each message and button press. Failures are told to the user, not to Telegram,
    which would only send the same update again."""
    _check(config.TELEGRAM_WEBHOOK_SECRET, token)
    if telegram_service.configured:
        await _chat.receive(update)
    return {"ok": True}


@router.api_route("/cron", methods=["GET", "POST"])
async def cron(authorization: Annotated[str | None, Header()] = None) -> dict[str, int]:
    """Call every minute: sends due reminders and deletes account-number messages whose time is up."""
    _check(config.CRON_SECRET, (authorization or "").removeprefix("Bearer "))
    sent = await reminders.deliver_due_reminders()
    deleted = await _chat.delete_due_messages() if telegram_service.configured else 0
    return {"sent": sent, "deleted": deleted}
