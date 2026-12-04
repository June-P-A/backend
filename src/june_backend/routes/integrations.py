import html
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse, RedirectResponse

from june_backend.controllers import google_auth as controller
from june_backend.exceptions import DomainError

router = APIRouter(prefix="/integrations/google", tags=["integrations"])

_PAGE = "<!doctype html><meta charset=utf-8><title>June</title><body style='font-family:sans-serif;margin:3rem'><h2>{}</h2><p>{}</p>"


@router.get("/status")
async def status() -> dict[str, bool]:
    """Whether Google Calendar is set up, and whether the user has connected it."""
    return await controller.status()


@router.get("/connect")
async def connect() -> RedirectResponse:
    """Open this in the browser: sends the user to Google to allow access to their calendar events."""
    return RedirectResponse(controller.login_url())


@router.get("/callback", response_class=HTMLResponse)
async def callback(
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> HTMLResponse:
    """Where Google sends the user back to. Shows a page for people, not JSON."""
    if error or not code or not state:
        return HTMLResponse(_PAGE.format("Not connected", "Google Calendar access was not given."), status_code=400)
    try:
        await controller.finish_login(code, state)
    except DomainError as exc:
        return HTMLResponse(_PAGE.format("Not connected", html.escape(exc.message)), status_code=400)
    return HTMLResponse(_PAGE.format("Connected", "June can use your Google Calendar now. You can close this tab."))


@router.delete("", status_code=204)
async def disconnect() -> None:
    """Forget the Google Calendar permission, and cancel it with Google."""
    await controller.disconnect()
