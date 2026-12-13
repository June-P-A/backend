"""Talking to June in Telegram: the same agents and threads as the web chat, answered in the user's own chat.

Only messages from the one configured private chat are heard; anything else is ignored. Approvals are asked with
buttons. Run as a normal server it polls Telegram for new messages, so it needs no public address; on Vercel,
where nothing runs between requests, Telegram calls a webhook instead (`receive`, see `routes/hooks.py`).

A few commands never go to the AI (see `_COMMANDS`): starting a new conversation, saving a note word for word
(so a password never reaches the hosted model), showing an account number, and listing reminders. Reminders
arrive with buttons to be reminded again or mark them done.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ValidationError
from pymongo import ReturnDocument

from june_backend import config
from june_backend.agent import ready_agent, run_config
from june_backend.agent.approvals import pending
from june_backend.controllers import note as notes
from june_backend.controllers import reminder as reminders
from june_backend.controllers.finance import money_source as accounts
from june_backend.controllers.ui_stream import Outcome, run_chat
from june_backend.exceptions import DomainError
from june_backend.models.chat import Answer, UIMessage
from june_backend.models.reminder import ReminderStatus
from june_backend.models.telegram_state import PendingDeletion, TelegramState
from june_backend.redaction import redact
from june_backend.schemas.note import NoteCreate
from june_backend.schemas.reminder import ReminderCreate
from june_backend.services.telegram import Button, TelegramService

logger = logging.getLogger(__name__)

_GREETING = (
    "Hello, I'm June. Message me here as you would in the app: ask about your money, tell me things to remember, "
    "ask for a reminder or about your calendar. I'll ask you here before I change anything, and reminders arrive in "
    "this chat. Send /help to see the shortcuts."
)
_HELP = """Just write to me as you would in the app. Shortcuts that don't go to the AI:

/new – start a fresh conversation
/note <text> – keep a note exactly as written (safe for passwords and codes: the AI never sees it)
/pin <text> – the same, pinned
/account – your accounts; /account <name> – that account's full number
/reminders – what's coming up, with Snooze and Cancel

Each day starts a new conversation by itself."""
_FAILED = "Something went wrong handling that. Please try again."
_BACKOFF_START, _BACKOFF_MAX = 1, 60
# Account numbers sent here are deleted after this long, so they don't stay in Telegram's cloud history.
NUMBER_SHOWN_FOR = timedelta(minutes=2)
_ACCOUNT_TOKEN = re.compile(r"\{\{account_number:([0-9a-f-]{36})\}\}")
_DAY = slice(len("telegram-"), len("telegram-YYYYMMDD"))
_EVERY = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}

Run = Callable[..., Awaitable[Outcome]]


def _now() -> datetime:
    return datetime.now(config.local_timezone())


def thread_id() -> str:
    """Telegram conversations are kept per day, so a thread stays a size a model can read."""
    return f"telegram-{_now():%Y%m%d}"


def new_thread_id() -> str:
    """A fresh conversation started with /new, still on today's date."""
    return f"telegram-{_now():%Y%m%d-%H%M%S}"


def plain(text: str) -> str:
    """Telegram shows the model's Markdown asterisks as they are, so leave them out."""
    return text.replace("**", "").replace("__", "")


def _name(tool: str) -> str:
    text = tool.replace("_", " ")
    return text[:1].upper() + text[1:]


def _question(data: dict[str, Any]) -> str:
    if data["kind"] == "confirm":
        return redact(data["message"])
    lines = [f"{_name(data['tool'])}:"]
    lines += [f"- {_name(key)}: {redact(str(value))}" for key, value in data["args"].items()]
    return "\n".join(lines) + "\n\nGo ahead?"


def _utf16(text: str) -> int:
    """Telegram counts entity offsets in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def _grouped(digits: str) -> str:
    return " ".join(digits[index : index + 4] for index in range(0, len(digits), 4))


class TelegramStateStore:
    """Where the chat's state is kept between restarts (MongoDB).

    Every change touches only its own field, atomically, so webhook calls handled at the same time can't undo each
    other's changes (a whole-document save would put back whatever the other call had just changed).
    """

    _ID = "telegram"

    def _collection(self) -> Any:
        return TelegramState.get_pymongo_collection()

    async def load(self) -> TelegramState:
        return await TelegramState.get(self._ID) or TelegramState()

    async def set(self, **fields: Any) -> None:
        values = {name: _stored(value) for name, value in fields.items()}
        await self._collection().update_one({"_id": self._ID}, {"$set": values}, upsert=True)

    async def add_deletion(self, deletion: PendingDeletion) -> None:
        await self._collection().update_one(
            {"_id": self._ID}, {"$push": {"pending_deletions": deletion.model_dump()}}, upsert=True
        )

    async def remove_deletion(self, message_id: int) -> None:
        await self._collection().update_one(
            {"_id": self._ID}, {"$pull": {"pending_deletions": {"message_id": message_id}}}
        )

    async def claim_update(self, update_id: int) -> bool:
        """Mark `update_id` as handled; False if it (or a later one) already was."""
        before = await self._collection().find_one_and_update(
            {"_id": self._ID}, {"$max": {"last_update_id": update_id}}, upsert=True, return_document=ReturnDocument.BEFORE
        )
        seen = (before or {}).get("last_update_id")
        return seen is None or update_id > seen


def _stored(value: Any) -> Any:
    """A value as MongoDB keeps it (models as plain dicts, datetimes left as they are)."""
    if isinstance(value, BaseModel):
        return value.model_dump()
    if isinstance(value, dict):
        return {key: _stored(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_stored(item) for item in value]
    return value


class TelegramChat:
    def __init__(
        self,
        telegram: TelegramService,
        run: Run = run_chat,
        store: TelegramStateStore | None = None,
        *,
        deletes_later: bool = True,
    ) -> None:
        self._telegram = telegram
        self._run = run
        self._store = store or TelegramStateStore()
        # Off where nothing runs between requests: there `delete_due_messages` (called on a schedule) does it.
        self._deletes_later = deletes_later
        self._answers: dict[str, Answer] = {}  # answered questions, until all that are open have been answered
        self._thread: str | None = None  # the current conversation
        self._last: str | None = None  # where the last message went, so a button pressed after midnight still works
        self._deletions: set[asyncio.Task] = set()

    # --- receiving ------------------------------------------------------------------------------------

    async def poll_forever(self) -> None:
        """Handle messages as they arrive, until cancelled. A failure to reach Telegram is waited out, not fatal."""
        await self._restore()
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

    async def receive(self, update: dict[str, Any]) -> None:
        """One update from the webhook. Each call may run in a fresh process, so the saved state is read first.

        Telegram sends an update again if it gets no answer in time, so one already seen is skipped. Like polling,
        it is marked as seen before it is handled: a message is handled at most once, even if handling it crashes.
        Only the owner's updates are marked, so a stranger can't make June skip the owner's next messages.
        """
        if not self._from_owner(update):
            logger.warning("Ignored a Telegram message from a chat that is not the owner's")
            return
        update_id = update.get("update_id")
        if isinstance(update_id, int):
            try:
                if not await self._store.claim_update(update_id):
                    return
            except Exception:
                logger.warning("Could not check the Telegram update against the saved state", exc_info=True)
        await self._load()
        await self._handle_safely(update)

    async def _handle_safely(self, update: dict[str, Any]) -> None:
        try:
            await self.handle(update)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Handling a Telegram message failed")
            await self._tell(_FAILED)

    def _from_owner(self, update: dict[str, Any]) -> bool:
        """True only for the owner's private chat, sent by the owner."""
        button = update.get("callback_query")
        message = (button or update).get("message") or {}
        sender = (button or message).get("from") or {}
        chat = message.get("chat") or {}
        return chat.get("id") == self._telegram.chat_id and chat.get("type") == "private" and sender.get("id") == chat.get("id")

    async def handle(self, update: dict[str, Any]) -> None:
        if not self._from_owner(update):
            logger.warning("Ignored a Telegram message from a chat that is not the owner's")
            return
        button = update.get("callback_query")
        message = (button or update).get("message") or {}
        if button:
            await self._on_button(button)
        elif text := (message.get("text") or "").strip():
            await self._on_text(text)

    # --- state ----------------------------------------------------------------------------------------

    async def _load(self) -> TelegramState | None:
        """Pick up the conversation and the approval answers saved earlier."""
        try:
            state = await self._store.load()
        except Exception:
            logger.warning("Could not read the saved Telegram state", exc_info=True)
            return None
        self._thread = state.thread_id
        self._last = state.last_thread_id
        self._answers = dict(state.answers)
        return state

    async def _restore(self) -> None:
        """At startup: the saved state, and the account-number messages still to be deleted."""
        state = await self._load()
        for deletion in state.pending_deletions if state else []:
            self._schedule_deletion(deletion)

    async def _save_answers(self) -> None:
        await self._remember(self._store.set(answers=dict(self._answers)))

    async def _remember(self, change: Awaitable[None]) -> None:
        try:
            await change
        except Exception:
            logger.warning("Could not save the Telegram state", exc_info=True)

    def _conversation(self) -> str:
        """The current conversation: the one /new started, unless that was on an earlier day."""
        today = thread_id()
        if not self._thread or self._thread[_DAY] != today[_DAY]:
            self._thread = today
        return self._thread

    # --- messages -------------------------------------------------------------------------------------

    async def _on_text(self, text: str) -> None:
        command, _, rest = text.partition(" ")
        handler = self._COMMANDS.get(command.split("@")[0].lower()) if command.startswith("/") else None
        if handler is not None:
            await handler(self, rest.strip())
            return
        await self._typing()
        user = UIMessage(role="user", parts=[{"type": "text", "text": text}])
        self._last = self._conversation()
        await self._remember(self._store.set(last_thread_id=self._last))
        await self._deliver(await self._run(self._last, message=user))

    async def _deliver(self, outcome: Outcome) -> None:
        if outcome.text:
            text, numbers = await self._account_numbers(outcome.text)
            await self._telegram.send(plain(text))
            for label, number in numbers:
                await self._send_number(label, number)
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

    # --- account numbers ------------------------------------------------------------------------------

    async def _account_numbers(self, text: str) -> tuple[str, list[tuple[str, str]]]:
        """The reply with each account placeholder shown masked, and the full numbers to send on their own."""
        numbers: list[tuple[str, str]] = []
        shown: dict[str, str] = {}
        for match in _ACCOUNT_TOKEN.finditer(text):
            token, source_id = match.group(), match.group(1)
            if token in shown:
                continue
            try:
                source = await accounts.get_money_source(UUID(source_id))
                number = (await accounts.reveal_account_number(source.id)).account_number
            except (DomainError, ValueError):
                shown[token] = "(no account number saved)"
                continue
            shown[token] = source.account_number_masked or "(account number)"
            numbers.append((source.name, number))
        for token, replacement in shown.items():
            text = text.replace(token, replacement)
        return text, numbers

    async def _send_number(self, label: str, number: str) -> None:
        """The full number as a spoiler (tap to show), deleted again after a couple of minutes."""
        prefix = f"{label} account number: "
        body = _grouped(number)
        suffix = f"\n(This message deletes itself in {int(NUMBER_SHOWN_FOR.total_seconds() // 60)} minutes.)"
        entities = [{"type": "spoiler", "offset": _utf16(prefix), "length": _utf16(body)}]
        for message_id in await self._telegram.send(prefix + body + suffix, entities=entities):
            deletion = PendingDeletion(message_id=message_id, delete_at=datetime.now(UTC) + NUMBER_SHOWN_FOR)
            await self._remember(self._store.add_deletion(deletion))
            if self._deletes_later:
                self._schedule_deletion(deletion)

    def _schedule_deletion(self, deletion: PendingDeletion) -> None:
        task = asyncio.create_task(self._delete_later(deletion))
        self._deletions.add(task)
        task.add_done_callback(self._deletions.discard)

    async def _delete_later(self, deletion: PendingDeletion) -> None:
        await asyncio.sleep(max(0.0, (deletion.delete_at - datetime.now(UTC)).total_seconds()))
        await self._delete(deletion)

    async def delete_due_messages(self, now: datetime | None = None) -> int:
        """Delete the account-number messages whose time is up. For running on a schedule; returns how many."""
        now = now or datetime.now(UTC)
        state = await self._load()
        due = [deletion for deletion in state.pending_deletions if deletion.delete_at <= now] if state else []
        for deletion in due:
            await self._delete(deletion)
        return len(due)

    async def _delete(self, deletion: PendingDeletion) -> None:
        try:
            await self._telegram.delete(deletion.message_id)
        except Exception:
            logger.warning("Could not delete an account-number message from Telegram", exc_info=True)
        await self._remember(self._store.remove_deletion(deletion.message_id))

    # --- commands (never sent to the AI) --------------------------------------------------------------

    async def _start(self, _: str) -> None:
        await self._telegram.send(_GREETING)

    async def _help(self, _: str) -> None:
        await self._telegram.send(_HELP)

    async def _new(self, _: str) -> None:
        self._thread = new_thread_id()
        await self._remember(self._store.set(thread_id=self._thread))
        await self._telegram.send("Started a new conversation. I won't bring up what we talked about before.")

    async def _save_note(self, text: str, pinned: bool) -> None:
        if not text:
            await self._telegram.send(f"Write the note after the command, e.g. /{'pin' if pinned else 'note'} gym locker 4821")
            return
        try:
            await notes.create_note(NoteCreate(content=text, pinned=pinned))
        except ValidationError:
            await self._telegram.send("That's too long for a note (2000 characters at most).")
            return
        await self._telegram.send("📌 Pinned note saved." if pinned else "📝 Note saved. The AI never saw it.")

    async def _note(self, text: str) -> None:
        await self._save_note(text, pinned=False)

    async def _pin(self, text: str) -> None:
        await self._save_note(text, pinned=True)

    async def _account(self, query: str) -> None:
        sources = [source for source in await accounts.list_money_sources(True) if source.source_type != "cash"]
        if not query:
            if not sources:
                await self._telegram.send("You have no bank accounts or e-wallets yet. Add them in the June app.")
                return
            lines = [
                f"• {source.name}"
                + (f" – {source.bank_name}" if source.bank_name else "")
                + (f" ({source.account_number_masked})" if source.account_number_masked else " (no number saved)")
                for source in sources
            ]
            await self._telegram.send("Your accounts:\n" + "\n".join(lines) + "\n\nSend /account <name> for the full number.")
            return
        words = query.lower()
        matches = [
            source
            for source in sources
            if words in source.name.lower() or (source.bank_name and words in source.bank_name.lower())
        ]
        with_number = [source for source in matches if source.has_account_number]
        if len(with_number) == 1:
            source = with_number[0]
            await self._send_number(source.name, (await accounts.reveal_account_number(source.id)).account_number)
        elif not with_number:
            await self._telegram.send(f"No account matching “{query}” has a number saved. Send /account to see them.")
        else:
            names = ", ".join(source.name for source in with_number)
            await self._telegram.send(f"More than one matches: {names}. Say which one.")

    async def _reminders(self, _: str) -> None:
        upcoming = sorted(await reminders.list_reminders(ReminderStatus.PENDING, 10), key=lambda item: item.due_at)
        if not upcoming:
            await self._telegram.send("Nothing coming up. Ask me to remind you of something.")
            return
        for reminder in upcoming:
            repeat = f" (every {_EVERY[reminder.repeat.value]})" if reminder.repeat else ""
            await self._telegram.send(
                f"⏰ {reminder.text}\n{reminder.due_local}{repeat}",
                [("Snooze 1 hour", f"r:{reminder.id}:s60"), ("Cancel", f"r:{reminder.id}:x")],
            )

    _COMMANDS: dict[str, Callable[["TelegramChat", str], Awaitable[None]]] = {
        "/start": _start,
        "/help": _help,
        "/new": _new,
        "/note": _note,
        "/pin": _pin,
        "/account": _account,
        "/reminders": _reminders,
    }

    # --- buttons --------------------------------------------------------------------------------------

    async def _on_button(self, button: dict[str, Any]) -> None:
        prefix, _, rest = (button.get("data") or "").partition(":")
        if prefix == "r":
            await self._on_reminder_button(button, rest)
            return
        question_id, _, choice = rest.rpartition(":")
        message = button["message"]
        if prefix != "a" or choice not in {"y", "n"}:
            await self._telegram.answer_button(button["id"])
            return
        thread = self._last or self._conversation()
        waiting = {interrupt.id for interrupt in await pending(await ready_agent(), run_config(thread))}
        if question_id not in waiting:
            await self._telegram.answer_button(button["id"], "That is no longer waiting.")
            await self._telegram.edit(message["message_id"], f"{message.get('text', '')}\n\n(no longer waiting)")
            return
        approved = choice == "y"
        self._answers[question_id] = Answer(type="approve" if approved else "reject")
        await self._save_answers()
        await self._telegram.answer_button(button["id"], "Approved" if approved else "Rejected")
        await self._telegram.edit(message["message_id"], f"{message.get('text', '')}\n\n{'✅ Approved' if approved else '❌ Rejected'}")
        if waiting <= set(self._answers):
            await self._typing()
            answers = {question: self._answers.pop(question) for question in waiting}
            await self._save_answers()
            await self._deliver(await self._run(thread, resume=answers))

    async def _on_reminder_button(self, button: dict[str, Any], rest: str) -> None:
        """Buttons under reminders: remind again (a10, a60, atm), done (d), snooze (s60) or cancel (x)."""
        reminder_id, _, choice = rest.rpartition(":")
        message = button["message"]
        try:
            reminder = await reminders.get_reminder(UUID(reminder_id))
            outcome = await self._reminder_choice(reminder, choice)
        except (DomainError, ValueError, ValidationError) as exc:
            outcome = getattr(exc, "message", None) or "That reminder can't be changed any more."
        await self._telegram.answer_button(button["id"], outcome[:190])
        await self._telegram.edit(message["message_id"], f"{message.get('text', '')}\n\n{outcome}")

    async def _reminder_choice(self, reminder: Any, choice: str) -> str:
        now = _now()
        again = {
            "a10": now + timedelta(minutes=10),
            "a60": now + timedelta(hours=1),
            "atm": datetime.combine(now.date() + timedelta(days=1), time(9), tzinfo=now.tzinfo),
        }
        if choice in again:
            # A delivered one-off reminder is finished, so "again" is a new one with the same text.
            created = await reminders.create_reminder(ReminderCreate(text=reminder.text, due_at=again[choice]))
            return f"⏰ I'll remind you again {created.due_local}."
        if choice == "d":
            return "✅ Done." + (" The next one still comes." if reminder.repeat else "")
        if choice == "s60":
            snoozed = await reminders.snooze_reminder(reminder.id, now + timedelta(hours=1))
            return f"⏰ Snoozed until {snoozed.due_local}."
        if choice == "x":
            await reminders.cancel_reminder(reminder.id)
            return "❌ Cancelled."
        return "That button isn't one of mine."
