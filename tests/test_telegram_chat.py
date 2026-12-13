"""Chatting with June in Telegram: only the owner is heard, replies and buttons work, and polling is safe."""

from unittest.mock import AsyncMock
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from june_backend.controllers import telegram_chat
from june_backend.controllers.telegram_chat import TelegramChat, plain
from june_backend.controllers.ui_stream import Outcome
from june_backend.models.chat import Answer
from june_backend.services.telegram import TelegramService, pieces

OWNER = 777


class FakeTelegram:
    chat_id = OWNER

    def __init__(self, batches=()):
        self.batches = list(batches)
        self.sent, self.edited, self.answered, self.offsets = [], [], [], []
        self.entities, self.deleted = [], []

    async def send(self, text, buttons=None, entities=None):
        self.sent.append((text, buttons))
        self.entities.append(entities)
        return [100 + len(self.sent)]

    async def delete(self, message_id):
        self.deleted.append(message_id)

    async def edit(self, message_id, text):
        self.edited.append((message_id, text))

    async def answer_button(self, callback_id, text=""):
        self.answered.append((callback_id, text))

    async def typing(self):
        pass

    async def updates(self, offset, wait=30):
        self.offsets.append(offset)
        if not self.batches:
            raise asyncio.CancelledError
        batch = self.batches.pop(0)
        if isinstance(batch, Exception):
            raise batch
        return batch


class FakeRun:
    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []

    async def __call__(self, thread_id, message=None, resume=None):
        self.calls.append((thread_id, message.text if message else None, resume))
        return self.outcomes.pop(0) if self.outcomes else Outcome("ok", [], [])


def text_from(chat_id, text, sender=None):
    return {"update_id": 1, "message": {"chat": {"id": chat_id, "type": "private"}, "from": {"id": sender or chat_id}, "text": text}}


def press(data, chat_id=OWNER, text="Update transaction:\n- Amount: 5\n\nGo ahead?"):
    return {
        "update_id": 2,
        "callback_query": {
            "id": "cb1",
            "data": data,
            "from": {"id": chat_id},
            "message": {"message_id": 42, "text": text, "chat": {"id": chat_id, "type": "private"}},
        },
    }


def question(question_id, kind="action"):
    data = {"interruptId": question_id, "kind": kind, "tool": "update_transaction", "args": {"amount": "5"}, "decisions": []}
    if kind == "confirm":
        data["message"] = "Delete Lunch?"
    return {"type": "data-approval", "id": question_id, "data": data}


@pytest.fixture
def waiting(monkeypatch):
    """The questions the thread is waiting on (the real lookup needs the agent)."""
    state = {"ids": []}

    async def fake_pending(agent, config):
        return [SimpleNamespace(id=i) for i in state["ids"]]

    monkeypatch.setattr(telegram_chat, "pending", fake_pending)
    monkeypatch.setattr(telegram_chat, "ready_agent", AsyncMock(return_value=None))
    return state


# --- who is heard ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "update",
    [
        text_from(999, "hello"),  # another person
        text_from(OWNER, "hello", sender=999),  # the right chat, a different sender
        {"update_id": 1, "message": {"chat": {"id": OWNER, "type": "group"}, "from": {"id": OWNER}, "text": "hi"}},
        press("a:q1:y", chat_id=999),
    ],
)
async def test_anyone_but_the_owner_is_ignored(update, waiting):
    telegram, run = FakeTelegram(), FakeRun()
    waiting["ids"] = ["q1"]
    await TelegramChat(telegram, run).handle(update)
    assert (run.calls, telegram.sent, telegram.edited, telegram.answered) == ([], [], [], [])


# --- messages -------------------------------------------------------------------------------------------


async def test_a_message_gets_the_agents_reply_on_the_days_thread():
    telegram, run = FakeTelegram(), FakeRun(Outcome("**Hello** Sir", [], []))
    await TelegramChat(telegram, run).handle(text_from(OWNER, "hi June"))
    (thread, text, resume), = run.calls
    assert thread.startswith("telegram-2") and text == "hi June" and resume is None
    assert telegram.sent == [("Hello Sir", None)]  # no stray asterisks


async def test_start_greets_without_running_the_agent():
    telegram, run = FakeTelegram(), FakeRun()
    await TelegramChat(telegram, run).handle(text_from(OWNER, "/start"))
    assert run.calls == [] and "I'm June" in telegram.sent[0][0]


async def test_errors_are_shown_and_an_empty_reply_is_acknowledged():
    telegram = FakeTelegram()
    await TelegramChat(telegram, FakeRun(Outcome("", ["I can't reach the AI model."], []))).handle(text_from(OWNER, "hi"))
    assert telegram.sent == [("⚠️ I can't reach the AI model.", None)]
    telegram = FakeTelegram()
    await TelegramChat(telegram, FakeRun(Outcome("", [], []))).handle(text_from(OWNER, "hi"))
    assert telegram.sent == [("Done.", None)]


async def test_a_question_comes_with_approve_and_reject_buttons():
    telegram = FakeTelegram()
    await TelegramChat(telegram, FakeRun(Outcome("", [], [question("q1"), question("q2", "confirm")]))).handle(text_from(OWNER, "change it"))
    (first, first_buttons), (second, second_buttons) = telegram.sent
    assert "Update transaction" in first and "Amount: 5" in first and "Go ahead?" in first
    assert first_buttons == [("✅ Approve", "a:q1:y"), ("❌ Reject", "a:q1:n")]
    assert second == "Delete Lunch?" and second_buttons[0][1] == "a:q2:y"


# --- buttons --------------------------------------------------------------------------------------------


async def test_pressing_approve_answers_the_question_and_continues_the_run(waiting):
    waiting["ids"] = ["q1"]
    telegram, run = FakeTelegram(), FakeRun(Outcome("Updated.", [], []))
    await TelegramChat(telegram, run).handle(press("a:q1:y"))
    assert run.calls[0][2] == {"q1": Answer(type="approve")}
    assert telegram.answered == [("cb1", "Approved")]
    assert telegram.edited[0][0] == 42 and telegram.edited[0][1].endswith("✅ Approved")
    assert telegram.sent == [("Updated.", None)]


async def test_pressing_reject_rejects(waiting):
    waiting["ids"] = ["q1"]
    telegram, run = FakeTelegram(), FakeRun()
    await TelegramChat(telegram, run).handle(press("a:q1:n"))
    assert run.calls[0][2] == {"q1": Answer(type="reject")} and telegram.edited[0][1].endswith("❌ Rejected")


async def test_with_two_questions_the_run_continues_only_after_both_are_answered(waiting):
    waiting["ids"] = ["q1", "q2"]
    telegram, run = FakeTelegram(), FakeRun()
    chat = TelegramChat(telegram, run)
    await chat.handle(press("a:q1:y"))
    assert run.calls == []
    await chat.handle(press("a:q2:n"))
    assert run.calls[0][2] == {"q1": Answer(type="approve"), "q2": Answer(type="reject")}


async def test_a_button_for_something_no_longer_waiting_does_nothing(waiting):
    waiting["ids"] = []
    telegram, run = FakeTelegram(), FakeRun()
    await TelegramChat(telegram, run).handle(press("a:q1:y"))
    assert run.calls == [] and "no longer waiting" in telegram.edited[0][1]
    assert telegram.answered == [("cb1", "That is no longer waiting.")]


@pytest.mark.parametrize("data", ["", "x:q1:y", "a:q1:maybe", "garbage"])
async def test_a_button_that_is_not_ours_is_ignored(data, waiting):
    waiting["ids"] = ["q1"]
    telegram, run = FakeTelegram(), FakeRun()
    await TelegramChat(telegram, run).handle(press(data))
    assert run.calls == [] and telegram.edited == []


# --- polling --------------------------------------------------------------------------------------------


async def test_messages_are_confirmed_before_they_are_handled_so_a_crash_cannot_repeat_them():
    class Crashing(FakeRun):
        async def __call__(self, *args, **kwargs):
            raise RuntimeError("boom")

    telegram = FakeTelegram(batches=[[{**text_from(OWNER, "do it"), "update_id": 10}]])
    with pytest.raises(asyncio.CancelledError):
        await TelegramChat(telegram, Crashing()).poll_forever()
    assert telegram.offsets == [None, 11]  # asked again from after the message that crashed
    assert any("went wrong" in text for text, _ in telegram.sent)  # and the user was told


async def test_a_telegram_outage_is_waited_out_not_fatal(monkeypatch):
    pauses = []

    async def no_sleep(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(telegram_chat.asyncio, "sleep", no_sleep)
    telegram = FakeTelegram(batches=[RuntimeError("down"), RuntimeError("down"), RuntimeError("down"), []])
    with pytest.raises(asyncio.CancelledError):
        await TelegramChat(telegram, FakeRun()).poll_forever()
    assert pauses == [1, 2, 4]  # backs off, then carries on


# --- the Telegram client --------------------------------------------------------------------------------


def test_long_replies_are_split_into_messages_telegram_accepts():
    long = ("line " * 30 + "\n") * 40
    parts = pieces(long)
    assert len(parts) > 1 and all(len(part) <= 4000 for part in parts)
    assert pieces("short") == ["short"] and pieces("   ") == []


def test_plain_text_drops_markdown_asterisks():
    assert plain("**Total:** 500 __now__") == "Total: 500 now"


async def test_the_bot_token_never_appears_in_any_error(monkeypatch, caplog):
    async def refuse(self, url, **kwargs):
        raise httpx.ConnectError(f"cannot connect to {url}")

    monkeypatch.setattr(httpx.AsyncClient, "post", refuse)
    client = TelegramService(token="SECRET-TOKEN", chat_id="1")
    for call in (client.send("hi"), client.typing(), client.updates(None, 1), client.edit(1, "x"), client.answer_button("c")):
        with pytest.raises(RuntimeError) as raised:
            await call
        assert "SECRET-TOKEN" not in str(raised.value)
    assert "SECRET-TOKEN" not in caplog.text


async def test_buttons_go_under_the_last_message_only(monkeypatch):
    sent = []

    async def capture(self, url, json=None, **kwargs):
        sent.append(json)
        return httpx.Response(200, json={"ok": True, "result": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", capture)
    await TelegramService(token="t", chat_id="1").send("x" * 5000, [("Yes", "y")])
    assert len(sent) == 2 and "reply_markup" not in sent[0]
    assert sent[1]["reply_markup"] == {"inline_keyboard": [[{"text": "Yes", "callback_data": "y"}]]}


# --- commands that never reach the AI ---------------------------------------------------------------------

from datetime import UTC, datetime, timedelta  # noqa: E402
from uuid import uuid4  # noqa: E402

from june_backend.models.reminder import Repeat  # noqa: E402
from june_backend.models.telegram_state import TelegramState  # noqa: E402
from june_backend.schemas.finance import AccountNumberResponse  # noqa: E402

SOURCE_ID = uuid4()


class MemoryStore:
    def __init__(self):
        self.state = TelegramState()

    async def load(self):
        return self.state.model_copy(deep=True)

    async def set(self, **fields):
        for name, value in fields.items():
            setattr(self.state, name, value)

    async def add_deletion(self, deletion):
        self.state.pending_deletions.append(deletion)

    async def remove_deletion(self, message_id):
        self.state.pending_deletions = [item for item in self.state.pending_deletions if item.message_id != message_id]

    async def claim_update(self, update_id):
        seen = self.state.last_update_id
        self.state.last_update_id = update_id if seen is None else max(seen, update_id)
        return seen is None or update_id > seen


def a_source(**fields):
    base = dict(
        id=SOURCE_ID, name="Savings", source_type="bank", bank_name="Commercial Bank", has_account_number=True,
        account_number_masked="•••• 9012",
    )
    return SimpleNamespace(**{**base, **fields})


@pytest.fixture
def bank(monkeypatch):
    async def list_money_sources(is_active):
        return [a_source(), a_source(id=uuid4(), name="Cash", source_type="cash", has_account_number=False)]

    async def get_money_source(source_id):
        return a_source()

    async def reveal_account_number(source_id):
        return AccountNumberResponse(account_number="123456789012")

    for name, fake in [("list_money_sources", list_money_sources), ("get_money_source", get_money_source),
                       ("reveal_account_number", reveal_account_number)]:
        monkeypatch.setattr(telegram_chat.accounts, name, fake)


@pytest.fixture
def no_waiting(monkeypatch):
    async def instant(seconds):  # deletions happen at once in tests
        return None

    monkeypatch.setattr(telegram_chat.asyncio, "sleep", instant)


async def test_new_starts_another_conversation_and_remembers_it():
    telegram, run, store = FakeTelegram(), FakeRun(), MemoryStore()
    chat = TelegramChat(telegram, run, store)
    await chat.handle(text_from(OWNER, "hello"))
    await chat.handle(text_from(OWNER, "/new"))
    await chat.handle(text_from(OWNER, "hello again"))
    first, second = run.calls[0][0], run.calls[1][0]
    assert first != second and second.startswith(first) and store.state.thread_id == second


async def test_a_conversation_from_an_earlier_day_is_not_continued():
    telegram, run = FakeTelegram(), FakeRun()
    chat = TelegramChat(telegram, run, MemoryStore())
    chat._thread = "telegram-20200101-101010"
    await chat.handle(text_from(OWNER, "hi"))
    assert run.calls[0][0] == telegram_chat.thread_id()


async def test_note_saves_word_for_word_without_the_ai(monkeypatch):
    saved = []

    async def create_note(data):
        saved.append(data)

    monkeypatch.setattr(telegram_chat.notes, "create_note", create_note)
    telegram, run = FakeTelegram(), FakeRun()
    chat = TelegramChat(telegram, run, MemoryStore())
    await chat.handle(text_from(OWNER, "/note wifi password: hunter2"))
    await chat.handle(text_from(OWNER, "/pin locker 4821"))
    assert run.calls == []
    assert [(note.content, note.pinned) for note in saved] == [("wifi password: hunter2", False), ("locker 4821", True)]


async def test_account_lists_masked_and_sends_the_number_as_a_spoiler_that_is_deleted(bank, no_waiting):
    telegram, store = FakeTelegram(), MemoryStore()
    chat = TelegramChat(telegram, FakeRun(), store)
    await chat.handle(text_from(OWNER, "/account"))
    listing = telegram.sent[0][0]
    assert "Savings" in listing and "•••• 9012" in listing and "123456789012" not in listing and "Cash" not in listing

    await chat.handle(text_from(OWNER, "/account savings"))
    text, entities = telegram.sent[1][0], telegram.entities[1]
    assert "1234 5678 9012" in text
    (spoiler,) = entities
    assert spoiler["type"] == "spoiler" and text[spoiler["offset"] : spoiler["offset"] + spoiler["length"]] == "1234 5678 9012"
    await asyncio.gather(*chat._deletions)
    assert telegram.deleted == [102] and store.state.pending_deletions == []


async def test_an_account_placeholder_in_a_reply_is_masked_and_the_number_sent_apart(bank, no_waiting):
    reply = f"Your Savings account number is {{{{account_number:{SOURCE_ID}}}}}."
    telegram = FakeTelegram()
    chat = TelegramChat(telegram, FakeRun(Outcome(reply, [], [])), MemoryStore())
    await chat.handle(text_from(OWNER, "what's my account number?"))
    assert telegram.sent[0][0] == "Your Savings account number is •••• 9012."
    assert "1234 5678 9012" in telegram.sent[1][0] and telegram.entities[1][0]["type"] == "spoiler"


async def test_restarting_finishes_deletions_that_were_due(no_waiting):
    telegram, store = FakeTelegram(), MemoryStore()
    store.state.pending_deletions = [
        telegram_chat.PendingDeletion(message_id=55, delete_at=datetime.now(UTC) - timedelta(seconds=1))
    ]
    chat = TelegramChat(telegram, FakeRun(), store)
    await chat._restore()
    await asyncio.gather(*chat._deletions)
    assert telegram.deleted == [55] and store.state.pending_deletions == []


# --- webhook (each call may run in a fresh process) -------------------------------------------------------


async def test_an_update_telegram_sends_again_is_handled_once():
    telegram, run, store = FakeTelegram(), FakeRun(), MemoryStore()
    for _ in range(2):
        await TelegramChat(telegram, run, store, deletes_later=False).receive({**text_from(OWNER, "hi"), "update_id": 5})
    assert len(run.calls) == 1 and store.state.last_update_id == 5


async def test_a_stranger_cannot_make_the_owners_next_updates_be_skipped():
    telegram, run, store = FakeTelegram(), FakeRun(), MemoryStore()
    chat = TelegramChat(telegram, run, store, deletes_later=False)
    await chat.receive({**text_from(12345, "hi"), "update_id": 10**9})
    assert store.state.last_update_id is None
    await chat.receive({**text_from(OWNER, "hi"), "update_id": 6})
    assert len(run.calls) == 1 and store.state.last_update_id == 6


async def test_answers_to_two_questions_are_kept_between_webhook_calls(waiting):
    waiting["ids"] = ["q1", "q2"]
    telegram, run, store = FakeTelegram(), FakeRun(), MemoryStore()
    await TelegramChat(telegram, run, store).receive({**press("a:q1:y"), "update_id": 1})
    assert run.calls == [] and set(store.state.answers) == {"q1"}
    await TelegramChat(telegram, run, store).receive({**press("a:q2:n"), "update_id": 2})
    assert run.calls[0][2] == {"q1": Answer(type="approve"), "q2": Answer(type="reject")}
    assert store.state.answers == {}


async def test_without_background_deletion_the_schedule_deletes_only_what_is_due(bank):
    telegram, store = FakeTelegram(), MemoryStore()
    chat = TelegramChat(telegram, FakeRun(), store, deletes_later=False)
    await chat.receive({**text_from(OWNER, "/account savings"), "update_id": 1})
    assert chat._deletions == set() and len(store.state.pending_deletions) == 1

    assert await chat.delete_due_messages() == 0 and telegram.deleted == []
    later = datetime.now(UTC) + telegram_chat.NUMBER_SHOWN_FOR + timedelta(seconds=1)
    assert await chat.delete_due_messages(later) == 1
    assert telegram.deleted == [101] and store.state.pending_deletions == []


def a_reminder(**fields):
    base = dict(id=uuid4(), text="Pay the bill", repeat=None, due_at=datetime.now(UTC), due_local="Friday 09:00")
    return SimpleNamespace(**{**base, **fields})


async def test_a_delivered_reminder_can_ring_again_later(monkeypatch):
    reminder, created = a_reminder(), []

    async def get_reminder(reminder_id):
        return reminder

    async def create_reminder(data):
        created.append(data)
        return SimpleNamespace(due_local="Friday 09:10")

    monkeypatch.setattr(telegram_chat.reminders, "get_reminder", get_reminder)
    monkeypatch.setattr(telegram_chat.reminders, "create_reminder", create_reminder)
    telegram, run = FakeTelegram(), FakeRun()
    await TelegramChat(telegram, run, MemoryStore()).handle(press(f"r:{reminder.id}:a10", text="Reminder: Pay the bill"))
    assert run.calls == [] and created[0].text == "Pay the bill"
    assert "again Friday 09:10" in telegram.edited[0][1]


async def test_done_on_a_repeating_reminder_keeps_the_next_one(monkeypatch):
    reminder = a_reminder(repeat=Repeat.WEEKLY)

    async def get_reminder(reminder_id):
        return reminder

    monkeypatch.setattr(telegram_chat.reminders, "get_reminder", get_reminder)
    telegram = FakeTelegram()
    await TelegramChat(telegram, FakeRun(), MemoryStore()).handle(press(f"r:{reminder.id}:d"))
    assert telegram.edited[0][1].endswith("✅ Done. The next one still comes.")


async def test_reminders_lists_upcoming_with_snooze_and_cancel(monkeypatch):
    upcoming = [a_reminder(text="Later", due_at=datetime.now(UTC) + timedelta(days=2)), a_reminder(text="Soon", repeat=Repeat.DAILY)]

    async def list_reminders(status, limit):
        return upcoming

    monkeypatch.setattr(telegram_chat.reminders, "list_reminders", list_reminders)
    telegram = FakeTelegram()
    await TelegramChat(telegram, FakeRun(), MemoryStore()).handle(text_from(OWNER, "/reminders"))
    (first, buttons), (second, _) = telegram.sent
    assert first.startswith("⏰ Soon") and "every day" in first and second.startswith("⏰ Later")
    assert [data.rsplit(":", 1)[1] for _, data in buttons] == ["s60", "x"]


async def test_approval_arguments_are_masked_in_telegram():
    data = {"interruptId": "q9", "kind": "action", "tool": "save_note", "args": {"content": "card 4111 1111 1111 1111"}, "decisions": []}
    telegram = FakeTelegram()
    chat = TelegramChat(telegram, FakeRun(Outcome("", [], [{"type": "data-approval", "id": "q9", "data": data}])), MemoryStore())
    await chat.handle(text_from(OWNER, "keep it"))
    assert "4111" not in telegram.sent[0][0] and "[card number removed]" in telegram.sent[0][0]
