"""Chatting with June in Telegram: only the owner is heard, replies and buttons work, and polling is safe."""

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

    async def send(self, text, buttons=None):
        self.sent.append((text, buttons))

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
    monkeypatch.setattr(telegram_chat, "get_agent", lambda: None)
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
