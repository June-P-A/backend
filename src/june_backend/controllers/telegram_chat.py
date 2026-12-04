"""Talking to June in Telegram: the same agents and threads as the web chat, answered in the user's own chat.

Only messages from the one configured private chat are heard; anything else is ignored. Approvals are asked with
buttons. Like the web chat this needs no public address: it polls Telegram for new messages.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from june_backend import config
from june_backend.agent import get_agent, run_config
from june_backend.agent.approvals import pending
from june_backend.controllers.ui_stream import Outcome, run_chat
from june_backend.models.chat import Answer, UIMessage
from june_backend.services.telegram import TelegramService

logger = logging.getLogger(__name__)

_GREETING = (
    "Hello, I'm June. Message me here as you would in the app: ask about your money, tell me things to remember, "
    "ask for a reminder or about your calendar. I'll ask you here before I change anything, and reminders arrive in "
    "this chat."
)
_FAILED = "Something went wrong handling that. Please try again."
_BACKOFF_START, _BACKOFF_MAX = 1, 60

Run = Callable[..., Awaitable[Outcome]]


def thread_id() -> str:
    """Telegram conversations are kept per day, so a thread stays a size a model can read."""
    return f"telegram-{datetime.now(config.local_timezone()):%Y%m%d}"


def plain(text: str) -> str:
    """Telegram shows the model's Markdown asterisks as they are, so leave them out."""
    return text.replace("**", "").replace("__", "")


def _name(tool: str) -> str:
    text = tool.replace("_", " ")
    return text[:1].upper() + text[1:]


def _question(data: dict[str, Any]) -> str:
    if data["kind"] == "confirm":
        return data["message"]
    lines = [f"{_name(data['tool'])}:"]
    lines += [f"- {_name(key)}: {value}" for key, value in data["args"].items()]
    return "\n".join(lines) + "\n\nGo ahead?"


class TelegramChat:
    def __init__(self, telegram: TelegramService, run: Run = run_chat) -> None:
        self._telegram = telegram
        self._run = run
        self._answers: dict[str, Answer] = {}  # answered questions, until all that are open have been answered
        self._thread: str | None = None  # where the last message went, so a button pressed after midnight still works

    # --- receiving ------------------------------------------------------------------------------------

    async def poll_forever(self) -> None:
        """Handle messages as they arrive, until cancelled. A failure to reach Telegram is waited out, not fatal."""
        offset: int | None = None
        delay = _BACKOFF_START
        while True:
            try:
                updates = await self._telegram.updates(offset)
                delay = _BACKOFF_START
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Listening to Telegram failed; trying again in %d s", delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, _BACKOFF_MAX)
                continue
            if updates:
                # Confirmed before they are handled: a message is handled at most once, even if handling it crashes.
                offset = max(update["update_id"] for update in updates) + 1
            for update in updates:
                await self._handle_safely(update)

    async def _handle_safely(self, update: dict[str, Any]) -> None:
        try:
            await self.handle(update)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Handling a Telegram message failed")
            await self._tell(_FAILED)

    async def handle(self, update: dict[str, Any]) -> None:
        button = update.get("callback_query")
        message = (button or update).get("message") or {}
        sender = (button or message).get("from") or {}
        chat = message.get("chat") or {}
        if chat.get("id") != self._telegram.chat_id or chat.get("type") != "private" or sender.get("id") != chat.get("id"):
            logger.warning("Ignored a Telegram message from a chat that is not the owner's")
            return
        if button:
            await self._on_button(button)
        elif text := (message.get("text") or "").strip():
            await self._on_text(text)

    # --- messages -------------------------------------------------------------------------------------

    async def _on_text(self, text: str) -> None:
        if text.split()[0] in {"/start", "/help"}:
            await self._telegram.send(_GREETING)
            return
        await self._typing()
        user = UIMessage(role="user", parts=[{"type": "text", "text": text}])
        self._thread = thread_id()
        await self._deliver(await self._run(self._thread, message=user))

    async def _deliver(self, outcome: Outcome) -> None:
        if outcome.text:
            await self._telegram.send(plain(outcome.text))
        for error in outcome.errors:
            await self._telegram.send(f"⚠️ {error}")
        for question in outcome.questions:
            data = question["data"]
            await self._telegram.send(
                _question(data), [("✅ Approve", f"a:{data['interruptId']}:y"), ("❌ Reject", f"a:{data['interruptId']}:n")]
            )
        if not (outcome.text or outcome.errors or outcome.questions):
            await self._telegram.send("Done.")

    async def _typing(self) -> None:
        try:
            await self._telegram.typing()
        except Exception:
            pass  # only a courtesy

    async def _tell(self, text: str) -> None:
        try:
            await self._telegram.send(text)
        except Exception:
            logger.warning("Could not tell the user in Telegram: %s", text)

    # --- buttons --------------------------------------------------------------------------------------

    async def _on_button(self, button: dict[str, Any]) -> None:
        prefix, _, rest = (button.get("data") or "").partition(":")
        question_id, _, choice = rest.rpartition(":")
        message = button["message"]
        if prefix != "a" or choice not in {"y", "n"}:
            await self._telegram.answer_button(button["id"])
            return
        thread = self._thread or thread_id()
        waiting = {interrupt.id for interrupt in await pending(get_agent(), run_config(thread))}
        if question_id not in waiting:
            await self._telegram.answer_button(button["id"], "That is no longer waiting.")
            await self._telegram.edit(message["message_id"], f"{message.get('text', '')}\n\n(no longer waiting)")
            return
        approved = choice == "y"
        self._answers[question_id] = Answer(type="approve" if approved else "reject")
        await self._telegram.answer_button(button["id"], "Approved" if approved else "Rejected")
        await self._telegram.edit(message["message_id"], f"{message.get('text', '')}\n\n{'✅ Approved' if approved else '❌ Rejected'}")
        if waiting <= set(self._answers):
            await self._typing()
            answers = {question: self._answers.pop(question) for question in waiting}
            await self._deliver(await self._run(thread, resume=answers))
