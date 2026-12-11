"""The user's Google Calendar (the primary calendar, events only).

Google's client is blocking, so every call runs in a thread. Failures become short messages written for the user.
"""

import asyncio
import hashlib
import logging
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from google.auth.exceptions import GoogleAuthError, TransportError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from june_backend import config
from june_backend.exceptions import BusinessRuleError, NotFoundError
from june_backend.schemas.calendar import EventCreate, EventQuery, EventResponse, EventUpdate, FreeSlot
from june_backend.services.google_auth import RECONNECT, GoogleAuthService, connect_url, google_auth_service

logger = logging.getLogger(__name__)

_CALENDAR = "primary"
# Free time is looked for within waking hours, so "when am I free" doesn't suggest 3am.
_DAY_FROM, _DAY_TO = time(8, 0), time(20, 0)
_MAX_SLOTS = 10
_MAX_SLOT_DAYS = 14


def _local() -> tzinfo:
    return config.local_timezone()


def _event_id(summary: str, start: datetime, end: datetime) -> str:
    """The same event always gets the same id, so a retried create can't add it twice.

    Google ids use the characters 0-9 and a-v; a hex digest fits.
    """
    return "june" + hashlib.sha1(f"{summary}|{start.isoformat()}|{end.isoformat()}".encode()).hexdigest()


def _when(start: datetime, end: datetime, all_day: bool) -> str:
    start, end = start.astimezone(_local()), end.astimezone(_local())
    if all_day:
        return f"{start:%A %d %B %Y} (all day)"
    return f"{start:%A %d %B %Y, %H:%M}–{end:%H:%M} ({start.tzname()})"


def event_time(value: dict[str, str]) -> tuple[datetime, bool]:
    """A Google event time as a datetime on the user's clock; the flag says it is a whole day."""
    if "dateTime" in value:
        return datetime.fromisoformat(value["dateTime"]).astimezone(_local()), False
    return datetime.combine(date.fromisoformat(value["date"]), time(0), tzinfo=_local()), True


def to_response(item: dict[str, Any]) -> EventResponse:
    start, all_day = event_time(item["start"])
    end, _ = event_time(item["end"])
    return EventResponse(
        id=item["id"],
        summary=item.get("summary") or "(no title)",
        when=_when(start, end, all_day),
        start=start.date().isoformat() if all_day else start.isoformat(),
        end=end.date().isoformat() if all_day else end.isoformat(),
        all_day=all_day,
        description=item.get("description"),
        location=item.get("location"),
        link=item.get("htmlLink"),
    )


def _timed(value: datetime) -> dict[str, str]:
    local = value.astimezone(_local())
    body = {"dateTime": local.isoformat()}
    if zone := getattr(_local(), "key", None):  # a named zone keeps daylight saving right for repeating events
        body["timeZone"] = zone
    return body


def _span(start: datetime, end: datetime, all_day: bool) -> tuple[dict[str, str], dict[str, str]]:
    if not all_day:
        return _timed(start), _timed(end)
    first = start.astimezone(_local()).date()
    last = max(end.astimezone(_local()).date(), first + timedelta(days=1))  # Google's end date is exclusive
    return {"date": first.isoformat()}, {"date": last.isoformat()}


def _busy(events: list[dict[str, Any]]) -> list[tuple[datetime, datetime]]:
    """When the user is busy, from their events. Cancelled events and ones marked "free" don't count."""
    spans = []
    for item in events:
        if item.get("status") == "cancelled" or item.get("transparency") == "transparent":
            continue
        start, _ = event_time(item["start"])
        end, _ = event_time(item["end"])
        spans.append((start, end))
    return sorted(spans)


def free_slots(
    busy: list[tuple[datetime, datetime]], start: datetime, end: datetime, minutes: int
) -> list[tuple[datetime, datetime]]:
    """The gaps of at least `minutes` between busy times, within waking hours, day by day."""
    slots: list[tuple[datetime, datetime]] = []
    zone = _local()
    day = start.astimezone(zone).date()
    while day <= end.astimezone(zone).date():
        cursor = max(start, datetime.combine(day, _DAY_FROM, tzinfo=zone))
        limit = min(end, datetime.combine(day, _DAY_TO, tzinfo=zone))
        for busy_start, busy_end in busy:
            if busy_end <= cursor or busy_start >= limit:
                continue
            if busy_start - cursor >= timedelta(minutes=minutes):
                slots.append((cursor, busy_start))
            cursor = max(cursor, busy_end)
        if limit - cursor >= timedelta(minutes=minutes):
            slots.append((cursor, limit))
        day += timedelta(days=1)
    return slots


def _translate(exc: Exception) -> Exception:
    """What went wrong with Google, in words the user (or the model) can act on. Details stay in the log."""
    if isinstance(exc, GoogleAuthError) and not isinstance(exc, TransportError):
        return BusinessRuleError(RECONNECT.format(url=connect_url()))
    if isinstance(exc, HttpError):
        status = exc.resp.status
        if status == 404:
            return NotFoundError("That event was not found in the calendar")
        if status in {401, 403}:
            return BusinessRuleError(RECONNECT.format(url=connect_url()))
        if status == 400:
            return BusinessRuleError("Google did not accept those event details. Check the times and try again.")
        return BusinessRuleError("Google Calendar is not answering properly right now. Try again shortly.")
    if isinstance(exc, TransportError | TimeoutError | OSError):
        return BusinessRuleError("Google Calendar could not be reached. Check the internet connection and try again.")
    return exc


class CalendarService:
    def __init__(self, auth: GoogleAuthService | None = None, build_service: Callable[[Any], Any] | None = None) -> None:
        self._auth = auth or google_auth_service
        self._build = build_service or (lambda credentials: build("calendar", "v3", credentials=credentials, cache_discovery=False))

    async def _run(self, work: Callable[[Any], Any]) -> Any:
        credentials = await self._auth.credentials()

        def call() -> Any:
            return work(self._build(credentials))

        try:
            return await asyncio.to_thread(call)
        except Exception as exc:
            translated = _translate(exc)
            if translated is exc:
                raise
            logger.warning("Google Calendar call failed: %s", type(exc).__name__, exc_info=True)
            raise translated from None

    async def events(self, query: EventQuery) -> list[dict[str, Any]]:
        def work(service: Any) -> list[dict[str, Any]]:
            return (
                service.events()
                .list(
                    calendarId=_CALENDAR,
                    timeMin=query.start.isoformat(),
                    timeMax=query.end.isoformat(),
                    q=query.query,
                    maxResults=query.limit,
                    singleEvents=True,
                    orderBy="startTime",
                )
                .execute()
                .get("items", [])
            )

        return await self._run(work)

    async def upcoming(self, start: datetime, end: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Events between two times, with the calendar's default reminders (used by events that set none)."""

        def work(service: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            found = (
                service.events()
                .list(
                    calendarId=_CALENDAR,
                    timeMin=start.isoformat(),
                    timeMax=end.isoformat(),
                    maxResults=250,
                    singleEvents=True,
                    orderBy="startTime",
                )
                .execute()
            )
            return found.get("items", []), found.get("defaultReminders", [])

        return await self._run(work)

    async def search(self, query: EventQuery) -> list[EventResponse]:
        return [to_response(item) for item in await self.events(query)]

    async def free(self, start: datetime, end: datetime, minutes: int) -> list[FreeSlot]:
        if end <= start or end - start > timedelta(days=_MAX_SLOT_DAYS):
            raise BusinessRuleError(f"Look for free time within a range of up to {_MAX_SLOT_DAYS} days.")
        window = EventQuery(start=start, end=end, limit=50)
        gaps = free_slots(_busy(await self.events(window)), start, end, minutes)[:_MAX_SLOTS]
        return [
            FreeSlot(when=_when(a, b, False), start=a, end=b, minutes=int((b - a).total_seconds() // 60))
            for a, b in gaps
        ]

    async def get(self, event_id: str) -> EventResponse:
        item = await self._run(lambda service: service.events().get(calendarId=_CALENDAR, eventId=event_id).execute())
        return to_response(item)

    async def create(self, data: EventCreate) -> EventResponse:
        start, end = _span(data.start, data.end, data.all_day)
        event_id = _event_id(data.summary, data.start, data.end)
        body = {"summary": data.summary, "start": start, "end": end}
        if data.description:
            body["description"] = data.description
        if data.location:
            body["location"] = data.location

        def work(service: Any) -> dict[str, Any]:
            try:
                # No invitations are sent: this only puts the event in the user's own calendar.
                return service.events().insert(calendarId=_CALENDAR, body={**body, "id": event_id}, sendUpdates="none").execute()
            except HttpError as exc:
                if exc.resp.status != 409:
                    raise
            # The same event was made before (a retry), or it was deleted and the id is still reserved.
            existing = service.events().get(calendarId=_CALENDAR, eventId=event_id).execute()
            if existing.get("status") != "cancelled":
                return existing
            revived = {**body, "status": "confirmed"}
            return service.events().patch(calendarId=_CALENDAR, eventId=event_id, body=revived, sendUpdates="none").execute()

        return to_response(await self._run(work))

    async def update(self, event_id: str, data: EventUpdate) -> EventResponse:
        changes: dict[str, Any] = {}
        sent = data.model_dump(exclude_unset=True)
        if "summary" in sent:
            changes["summary"] = data.summary
        if "start" in sent:
            changes["start"], changes["end"] = _timed(data.start), _timed(data.end)  # type: ignore[arg-type]
        for name in ("description", "location"):
            if name in sent:
                changes[name] = sent[name] or ""  # an empty string clears it in Google

        def work(service: Any) -> dict[str, Any]:
            existing = service.events().get(calendarId=_CALENDAR, eventId=event_id).execute()
            if "start" in changes and "date" in existing["start"]:
                changes["start"], changes["end"] = _span(data.start, data.end, True)  # type: ignore[arg-type]
            return service.events().patch(calendarId=_CALENDAR, eventId=event_id, body=changes, sendUpdates="none").execute()

        return to_response(await self._run(work))

    async def delete(self, event_id: str) -> None:
        await self._run(lambda service: service.events().delete(calendarId=_CALENDAR, eventId=event_id, sendUpdates="none").execute())


calendar_service = CalendarService()
