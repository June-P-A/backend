from datetime import datetime

from beanie import Document
from pydantic import Field

from june_backend.models.base import utc_now


class GoogleCredential(Document):
    """The permission the user gave June to use their Google Calendar. One person uses the app: one document."""

    id: str = "primary"
    encrypted_refresh_token: str  # encrypted with JUNE_TOKEN_KEY; access tokens are never kept
    scopes: list[str]
    connected_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "google_credentials"
