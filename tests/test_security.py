"""Only June's web app can use the REST API, and requests can't be made too large."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from june_backend.security import BodySizeLimitMiddleware, ServiceKeyMiddleware, check_service_key

KEY = "k" * 40


def app_with(key: str | None, limit: int = 1000) -> FastAPI:
    app = FastAPI()

    @app.get("/api/v1/notes")
    def notes() -> list:
        return []

    @app.post("/api/v1/echo")
    async def echo(body: dict) -> dict:
        return body

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    app.add_middleware(ServiceKeyMiddleware, key=key)
    app.add_middleware(BodySizeLimitMiddleware, limit=limit)
    return app


def client(app: FastAPI, host: str = "testclient") -> TestClient:
    return TestClient(app, client=(host, 50000))


@pytest.mark.parametrize("headers", [{}, {"X-June-Service-Key": "wrong"}, {"X-June-Service-Key": KEY[:-1]}])
def test_without_the_right_key_the_api_refuses(headers):
    response = client(app_with(KEY)).get("/api/v1/notes", headers=headers)
    assert response.status_code == 401 and response.json()["error"]["code"] == "unauthorized"


def test_with_the_key_the_api_answers():
    assert client(app_with(KEY)).get("/api/v1/notes", headers={"X-June-Service-Key": KEY}).json() == []


def test_health_needs_no_key():
    assert client(app_with(KEY)).get("/health").json() == {"ok": True}


def test_without_a_key_set_only_this_computer_is_answered():
    assert client(app_with(None), host="127.0.0.1").get("/api/v1/notes").status_code == 200
    assert client(app_with(None), host="203.0.113.9").get("/api/v1/notes").status_code == 401


def test_a_short_key_counts_as_no_key():
    assert client(app_with("short"), host="203.0.113.9").get("/api/v1/notes", headers={"X-June-Service-Key": "short"}).status_code == 401


def test_a_too_large_body_is_refused():
    headers = {"X-June-Service-Key": KEY}
    small = client(app_with(KEY)).post("/api/v1/echo", json={"text": "hi"}, headers=headers)
    assert small.status_code == 200
    large = client(app_with(KEY)).post("/api/v1/echo", json={"text": "x" * 5000}, headers=headers)
    assert large.status_code == 413


def test_production_will_not_start_without_a_key():
    with pytest.raises(RuntimeError):
        check_service_key(None, production=True)
    with pytest.raises(RuntimeError):
        check_service_key("short", production=True)
    check_service_key(KEY, production=True)
    check_service_key(None, production=False)  # only a warning
