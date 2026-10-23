from decimal import Decimal

from beanie import DecimalAnnotation
from pydantic import Field, field_validator

from june_backend.models.finance.base import TimestampedDocument
from june_backend.models.finance.enums import SourceType


class MoneySource(TimestampedDocument):
    """Where money is stored: a bank account, physical cash or an e-wallet."""

    name: str = Field(min_length=1, max_length=100)
    source_type: SourceType
    currency: str = Field(default="LKR", min_length=3, max_length=3)
    opening_balance: DecimalAnnotation = Decimal("0.00")
    # Cached balance, only changed by completed transactions.
    current_balance: DecimalAnnotation = Decimal("0.00")
    description: str | None = None
    is_active: bool = True

    @field_validator("currency")
    @classmethod
    def _upper_currency(cls, value: str) -> str:
        return value.upper()

    class Settings:
        name = "money_sources"
