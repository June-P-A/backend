"""The hooks outside services call answer only with their own secret, and are absent while it isn't set."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from june_backend import config
from june_backend.exceptions import register_exception_handlers
from june_backend.routes import hooks
from june_backend.services.calendar_alerts import CalendarRun

SECRET = "s" * 40


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> dict:
    seen: dict = {"updates": [], "cron": 0, "indexes": 0}

    async def ensure_indexes():
        seen["indexes"] += 1
        return True

    async def receive(update):
        seen["updates"].append(update)

    async def deliver_due_reminders():
        seen["cron"] += 1
        return 2

    async def delete_due_messages():
        return 1

    async def deliver_calendar_alerts():
        return CalendarRun(local_time="2026-11-03T07:01+05:30", agenda_due=True, sent=3, agenda="sent")

    monkeypatch.setattr(hooks, "ensure_indexes", ensure_indexes)
    monkeypatch.setattr(hooks._chat, "receive", receive)
    monkeypatch.setattr(hooks._chat, "delete_due_messages", delete_due_messages)
    monkeypatch.setattr(hooks.reminders, "deliver_due_reminders", deliver_due_reminders)
    monkeypatch.setattr(hooks.reminders, "deliver_calendar_alerts", deliver_calendar_alerts)
    monkeypatch.setattr(hooks.telegram_service, "_token", "t")
    monkeypatch.setattr(hooks.telegram_service, "_chat_id", "1")
    monkeypatch.setattr(config, "TELEGRAM_WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr(config, "CRON_SECRET", SECRET)
    return seen


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(hooks.router)
    return TestClient(app)


@pytest.mark.parametrize("headers", [{}, {"X-Telegram-Bot-Api-Secret-Token": "wrong"}])
def test_telegram_hook_refuses_without_the_secret(client, calls, headers):
    response = client.post("/hooks/telegram", json={"update_id": 1}, headers=headers)
    assert response.status_code == 401 and calls["updates"] == []


def test_telegram_hook_passes_the_update_on(client, calls):
    response = client.post("/hooks/telegram", json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
    assert response.status_code == 200 and calls["updates"] == [{"update_id": 1}]


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": SECRET + "x"}])
def test_cron_refuses_without_the_secret(client, calls, headers):
    assert client.post("/hooks/cron", headers=headers).status_code == 401 and calls["cron"] == 0


@pytest.mark.parametrize("method", ["get", "post"])
def test_cron_sends_due_reminders_and_deletes_due_messages(client, calls, method):
    response = getattr(client, method)("/hooks/cron", headers={"Authorization": f"Bearer {SECRET}"})
    assert response.json() == {
        "sent": 2,
        "deleted": 1,
        "alerts": 3,
        "calendar": "ok",
        "local_time": "2026-11-03T07:01+05:30",
        "agenda_due": True,
        "agenda": "sent",
    } and calls["cron"] == 1
    assert calls["indexes"] == 1  # makes up for the index check a serverless cold start skips


def test_hooks_are_absent_while_their_secret_is_not_set(client, calls, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_WEBHOOK_SECRET", None)
    monkeypatch.setattr(config, "CRON_SECRET", None)
    assert client.post("/hooks/telegram", json={}, headers={"X-Telegram-Bot-Api-Secret-Token": ""}).status_code == 404
    assert client.get("/hooks/cron", headers={"Authorization": "Bearer "}).status_code == 404


def test_a_short_secret_counts_as_not_set(monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "short")
    assert config._secret("CRON_SECRET") is None
    monkeypatch.setenv("CRON_SECRET", SECRET)
    assert config._secret("CRON_SECRET") == SECRET


def test_the_telegram_hook_checks_the_secret_before_reading_the_body(client, calls, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_WEBHOOK_SECRET", None)
    response = client.post("/hooks/telegram", content=b"{not json", headers={"Content-Type": "application/json"})
    assert response.status_code == 404


def test_the_telegram_hook_refuses_a_body_that_is_not_an_update(client, calls):
    headers = {"X-Telegram-Bot-Api-Secret-Token": SECRET, "Content-Type": "application/json"}
    assert client.post("/hooks/telegram", content=b"{not json", headers=headers).status_code == 400
    assert client.post("/hooks/telegram", json=[1, 2], headers=headers).status_code == 400
    assert calls["updates"] == []
