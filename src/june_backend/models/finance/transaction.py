from datetime import datetime
from decimal import Decimal
from uuid import UUID

from beanie import DecimalAnnotation
from pydantic import Field, model_validator
from pymongo import IndexModel

from june_backend.models.finance.base import TimestampedDocument, utc_now
from june_backend.models.finance.enums import TransactionStatus, TransactionType

_ADJUSTMENTS = {TransactionType.ADJUSTMENT_IN, TransactionType.ADJUSTMENT_OUT}
_INFLOWS = {TransactionType.INCOME, TransactionType.ADJUSTMENT_IN}


class Transaction(TimestampedDocument):
    """A financial event on a money source. `amount` is always positive; the type sets direction."""

    source_id: UUID
    card_id: UUID | None = None
    category_id: UUID | None = None
    title: str = Field(min_length=1, max_length=150)
    description: str | None = None
    amount: DecimalAnnotation = Field(gt=0)
    transaction_type: TransactionType
    status: TransactionStatus = TransactionStatus.PENDING
    transaction_date: datetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def _adjustment_needs_reason(self) -> "Transaction":
        if self.transaction_type in _ADJUSTMENTS and not (self.description or "").strip():
            raise ValueError("adjustment transactions require a description explaining the reason")
        return self

    @property
    def balance_effect(self) -> Decimal:
        """Signed change this transaction makes to its source's balance (zero unless completed)."""
        if self.status != TransactionStatus.COMPLETED:
            return Decimal("0")
        return self.amount if self.transaction_type in _INFLOWS else -self.amount

    class Settings:
        name = "transactions"
        indexes = [
            IndexModel([("source_id", 1), ("transaction_date", -1)]),
            IndexModel([("category_id", 1)]),
            IndexModel([("card_id", 1)]),
        ]
