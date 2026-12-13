"""Calendar messages on Telegram: an alert before each event, at the times its own Google reminders say, and the
day's agenda each morning. Each message is claimed in the database before it is sent, so it goes out only once."""

import asyncio
import logging
import math
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Any

from june_backend import config
from june_backend.exceptions import BusinessRuleError
from june_backend.models.base import utc_now
from june_backend.repositories.calendar_alert import CalendarAlertRepository
from june_backend.services.calendar import CalendarService, calendar_service, event_time, to_response
from june_backend.services.google_auth import GoogleAuthService, google_auth_service
from june_backend.services.telegram import TelegramService, telegram_service

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 60
# Google allows reminders up to four weeks ahead; a week covers what people set.
LOOK_AHEAD = timedelta(days=8)
# A late start (the computer was off at agenda time) still sends the agenda within this long, not in the evening.
AGENDA_LATEST = timedelta(hours=5)


@dataclass(frozen=True)
class CalendarRun:
    """What one check did, for /hooks/cron to report: enough to tell why nothing arrived."""

    local_time: str  # the time June thinks it is for the user; wrong when JUNE_TIMEZONE is missing
    agenda_due: bool
    status: str = "ok"  # or why nothing could be checked
    sent: int = 0
    agenda: str = "not due"  # not due, sent, already sent or failed

    def but(self, **changes: Any) -> "CalendarRun":
        return replace(self, **changes)


@dataclass(frozen=True)
class Alert:
    key: str
    item: dict[str, Any]
    start: datetime


def _counts(item: dict[str, Any]) -> bool:
    """Whether the user is going: cancelled events and ones they declined get no messages."""
    if item.get("status") == "cancelled":
        return False
    me = next((a for a in item.get("attendees", []) if a.get("self")), None)
    return not (me and me.get("responseStatus") == "declined")


def popup_minutes(item: dict[str, Any], defaults: list[dict[str, Any]]) -> list[int]:
    """How many minutes before the event the user asked to be reminded: the event's own popup reminders, or the
    calendar's defaults when the event uses them. (Calendar defaults are for timed events only, as in Google.)"""
    reminders = item.get("reminders") or {"useDefault": True}
    if reminders.get("useDefault"):
        chosen = [] if "date" in item["start"] else defaults
    else:
        chosen = reminders.get("overrides", [])
    return sorted({r["minutes"] for r in chosen if r.get("method") == "popup"})


def due_alerts(items: list[dict[str, Any]], defaults: list[dict[str, Any]], now: datetime) -> list[Alert]:
    """The alerts whose time has come for events that haven't started. When several reminders of one event are
    past at once (the app was off), only the latest is sent."""
    due = []
    for item in items:
        if not _counts(item):
            continue
        start, _ = event_time(item["start"])
        if start <= now:
            continue
        passed = [m for m in popup_minutes(item, defaults) if start - timedelta(minutes=m) <= now]
        if passed:
            due.append(Alert(f"alert|{item['id']}|{start.isoformat()}|{passed[0]}", item, start))
    return due


def _until(start: datetime, now: datetime) -> str:
    minutes = math.ceil((start - now).total_seconds() / 60)
    if minutes < 60:
        return f"in {minutes} min"
    hours, rest = divmod(minutes, 60)
    if hours < 24:
        return f"in {hours} h" + (f" {rest} min" if rest else "")
    days = round(minutes / (24 * 60))
    return "tomorrow" if days == 1 else f"in {days} days"


def alert_text(alert: Alert, now: datetime) -> str:
    event = to_response(alert.item)
    lines = [f"📅 {event.summary} {_until(alert.start, now)}", event.when]
    if event.location:
        lines.append(f"📍 {event.location}")
    if event.link:
        lines.append(event.link)
    return "\n".join(lines)


def agenda_text(items: list[dict[str, Any]], day: date) -> str:
    """The day's events, whole-day ones first."""
    zone = config.local_timezone()
    day_start = datetime.combine(day, time(0), tzinfo=zone)
    day_end = day_start + timedelta(days=1)
    today = []
    for item in items:
        if not _counts(item):
            continue
        start, all_day = event_time(item["start"])
        end, _ = event_time(item["end"])
        if start < day_end and end > day_start:
            today.append((not all_day, start, end, all_day, item.get("summary") or "(no title)"))
    if not today:
        return "☀️ Nothing on your calendar today."
    lines = [f"☀️ Today, {day:%A %d %B}"]
    for _, start, end, all_day, summary in sorted(today):
        lines.append(f"• All day: {summary}" if all_day else f"• {start:%H:%M}–{end:%H:%M} {summary}")
    return "\n".join(lines)


def agenda_due(now: datetime) -> bool:
    local = now.astimezone(config.local_timezone())
    send_at = datetime.combine(local.date(), config.CALENDAR_AGENDA_TIME, tzinfo=local.tzinfo)
    return send_at <= local < send_at + AGENDA_LATEST


class CalendarAlertService:
    def __init__(
        self,
        calendar: CalendarService | None = None,
        telegram: TelegramService | None = None,
        alerts: CalendarAlertRepository | None = None,
        auth: GoogleAuthService | None = None,
    ) -> None:
        self._calendar = calendar or calendar_service
        self._telegram = telegram or telegram_service
        self._alerts = alerts or CalendarAlertRepository()
        self._auth = auth or google_auth_service

    async def deliver_due(self, now: datetime | None = None) -> CalendarRun:
        """Send the event alerts and the agenda that are due now, and say what happened and why."""
        now = now or utc_now()
        local = now.astimezone(config.local_timezone())
        run = CalendarRun(local_time=local.isoformat(timespec="minutes"), agenda_due=agenda_due(now))
        if not self._telegram.configured:
            return run.but(status="telegram not set up")
        if not await self._auth.is_connected():
            return run.but(status="google not connected")
        # From the start of the day, so the agenda also lists what already began; alerts skip started events.
        day_start = datetime.combine(local.date(), time(0), tzinfo=config.local_timezone())
        try:
            items, defaults = await self._calendar.upcoming(day_start, now + LOOK_AHEAD)
        except BusinessRuleError as exc:  # Google disconnected or unreachable: try again next time
            logger.info("Calendar alerts skipped: %s", exc)
            return run.but(status=f"google error: {exc}")
        sent = 0
        for alert in due_alerts(items, defaults, now):
            sent += await self._send_once(alert.key, alert_text(alert, now))
        agenda = "not due"
        if run.agenda_due:
            agenda_sent = await self._send_once(f"agenda|{local.date().isoformat()}", agenda_text(items, local.date()))
            agenda = "sent" if agenda_sent else "already sent or failed"
            logger.info("Morning agenda for %s: %s", local.date(), agenda)
            sent += agenda_sent
        return run.but(sent=sent, agenda=agenda)

    async def _send_once(self, key: str, text: str) -> int:
        if not await self._alerts.claim(key):
            return 0
        try:
            await self._telegram.send(text)
        except Exception:
            await self._alerts.release(key)
            logger.exception("Sending a calendar message failed; it is tried again next time")
            return 0
        return 1


async def deliver_calendar_alerts(alerts: CalendarAlertService) -> None:
    """Send calendar alerts and the morning agenda to Telegram until cancelled."""
    while True:
        try:
            await alerts.deliver_due()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Checking calendar alerts failed")
        await asyncio.sleep(INTERVAL_SECONDS)


calendar_alert_service = CalendarAlertService()
