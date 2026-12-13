"""Hooks that outside services call: Telegram's webhook, and a scheduler that sends due reminders.

They live outside /api because the callers can't send June's service key. Each checks its own secret instead,
which can do nothing but this one job, and is answered 404 (as if absent) while that secret isn't set.
"""

import hmac
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request

from june_backend import config
from june_backend.controllers import reminder as reminders
from june_backend.controllers.telegram_chat import TelegramChat
from june_backend.db import ensure_indexes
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
    request: Request,
    token: Annotated[str | None, Header(alias="X-Telegram-Bot-Api-Secret-Token")] = None,
) -> dict[str, bool]:
    """Telegram calls this with each message and button press. Failures are told to the user, not to Telegram,
    which would only send the same update again. The secret is checked before the body is even read."""
    _check(config.TELEGRAM_WEBHOOK_SECRET, token)
    try:
        update = await request.json()
    except ValueError:
        raise HTTPException(400) from None
    if not isinstance(update, dict):
        raise HTTPException(400)
    if telegram_service.configured:
        await _chat.receive(update)
    return {"ok": True}


@router.api_route("/cron", methods=["GET", "POST"])
async def cron(authorization: Annotated[str | None, Header()] = None) -> dict[str, int | str | bool]:
    """Call every minute: sends due reminders and calendar alerts, and deletes account-number messages whose time is up."""
    _check(config.CRON_SECRET, (authorization or "").removeprefix("Bearer "))
    # Cold starts skip the index check to answer the user sooner; this makes up for it, once per process.
    await ensure_indexes()
    sent = await reminders.deliver_due_reminders()
    deleted = await _chat.delete_due_messages() if telegram_service.configured else 0
    calendar = await reminders.deliver_calendar_alerts()
    return {
        "sent": sent,
        "deleted": deleted,
        "alerts": calendar.sent,
        # Why calendar messages did or didn't go out, so one call tells what is wrong.
        "calendar": calendar.status,
        "local_time": calendar.local_time,
        "agenda_due": calendar.agenda_due,
        "agenda": calendar.agenda,
    }
