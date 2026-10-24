from typing import Self
from uuid import UUID

from pydantic import Field, model_validator
from pymongo import IndexModel

from june_backend.models.finance.base import FinanceDocument


class Card(FinanceDocument):
    """A debit card linked to a money source. Never store PIN, CVV or the full number."""

    source_id: UUID
    card_name: str = Field(min_length=1, max_length=100)
    last_four_digits: str | None = Field(default=None, pattern=r"^\d{4}$")
    expiry_month: int | None = Field(default=None, ge=1, le=12)
    expiry_year: int | None = Field(default=None, ge=2000, le=2100)
    is_active: bool = True
    description: str | None = None

    @model_validator(mode="after")
    def _expiry_is_complete(self) -> Self:
        if (self.expiry_month is None) != (self.expiry_year is None):
            raise ValueError("Expiry month and year must be given together")
        return self

    class Settings:
        name = "cards"
        indexes = [IndexModel([("source_id", 1)])]
