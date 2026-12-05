from fastapi import APIRouter
from pydantic import BaseModel, Field

from june_backend.controllers import google_auth as controller

router = APIRouter(prefix="/integrations/google", tags=["integrations"])


class LoginStart(BaseModel):
    url: str
    state: str


class LoginFinish(BaseModel):
    code: str = Field(min_length=1, max_length=2000)
    state: str = Field(min_length=1, max_length=200)


@router.get("/status")
async def status() -> dict[str, bool]:
    """Whether Google Calendar is set up, and whether the user has connected it."""
    return await controller.status()


@router.post("/connect", response_model=LoginStart)
async def connect() -> LoginStart:
    """Start connecting: the Google page to send the user to, and the `state` to check the callback with.

    The web app keeps `state` in a cookie of the browser that started, so a link someone else made can't
    finish a login here.
    """
    return LoginStart(**await controller.login_url())


@router.post("/finish", status_code=204)
async def finish(data: LoginFinish) -> None:
    """Finish connecting with the code Google sent back to the web app."""
    await controller.finish_login(data.code, data.state)


@router.delete("", status_code=204)
async def disconnect() -> None:
    """Forget the Google Calendar permission, and cancel it with Google."""
    await controller.disconnect()
