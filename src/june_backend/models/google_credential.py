from datetime import datetime

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel

from june_backend.models.base import utc_now


class GoogleCredential(Document):
    """The permission the user gave June to use their Google Calendar. One person uses the app: one document."""

    id: str = "primary"
    encrypted_refresh_token: str  # encrypted with JUNE_TOKEN_KEY; access tokens are never kept
    scopes: list[str]
    connected_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "google_credentials"


class GoogleLogin(Document):
    """A login to Google that was started and not finished yet. Kept in the database, not in memory, because on a
    serverless deploy the callback usually reaches a different instance than the one that started the login."""

    id: str  # SHA-256 of the login's `state`, so the database never holds a value that finishes a login by itself
    code_verifier: str  # PKCE; useless without the code Google sends to the browser that started
    expires_at: datetime

    class Settings:
        name = "google_logins"
        # MongoDB deletes logins nobody finished once they expire.
        indexes = [IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0)]
