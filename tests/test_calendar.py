"""Google Calendar: what is sent to Google, free time, errors, and the login rules. Google itself is faked."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httplib2
import pytest
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError

from june_backend import config, crypto
from june_backend.exceptions import BusinessRuleError, NotFoundError
from june_backend.schemas.calendar import EventCreate, EventQuery, EventUpdate
from june_backend.services.calendar import CalendarService, _busy, free_slots, to_response
from june_backend.services.google_auth import GoogleAuthService


@pytest.fixture(autouse=True)
def colombo(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", ZoneInfo("Asia/Colombo"))
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setattr(config, "GOOGLE_CLIENT_SECRET", "client-secret")


def at(day, hour, minute=0):
    return datetime(2026, 11, day, hour, minute, tzinfo=ZoneInfo("Asia/Colombo"))


def timed(summary, start, end, **extra):
    return {
        "id": "e1",
        "summary": summary,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
        **extra,
    }


# --- a fake of the part of Google's client that is used --------------------------------------------------


def http_error(status):
    return HttpError(httplib2.Response({"status": status}), b"{}")


class Call:
    def __init__(self, owner, name, kwargs):
        self.owner, self.name, self.kwargs = owner, name, kwargs

    def execute(self):
        self.owner.calls.append((self.name, self.kwargs))
        outcome = self.owner.results.get(self.name)
        if isinstance(outcome, list):
            outcome = outcome.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome if outcome is not None else {}


class FakeGoogle:
    """`service.events().<method>(...).execute()`, answering with whatever the test set up."""

    def __init__(self, **results):
        self.results, self.calls = results, []

    def events(self):
        owner = self
        return SimpleNamespace(**{name: (lambda n=name, **kw: Call(owner, n, kw)) for name in ("list", "get", "insert", "patch", "delete")})

    def sent(self, name):
        return next(kwargs for called, kwargs in self.calls if called == name)


class FakeAuth:
    async def credentials(self):
        return object()


def calendar(**results):
    google = FakeGoogle(**results)
    return CalendarService(FakeAuth(), lambda credentials: google), google


# --- free time -------------------------------------------------------------------------------------------


def test_free_time_is_what_is_left_between_events_within_waking_hours():
    busy = _busy([timed("Meeting", at(3, 10), at(3, 11)), timed("Lunch", at(3, 13), at(3, 14))])
    slots = free_slots(busy, at(3, 0), at(3, 23, 59), 60)
    assert [(s.hour, e.hour) for s, e in slots] == [(8, 10), (11, 13), (14, 20)]  # nothing at 3am or 10pm


def test_gaps_shorter_than_asked_are_left_out():
    busy = _busy([timed("A", at(3, 8), at(3, 9)), timed("B", at(3, 9, 20), at(3, 20))])
    assert free_slots(busy, at(3, 0), at(3, 23), 30) == []
    assert len(free_slots(busy, at(3, 0), at(3, 23), 15)) == 1


def test_overlapping_events_are_not_counted_twice():
    busy = _busy([timed("A", at(3, 9), at(3, 12)), timed("B", at(3, 10), at(3, 11))])
    assert [(s.hour, e.hour) for s, e in free_slots(busy, at(3, 0), at(3, 23), 60)] == [(8, 9), (12, 20)]


def test_events_marked_free_or_cancelled_do_not_block_time():
    busy = _busy(
        [timed("Birthday", at(3, 9), at(3, 17), transparency="transparent"), timed("Gone", at(3, 9), at(3, 17), status="cancelled")]
    )
    assert busy == []


def test_every_day_in_the_range_is_searched_and_the_range_is_respected():
    slots = free_slots([], at(3, 14), at(4, 10), 60)
    assert [(s.day, s.hour, e.day, e.hour) for s, e in slots] == [(3, 14, 3, 20), (4, 8, 4, 10)]


def test_an_all_day_event_blocks_the_whole_day():
    busy = _busy([{"id": "x", "summary": "Away", "start": {"date": "2026-11-03"}, "end": {"date": "2026-11-04"}}])
    assert free_slots(busy, at(3, 0), at(3, 23), 30) == []


# --- what Google sends back ------------------------------------------------------------------------------


def test_an_event_is_described_on_the_users_clock():
    shown = to_response(timed("Dentist", at(3, 15), at(3, 16), location="Main St", htmlLink="https://g/e"))
    assert shown.when == "Tuesday 03 November 2026, 15:00–16:00 (+0530)"
    assert (shown.start, shown.all_day, shown.link) == (at(3, 15).isoformat(), False, "https://g/e")


def test_a_whole_day_event_says_so():
    shown = to_response({"id": "x", "start": {"date": "2026-11-03"}, "end": {"date": "2026-11-04"}})
    assert (shown.all_day, shown.start, shown.when, shown.summary) == (True, "2026-11-03", "Tuesday 03 November 2026 (all day)", "(no title)")


# --- what is sent to Google ------------------------------------------------------------------------------


async def test_a_created_event_has_a_stable_id_the_right_zone_and_no_invitations():
    service, google = calendar(insert=timed("Dentist", at(3, 15), at(3, 16)))
    data = EventCreate(summary="Dentist", start="2026-11-03T15:00:00+05:30", end="2026-11-03T16:00:00+05:30", location="Main St")
    await service.create(data)
    again = EventCreate(summary="Dentist", start="2026-11-03T15:00:00+05:30", end="2026-11-03T16:00:00+05:30")
    await service.create(again)
    first, second = (kwargs for name, kwargs in google.calls if name == "insert")
    assert first["body"]["id"] == second["body"]["id"] and first["body"]["id"].startswith("june")
    assert set(first["body"]["id"]) <= set("0123456789abcdefghijklmnopqrstuv")  # what Google allows
    assert first["body"]["start"] == {"dateTime": "2026-11-03T15:00:00+05:30", "timeZone": "Asia/Colombo"}
    assert first["body"]["location"] == "Main St" and "attendees" not in first["body"]
    assert first["sendUpdates"] == "none" and first["calendarId"] == "primary"


async def test_a_time_without_an_offset_is_on_the_users_clock():
    service, google = calendar(insert=timed("Dentist", at(3, 15), at(3, 16)))
    await service.create(EventCreate(summary="Dentist", start="2026-11-03T15:00:00", end="2026-11-03T16:00:00"))
    assert google.sent("insert")["body"]["start"]["dateTime"] == "2026-11-03T15:00:00+05:30"


async def test_creating_the_same_event_again_returns_the_one_that_exists():
    existing = timed("Dentist", at(3, 15), at(3, 16), status="confirmed")
    service, google = calendar(insert=http_error(409), get=existing)
    shown = await service.create(EventCreate(summary="Dentist", start=at(3, 15), end=at(3, 16)))
    assert shown.summary == "Dentist" and not [c for c in google.calls if c[0] == "patch"]


async def test_an_event_that_was_deleted_and_is_created_again_is_brought_back():
    deleted = timed("Dentist", at(3, 15), at(3, 16), status="cancelled")
    service, google = calendar(insert=http_error(409), get=deleted, patch=timed("Dentist", at(3, 15), at(3, 16)))
    await service.create(EventCreate(summary="Dentist", start=at(3, 15), end=at(3, 16)))
    assert google.sent("patch")["body"]["status"] == "confirmed"


async def test_a_whole_day_event_uses_dates_with_an_exclusive_end():
    service, google = calendar(insert={"id": "x", "start": {"date": "2026-11-03"}, "end": {"date": "2026-11-04"}})
    await service.create(EventCreate(summary="Away", start=at(3, 9), end=at(3, 9), all_day=True))
    body = google.sent("insert")["body"]
    assert (body["start"], body["end"]) == ({"date": "2026-11-03"}, {"date": "2026-11-04"})


async def test_updating_changes_only_what_was_given_and_can_clear_text():
    service, google = calendar(get=timed("Dentist", at(3, 15), at(3, 16)), patch=timed("Dentist", at(4, 9), at(4, 10)))
    await service.update("e1", EventUpdate(start=at(4, 9), end=at(4, 10), location=None))
    body = google.sent("patch")["body"]
    assert set(body) == {"start", "end", "location"} and body["location"] == ""


def test_moving_an_event_needs_both_times():
    with pytest.raises(ValueError, match="both start and end"):
        EventUpdate(start=at(4, 9))
    with pytest.raises(ValueError, match="end after"):
        EventCreate(summary="x", start=at(4, 10), end=at(4, 9))


def test_looking_at_too_long_a_range_is_refused():
    with pytest.raises(ValueError, match="no more than"):
        EventQuery(start=at(1, 0), end=at(1, 0) + timedelta(days=60))


async def test_free_slots_come_from_the_events_in_the_range():
    service, _ = calendar(list={"items": [timed("Meeting", at(3, 9), at(3, 17))]})
    slots = await service.free(at(3, 0), at(3, 23), 60)
    assert [(s.start.astimezone(ZoneInfo("Asia/Colombo")).hour, s.minutes) for s in slots] == [(8, 60), (17, 180)]


# --- when Google says no ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "kind", "message"),
    [
        (http_error(404), NotFoundError, "not found"),
        (http_error(403), BusinessRuleError, "connect it again"),
        (http_error(400), BusinessRuleError, "did not accept"),
        (http_error(500), BusinessRuleError, "not answering"),
        (RefreshError("invalid_grant: Token has been expired or revoked."), BusinessRuleError, "connect it again"),
        (OSError("network down"), BusinessRuleError, "could not be reached"),
    ],
)
async def test_google_failures_become_plain_messages(failure, kind, message):
    service, _ = calendar(get=failure)
    with pytest.raises(kind, match=message) as raised:
        await service.get("e1")
    assert "invalid_grant" not in str(raised.value) and "Token has been" not in str(raised.value)


async def test_a_bug_in_our_own_code_is_not_disguised():
    service, _ = calendar(get=ZeroDivisionError("bug"))
    with pytest.raises(ZeroDivisionError):
        await service.get("e1")


# --- connecting ------------------------------------------------------------------------------------------


class MemoryCredentials:
    def __init__(self):
        self.saved = None
        self.logins = {}

    async def get(self):
        return self.saved

    async def save(self, credential):
        self.saved = credential

    async def delete(self):
        self.saved = None

    async def add_login(self, login):
        self.logins[login.id] = login

    async def take_login(self, login_id):
        login = self.logins.pop(login_id, None)
        return (login.code_verifier, login.expires_at) if login else None


class FakeFlow:
    code_verifier = "verifier-1"

    def __init__(self, refresh_token="refresh-secret", scopes=("https://www.googleapis.com/auth/calendar.events",)):
        self.credentials = SimpleNamespace(refresh_token=refresh_token, scopes=list(scopes))

    def fetch_token(self, code):
        assert code == "the-code"


@pytest.fixture
def key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setattr(config, "TOKEN_KEY", Fernet.generate_key().decode())


async def test_the_login_link_asks_for_calendar_events_only_and_offline_access():
    url = await GoogleAuthService(MemoryCredentials()).start_login()
    assert "calendar.events" in url and "access_type=offline" in url and "prompt=consent" in url
    assert "code_challenge=" in url and "state=" in url and "client_id=client-id" in url
    assert "client-secret" not in url


async def test_a_login_can_only_be_finished_by_the_one_that_was_started(monkeypatch, key):
    auth = GoogleAuthService(MemoryCredentials())
    with pytest.raises(BusinessRuleError, match="no longer valid"):
        await auth.finish_login("the-code", "made-up-state")  # e.g. a link someone else crafted
    url = await auth.start_login()
    state = url.split("state=")[1].split("&")[0]
    monkeypatch.setattr(auth, "_flow", lambda verifier=None: FakeFlow())
    await auth.finish_login("the-code", state)
    with pytest.raises(BusinessRuleError, match="no longer valid"):
        await auth.finish_login("the-code", state)  # the same link twice


async def test_a_login_started_on_one_instance_can_be_finished_on_another(monkeypatch, key):
    store = MemoryCredentials()  # stands in for the shared database
    state = (await GoogleAuthService(store).start_login()).split("state=")[1].split("&")[0]
    assert state not in store.logins  # only a hash of the state is kept
    other = GoogleAuthService(store)
    monkeypatch.setattr(other, "_flow", lambda verifier=None: FakeFlow())
    await other.finish_login("the-code", state)
    assert store.saved is not None


async def test_an_expired_login_is_refused(monkeypatch):
    store = MemoryCredentials()
    auth = GoogleAuthService(store)
    state = (await auth.start_login()).split("state=")[1].split("&")[0]
    for login in store.logins.values():
        login.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    with pytest.raises(BusinessRuleError, match="no longer valid"):
        await auth.finish_login("the-code", state)


async def test_the_refresh_token_is_kept_encrypted(monkeypatch, key):
    store = MemoryCredentials()
    auth = GoogleAuthService(store)
    state = (await auth.start_login()).split("state=")[1].split("&")[0]
    monkeypatch.setattr(auth, "_flow", lambda verifier=None: FakeFlow())
    await auth.finish_login("the-code", state)
    assert "refresh-secret" not in store.saved.encrypted_refresh_token
    assert crypto.decrypt(store.saved.encrypted_refresh_token) == "refresh-secret"
    credentials = await auth.credentials()
    assert credentials.refresh_token == "refresh-secret" and credentials.token is None


@pytest.mark.parametrize(
    ("flow", "message"),
    [
        (FakeFlow(refresh_token=None), "long-lasting access"),
        (FakeFlow(scopes=["openid"]), "not allowed"),
    ],
)
async def test_a_login_without_what_is_needed_connects_nothing(monkeypatch, key, flow, message):
    store = MemoryCredentials()
    auth = GoogleAuthService(store)
    state = (await auth.start_login()).split("state=")[1].split("&")[0]
    monkeypatch.setattr(auth, "_flow", lambda verifier=None: flow)
    with pytest.raises(BusinessRuleError, match=message):
        await auth.finish_login("the-code", state)
    assert store.saved is None


async def test_using_calendar_before_connecting_says_how_to_connect():
    with pytest.raises(BusinessRuleError, match="integrations/google/connect"):
        await GoogleAuthService(MemoryCredentials()).credentials()


async def test_using_calendar_without_a_google_client_says_how_to_set_it_up(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", None)
    with pytest.raises(BusinessRuleError, match="GOOGLE_CLIENT_ID"):
        await GoogleAuthService(MemoryCredentials()).credentials()
    assert GoogleAuthService(MemoryCredentials()).configured is False

