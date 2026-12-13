"""Calendar alerts on Telegram: sent at the event's own reminder times, once, and the agenda once each morning."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from june_backend import config
from june_backend.exceptions import BusinessRuleError
from june_backend.services.calendar_alerts import CalendarAlertService, agenda_due, agenda_text, due_alerts

ZONE = ZoneInfo("Asia/Colombo")


@pytest.fixture(autouse=True)
def colombo(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", ZONE)
    monkeypatch.setattr(config, "CALENDAR_AGENDA_TIME", time(7, 0))


def at(hour, minute=0, day=3):
    return datetime(2026, 11, day, hour, minute, tzinfo=ZONE)


def event(summary="Dentist", start=None, minutes=(10,), event_id="e1", **extra):
    start = start or at(15)
    reminders = {"useDefault": False, "overrides": [{"method": "popup", "minutes": m} for m in minutes]}
    return {
        "id": event_id,
        "summary": summary,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": (start + timedelta(hours=1)).isoformat()},
        "reminders": reminders,
        **extra,
    }


def all_day(summary, day=3):
    return {"id": summary, "summary": summary, "start": {"date": f"2026-11-0{day}"}, "end": {"date": f"2026-11-0{day + 1}"}}


# --- which alerts are due --------------------------------------------------------------------------------


def test_an_alert_is_due_from_its_reminder_time_until_the_event_starts():
    item = event(start=at(15), minutes=(10,))
    assert due_alerts([item], [], at(14, 49)) == []
    assert [a.key for a in due_alerts([item], [], at(14, 50))] == [f"alert|e1|{at(15).isoformat()}|10"]
    assert due_alerts([item], [], at(15)) == []  # started: too late to remind


def test_only_the_latest_of_several_passed_reminders_is_sent():
    item = event(start=at(15), minutes=(30, 10))
    assert due_alerts([item], [], at(14, 40))[0].key.endswith("|30")
    assert due_alerts([item], [], at(14, 55))[0].key.endswith("|10")


def test_events_using_defaults_follow_the_calendar_defaults():
    item = event(start=at(15)) | {"reminders": {"useDefault": True}}
    assert due_alerts([item], [{"method": "popup", "minutes": 30}], at(14, 30))
    assert due_alerts([item], [{"method": "email", "minutes": 30}], at(14, 30)) == []  # only popups alert


def test_events_without_reminders_cancelled_or_declined_get_no_alert():
    declined = event(attendees=[{"email": "me@x", "self": True, "responseStatus": "declined"}])
    items = [event(minutes=()), event(status="cancelled"), declined]
    assert due_alerts(items, [{"method": "popup", "minutes": 10}], at(14, 55)) == []


# --- the agenda ------------------------------------------------------------------------------------------


def test_the_agenda_lists_the_day_whole_day_events_first():
    items = [event("Standup", at(9)), all_day("Holiday"), event("Tomorrow", at(9, day=4)), event("Gone", at(10), status="cancelled")]
    assert agenda_text(items, at(0).date()) == "☀️ Today, Tuesday 03 November\n• All day: Holiday\n• 09:00–10:00 Standup"


def test_an_empty_day_says_so():
    assert agenda_text([], at(0).date()) == "☀️ Nothing on your calendar today."


def test_the_agenda_is_due_from_seven_for_a_few_hours():
    assert not agenda_due(at(6, 59))
    assert agenda_due(at(7)) and agenda_due(at(11, 59))
    assert not agenda_due(at(15))


@pytest.mark.parametrize(
    ("written", "meant"),
    [("07:00", time(7)), ("07.00", time(7)), ("7", time(7)), ("7.30", time(7, 30)), ("", time(7)), ("seven", time(7)), ("25:00", time(7))],
)
def test_the_agenda_time_is_read_as_people_write_it_and_a_typo_never_stops_the_app(written, meant):
    assert config.agenda_time(written) == meant


# --- sending ---------------------------------------------------------------------------------------------


class FakeCalendar:
    def __init__(self, items, defaults=(), error=None):
        self.items, self.defaults, self.error = items, list(defaults), error

    async def upcoming(self, start, end):
        if self.error:
            raise self.error
        return self.items, self.defaults


class FakeTelegram:
    configured = True

    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    async def send(self, text, buttons=None, entities=None):
        if self.fail:
            raise RuntimeError("telegram down")
        self.sent.append(text)
        return [1]


class FakeClaims:
    def __init__(self):
        self.keys = set()

    async def claim(self, key):
        if key in self.keys:
            return False
        self.keys.add(key)
        return True

    async def release(self, key):
        self.keys.discard(key)


class FakeAuth:
    def __init__(self, connected=True):
        self.connected = connected

    async def is_connected(self):
        return self.connected


def service(items, telegram=None, connected=True, **calendar):
    claims = FakeClaims()
    telegram = telegram or FakeTelegram()
    return CalendarAlertService(FakeCalendar(items, **calendar), telegram, claims, FakeAuth(connected)), telegram, claims


async def test_an_alert_is_sent_once():
    alerts, telegram, _ = service([event(location="Clinic", htmlLink="https://cal/e1")])
    assert (await alerts.deliver_due(at(14, 52))).sent == 1
    assert (await alerts.deliver_due(at(14, 53))).sent == 0
    assert telegram.sent == ["📅 Dentist in 8 min\nTuesday 03 November 2026, 15:00–16:00 (+0530)\n📍 Clinic\nhttps://cal/e1"]


async def test_a_failed_send_is_tried_again():
    telegram = FakeTelegram(fail=True)
    alerts, _, claims = service([event()], telegram)
    assert (await alerts.deliver_due(at(14, 52))).sent == 0 and claims.keys == set()
    telegram.fail = False
    assert (await alerts.deliver_due(at(14, 53))).sent == 1


async def test_the_agenda_goes_out_once_a_morning():
    alerts, telegram, _ = service([event("Standup", at(9), minutes=())])
    assert (await alerts.deliver_due(at(7, 1))).sent == 1
    assert (await alerts.deliver_due(at(7, 2))).sent == 0
    assert telegram.sent[0].startswith("☀️ Today")


async def test_nothing_is_sent_without_google_or_while_it_fails_and_the_run_says_why():
    alerts, telegram, _ = service([event()], connected=False)
    run = await alerts.deliver_due(at(14, 52))
    assert (run.sent, run.status) == (0, "google not connected")
    alerts, telegram, _ = service([], error=BusinessRuleError("Reconnect Google"))
    run = await alerts.deliver_due(at(7, 1))
    assert (run.sent, run.status) == (0, "google error: Reconnect Google") and telegram.sent == []
    telegram = FakeTelegram()
    telegram.configured = False
    alerts, _, _ = service([event()], telegram)
    assert (await alerts.deliver_due(at(7, 1))).status == "telegram not set up"


async def test_the_run_reports_the_local_time_and_what_happened_to_the_agenda():
    alerts, _, _ = service([])
    early = await alerts.deliver_due(at(6, 30))
    assert (early.local_time, early.agenda_due, early.agenda, early.status) == ("2026-11-03T06:30+05:30", False, "not due", "ok")
    assert (await alerts.deliver_due(at(7, 5))).agenda == "sent"
    assert (await alerts.deliver_due(at(7, 6))).agenda == "already sent or failed"
