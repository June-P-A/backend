"""Connecting June to the user's Google Calendar (OAuth) and holding on to that permission.

Only a refresh token is kept, encrypted. It is exchanged for a short-lived access token whenever Calendar is used.
"""

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

import httpx
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from june_backend import config
from june_backend.crypto import decrypt, encrypt
from june_backend.exceptions import BusinessRuleError
from june_backend.models.google_credential import GoogleCredential
from june_backend.repositories.google_credential import GoogleCredentialRepository

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
_TOKEN_URI = "https://oauth2.googleapis.com/token"
_REVOKE_URI = "https://oauth2.googleapis.com/revoke"
_LOGIN_LIFETIME = timedelta(minutes=10)

NOT_SET_UP = (
    "Google Calendar isn't set up. Create an OAuth client in Google Cloud and set GOOGLE_CLIENT_ID and "
    "GOOGLE_CLIENT_SECRET (see the README)."
)
NOT_CONNECTED = "Google Calendar isn't connected. Open {url} in your browser to connect it."
RECONNECT = "Google Calendar access has expired or was taken away. Open {url} in your browser to connect it again."


def connect_url() -> str:
    return config.GOOGLE_REDIRECT_URI.rsplit("/", 1)[0] + "/connect"


class GoogleAuthService:
    def __init__(self, credentials: GoogleCredentialRepository | None = None) -> None:
        self._credentials = credentials or GoogleCredentialRepository()
        # state -> (PKCE verifier, expiry) of logins that were started and not finished. In memory is enough: a
        # restart in the middle of a login only means starting it again.
        self._logins: dict[str, tuple[str, datetime]] = {}

    @property
    def configured(self) -> bool:
        return bool(config.GOOGLE_CLIENT_ID and config.GOOGLE_CLIENT_SECRET)

    def _client_config(self) -> dict:
        return {
            "web": {
                "client_id": config.GOOGLE_CLIENT_ID,
                "client_secret": config.GOOGLE_CLIENT_SECRET,
                "auth_uri": _AUTH_URI,
                "token_uri": _TOKEN_URI,
                "redirect_uris": [config.GOOGLE_REDIRECT_URI],
            }
        }

    def _flow(self, verifier: str | None = None) -> Flow:
        if not self.configured:
            raise BusinessRuleError(NOT_SET_UP)
        if urlparse(config.GOOGLE_REDIRECT_URI).hostname in {"localhost", "127.0.0.1"}:
            # oauthlib insists on https unless told this is a local address, which Google allows for development.
            os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
        return Flow.from_client_config(
            self._client_config(), scopes=SCOPES, redirect_uri=config.GOOGLE_REDIRECT_URI, code_verifier=verifier
        )

    def start_login(self) -> str:
        """The Google page to send the user to. Remembers the login so only its own callback is accepted."""
        now = datetime.now(UTC)
        self._logins = {state: login for state, login in self._logins.items() if login[1] > now}
        flow = self._flow()
        url, state = flow.authorization_url(prompt="consent", include_granted_scopes="false")
        self._logins[state] = (flow.code_verifier, now + _LOGIN_LIFETIME)
        return url

    async def finish_login(self, code: str, state: str) -> None:
        """Trade the code Google sent back for permission, and keep the refresh token."""
        login = self._logins.pop(state, None)
        if login is None or login[1] < datetime.now(UTC):
            raise BusinessRuleError("This login link is no longer valid. Start again from the connect address.")
        flow = self._flow(verifier=login[0])
        try:
            await asyncio.to_thread(flow.fetch_token, code=code)
        except Exception:
            logger.warning("Google did not accept the login", exc_info=True)
            raise BusinessRuleError("Google did not accept the login. Start again from the connect address.") from None
        granted = flow.credentials
        if not granted.refresh_token:
            raise BusinessRuleError(
                "Google did not give long-lasting access. Remove June from your Google account's third-party "
                "access, then connect again."
            )
        if not set(SCOPES) <= set(granted.scopes or []):
            raise BusinessRuleError("Calendar access was not allowed, so nothing was connected.")
        await self._credentials.save(
            GoogleCredential(encrypted_refresh_token=encrypt(granted.refresh_token), scopes=list(granted.scopes))
        )

    async def is_connected(self) -> bool:
        return await self._credentials.get() is not None

    async def credentials(self) -> Credentials:
        """Credentials for calling Google. Refreshed automatically when used."""
        if not self.configured:
            raise BusinessRuleError(NOT_SET_UP)
        saved = await self._credentials.get()
        if saved is None:
            raise BusinessRuleError(NOT_CONNECTED.format(url=connect_url()))
        return Credentials(
            token=None,
            refresh_token=decrypt(saved.encrypted_refresh_token),
            token_uri=_TOKEN_URI,
            client_id=config.GOOGLE_CLIENT_ID,
            client_secret=config.GOOGLE_CLIENT_SECRET,
            scopes=saved.scopes,
        )

    async def disconnect(self) -> None:
        """Forget the permission, and tell Google to cancel it too (best effort)."""
        saved = await self._credentials.get()
        if saved is None:
            return
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(_REVOKE_URI, data={"token": decrypt(saved.encrypted_refresh_token)})
        except Exception:
            logger.warning("Could not tell Google to cancel the access", exc_info=False)
        await self._credentials.delete()


google_auth_service = GoogleAuthService()
