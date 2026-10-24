from datetime import datetime
from uuid import UUID

from pydantic import Field

from june_backend.schemas.common import OptionalText, PatchModel, RequestModel, ResponseModel

_LAST_FOUR = r"^\d{4}$"


class CardCreate(RequestModel):
    source_id: UUID
    card_name: str = Field(min_length=1, max_length=100)
    last_four_digits: str | None = Field(default=None, pattern=_LAST_FOUR)
    expiry_month: int | None = Field(default=None, ge=1, le=12)
    expiry_year: int | None = Field(default=None, ge=2000, le=2100)
    description: OptionalText = None


class CardUpdate(PatchModel):
    """A card cannot be moved to another money source."""

    nullable_fields = frozenset({"last_four_digits", "expiry_month", "expiry_year", "description"})

    card_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_four_digits: str | None = Field(default=None, pattern=_LAST_FOUR)
    expiry_month: int | None = Field(default=None, ge=1, le=12)
    expiry_year: int | None = Field(default=None, ge=2000, le=2100)
    description: OptionalText = None
    is_active: bool | None = None


class CardResponse(ResponseModel):
    id: UUID
    source_id: UUID
    card_name: str
    last_four_digits: str | None
    expiry_month: int | None
    expiry_year: int | None
    is_active: bool
    description: str | None
    created_at: datetime
