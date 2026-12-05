from urllib.parse import parse_qs, urlparse

from june_backend.services.google_auth import google_auth_service


async def login_url() -> dict[str, str]:
    """Where to send the user, and the `state` the web app keeps in a cookie to check the callback with."""
    url = await google_auth_service.start_login()
    state = parse_qs(urlparse(url).query)["state"][0]
    return {"url": url, "state": state}


async def finish_login(code: str, state: str) -> None:
    await google_auth_service.finish_login(code, state)


async def status() -> dict[str, bool]:
    return {"configured": google_auth_service.configured, "connected": await google_auth_service.is_connected()}


async def disconnect() -> None:
    await google_auth_service.disconnect()
