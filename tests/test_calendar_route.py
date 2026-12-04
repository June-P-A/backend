"""The calendar REST routes are a thin layer over the calendar controller, which `test_calendar.py` covers."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from june_backend.controllers import calendar as controller
from june_backend.exceptions import BusinessRuleError, register_exception_handlers
from june_backend.routes.calendar import router
from june_backend.schemas.calendar import EventResponse

EVENT = EventResponse(
    id="june1",
    summary="Dentist",
    when="Friday 05 December 2026, 15:00–16:00 (+0530)",
    start="2026-12-05T15:00:00+05:30",
    end="2026-12-05T16:00:00+05:30",
    all_day=False,
)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    calls: dict = {}

    async def list_events(query):
        calls["list"] = query
        return [EVENT]

    async def create_event(data):
        calls["create"] = data
        return EVENT

    async def update_event(event_id, data):
        calls["update"] = (event_id, data)
        return EVENT

    async def delete_event(event_id):
        calls["delete"] = event_id

    async def get_event(event_id):
        raise BusinessRuleError("Google Calendar isn't connected.")

    for name, fake in {
        "list_events": list_events,
        "create_event": create_event,
        "update_event": update_event,
        "delete_event": delete_event,
        "get_event": get_event,
    }.items():
        monkeypatch.setattr(controller, name, fake)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router)
    test_client = TestClient(app)
    test_client.calls = calls  # type: ignore[attr-defined]
    return test_client


def test_events_in_a_range_are_listed(client: TestClient):
    response = client.get("/calendar/events", params={"start": "2026-12-05T00:00:00", "end": "2026-12-12T00:00:00"})
    assert response.status_code == 200
    assert response.json()[0]["summary"] == "Dentist"
    assert client.calls["list"].limit == 25


def test_a_range_longer_than_31_days_is_refused(client: TestClient):
    response = client.get("/calendar/events", params={"start": "2026-12-01T00:00:00", "end": "2027-02-01T00:00:00"})
    assert response.status_code == 422


def test_an_event_is_created(client: TestClient):
    body = {"summary": "Dentist", "start": "2026-12-05T15:00:00", "end": "2026-12-05T16:00:00"}
    response = client.post("/calendar/events", json=body)
    assert response.status_code == 201
    assert client.calls["create"].summary == "Dentist"


def test_moving_an_event_needs_both_times(client: TestClient):
    response = client.patch("/calendar/events/june1", json={"start": "2026-12-05T17:00:00"})
    assert response.status_code == 422


def test_an_event_can_be_renamed(client: TestClient):
    response = client.patch("/calendar/events/june1", json={"summary": "Dentist (moved)"})
    assert response.status_code == 200
    assert client.calls["update"][0] == "june1"


def test_an_event_is_deleted(client: TestClient):
    assert client.delete("/calendar/events/june1").status_code == 204
    assert client.calls["delete"] == "june1"


def test_a_calendar_problem_is_a_plain_error(client: TestClient):
    response = client.get("/calendar/events/june1")
    assert response.status_code == 422
    assert response.json()["error"]["message"] == "Google Calendar isn't connected."
