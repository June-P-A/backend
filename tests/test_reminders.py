"""Reminders: when they next ring, what gets sent, and that nothing is sent twice or lost."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from june_backend import config
from june_backend.exceptions import BusinessRuleError
from june_backend.models.reminder import Reminder, ReminderStatus, Repeat
from june_backend.repositories import reminder as reminder_repository
from june_backend.schemas.reminder import ReminderCreate, ReminderResponse
from june_backend.services.reminder import ReminderService, next_due
from june_backend.services.telegram import TelegramService

NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def colombo(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", ZoneInfo("Asia/Colombo"))


class FakeReminders:
    """Stands in for the repository, with the same claim rules."""

    def __init__(self, *reminders):
        self.items = {r.id: r for r in reminders}

    async def add(self, reminder):
        self.items[reminder.id] = reminder
        return reminder

    async def get_or_raise(self, reminder_id):
        return self.items[reminder_id]

    async def same_pending(self, text, due_at):
        return next(
            (r for r in self.items.values() if (r.text, r.due_at, r.status) == (text, due_at, ReminderStatus.PENDING)),
            None,
        )

    async def update_pending(self, reminder_id, changes):
        reminder = self.items[reminder_id]
        if reminder.status != ReminderStatus.PENDING:
            return False
        self.items[reminder_id] = reminder.model_copy(update=changes)
        return True

    async def fail_exhausted(self, now):
        return 0

    async def claim_due(self, now):
        due = [
            r
            for r in self.items.values()
            if r.attempts < reminder_repository.MAX_ATTEMPTS
            and (
                (r.status == ReminderStatus.PENDING and r.due_at <= now)
                or (r.status == ReminderStatus.SENDING and r.claimed_at <= now - reminder_repository.STUCK_AFTER)
            )
        ]
        if not due:
            return None
        first = min(due, key=lambda r: r.due_at)
        claimed = first.model_copy(update={"status": ReminderStatus.SENDING, "claimed_at": now, "attempts": first.attempts + 1})
        self.items[first.id] = claimed
        return claimed

    async def finish(self, reminder_id, changes):
        reminder = self.items[reminder_id]
        if reminder.status != ReminderStatus.SENDING:
            return False
        self.items[reminder_id] = reminder.model_copy(update=changes)
        return True


def reminder(text="Call mum", due=NOW - timedelta(minutes=1), **fields):
    return Reminder(id=uuid4(), text=text, due_at=due, **fields)


class Outbox:
    def __init__(self, fail_times=0):
        self.sent = []
        self._fail = fail_times

    async def send(self, text, reminder=None):
        if self._fail:
            self._fail -= 1
            raise RuntimeError("Telegram could not be reached")
        self.sent.append(text)


# --- when it next rings ---------------------------------------------------------------------------------


def test_a_daily_reminder_rings_again_at_the_same_time_tomorrow():
    due = datetime(2026, 11, 3, 3, 30, tzinfo=UTC)  # 09:00 in Colombo
    assert next_due(due, Repeat.DAILY, NOW) == datetime(2026, 11, 4, 3, 30, tzinfo=UTC)


def test_missed_occurrences_are_skipped_not_replayed():
    due = datetime(2026, 10, 1, 3, 30, tzinfo=UTC)
    assert next_due(due, Repeat.WEEKLY, NOW) == datetime(2026, 11, 5, 3, 30, tzinfo=UTC)


def test_a_reminder_at_the_end_of_the_month_stays_there():
    jan31 = datetime(2026, 1, 31, 3, 30, tzinfo=UTC)
    feb = next_due(jan31, Repeat.MONTHLY, datetime(2026, 2, 1, tzinfo=UTC))
    mar = next_due(jan31, Repeat.MONTHLY, datetime(2026, 3, 1, tzinfo=UTC))
    assert (feb.day, mar.day) == (28, 31)  # counted from the original date, so it does not slide to the 28th


def test_a_morning_reminder_stays_in_the_morning_when_the_clocks_change(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", ZoneInfo("America/New_York"))
    before = datetime(2026, 3, 7, 14, 0, tzinfo=UTC)  # 09:00 EST, the day before the clocks change
    after = next_due(before, Repeat.DAILY, datetime(2026, 3, 8, 0, 0, tzinfo=UTC)).astimezone(ZoneInfo("America/New_York"))
    assert (after.day, after.hour) == (8, 9)
    assert after.utcoffset() != before.astimezone(ZoneInfo("America/New_York")).utcoffset()


# --- the time the user gives ----------------------------------------------------------------------------


def test_a_time_without_an_offset_means_the_users_own_clock():
    data = ReminderCreate(text="x", due_at="2026-11-03T15:00:00")
    assert data.due_at == datetime(2026, 11, 3, 9, 30, tzinfo=UTC)


def test_a_time_with_an_offset_is_kept_exactly():
    assert ReminderCreate(text="x", due_at="2026-11-03T15:00:00+01:00").due_at == datetime(2026, 11, 3, 14, 0, tzinfo=UTC)


def test_the_response_also_tells_the_time_on_the_users_clock():
    shown = ReminderResponse.model_validate(
        reminder(due=datetime(2026, 11, 3, 9, 30, tzinfo=UTC), created_at=NOW)
    )
    assert shown.due_local == "Tuesday 03 November 2026, 15:00 (+0530)"


async def test_a_time_that_has_passed_is_refused():
    service = ReminderService(FakeReminders())
    past = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(BusinessRuleError, match="already passed"):
        await service.create(ReminderCreate(text="x", due_at=past))


async def test_asking_twice_for_the_same_reminder_makes_one():
    repo = FakeReminders()
    service = ReminderService(repo)
    soon = datetime.now(UTC) + timedelta(hours=1)
    first = await service.create(ReminderCreate(text="x", due_at=soon))
    again = await service.create(ReminderCreate(text="x", due_at=soon))
    assert first.id == again.id and len(repo.items) == 1


async def test_only_a_waiting_reminder_can_be_cancelled_or_moved():
    sent = reminder(status=ReminderStatus.SENT)
    service = ReminderService(FakeReminders(sent))
    with pytest.raises(BusinessRuleError, match="already been sent"):
        await service.cancel(sent.id)
    with pytest.raises(BusinessRuleError, match="already been sent"):
        await service.snooze(sent.id, datetime.now(UTC) + timedelta(hours=1))


# --- sending --------------------------------------------------------------------------------------------


async def test_a_due_reminder_is_sent_once_and_marked_sent():
    due = reminder()
    repo, outbox = FakeReminders(due), Outbox()
    service = ReminderService(repo)
    assert await service.deliver_due(outbox.send, NOW) == 1
    assert outbox.sent == ["Reminder: Call mum"]
    assert repo.items[due.id].status == ReminderStatus.SENT
    assert await service.deliver_due(outbox.send, NOW) == 0  # a second pass finds nothing
    assert len(outbox.sent) == 1


async def test_a_reminder_that_is_not_due_yet_waits():
    repo, outbox = FakeReminders(reminder(due=NOW + timedelta(minutes=10))), Outbox()
    assert await ReminderService(repo).deliver_due(outbox.send, NOW) == 0
    assert outbox.sent == []


async def test_a_reminder_missed_while_the_app_was_off_is_sent_and_says_it_is_late():
    missed = reminder(due=NOW - timedelta(hours=3))
    repo, outbox = FakeReminders(missed), Outbox()
    await ReminderService(repo).deliver_due(outbox.send, NOW)
    assert outbox.sent == ["Reminder (late): Call mum"]
    assert repo.items[missed.id].late is True


async def test_a_repeating_reminder_is_scheduled_again_instead_of_finishing():
    daily = reminder(due=NOW - timedelta(minutes=1), repeat=Repeat.DAILY)
    repo, outbox = FakeReminders(daily), Outbox()
    await ReminderService(repo).deliver_due(outbox.send, NOW)
    again = repo.items[daily.id]
    assert (again.status, again.attempts) == (ReminderStatus.PENDING, 0)
    assert again.due_at == daily.due_at + timedelta(days=1)


async def test_a_failed_send_is_not_lost_and_is_tried_again_after_the_claim_expires():
    waiting = reminder()
    repo, outbox = FakeReminders(waiting), Outbox(fail_times=1)
    service = ReminderService(repo)
    assert await service.deliver_due(outbox.send, NOW) == 0
    assert repo.items[waiting.id].status == ReminderStatus.SENDING and outbox.sent == []
    assert await service.deliver_due(outbox.send, NOW + timedelta(minutes=1)) == 0  # not yet reclaimed
    assert await service.deliver_due(outbox.send, NOW + reminder_repository.STUCK_AFTER + timedelta(seconds=1)) == 1
    assert len(outbox.sent) == 1


async def test_a_reminder_that_keeps_failing_is_given_up_on():
    stuck = reminder(status=ReminderStatus.SENDING, claimed_at=NOW - timedelta(hours=1), attempts=reminder_repository.MAX_ATTEMPTS)
    repo, outbox = FakeReminders(stuck), Outbox()
    assert await ReminderService(repo).deliver_due(outbox.send, NOW) == 0
    assert outbox.sent == []  # no more attempts


# --- Telegram -------------------------------------------------------------------------------------------


async def test_sending_without_telegram_set_up_says_so():
    telegram = TelegramService(token="", chat_id="")
    assert telegram.configured is False
    with pytest.raises(BusinessRuleError, match="TELEGRAM_BOT_TOKEN"):
        await telegram.send("hi")


async def test_the_bot_token_never_appears_in_an_error(monkeypatch, caplog):
    import httpx

    async def refuse(self, url, **kwargs):
        raise httpx.ConnectError(f"cannot connect to {url}")

    monkeypatch.setattr(httpx.AsyncClient, "post", refuse)
    with pytest.raises(RuntimeError) as raised:
        await TelegramService(token="SECRET-TOKEN", chat_id="1").send("hi")
    assert "SECRET-TOKEN" not in str(raised.value) and "SECRET-TOKEN" not in caplog.text
