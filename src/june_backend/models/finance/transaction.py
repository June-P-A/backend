from datetime import datetime
from decimal import Decimal
from uuid import UUID

from beanie import DecimalAnnotation
from pydantic import Field, model_validator
from pymongo import IndexModel

from june_backend.models.base import TimestampedDocument, utc_now
from june_backend.models.finance.enums import INFLOW_TYPES, TRANSFER_TYPES, TransactionStatus, TransactionType

_ADJUSTMENTS = {TransactionType.ADJUSTMENT_IN, TransactionType.ADJUSTMENT_OUT}


class Transaction(TimestampedDocument):
    """A financial event on a money source. `amount` is always positive; the type sets direction."""

    source_id: UUID
    category_id: UUID | None = None
    title: str = Field(min_length=1, max_length=150)
    description: str | None = None
    amount: DecimalAnnotation = Field(gt=0)
    transaction_type: TransactionType
    status: TransactionStatus = TransactionStatus.PENDING
    transaction_date: datetime = Field(default_factory=utc_now)
    # Set on both legs of a transfer: the id they share, and the source on the other side.
    transfer_id: UUID | None = None
    counterpart_source_id: UUID | None = None

    @model_validator(mode="after")
    def _adjustment_needs_reason(self) -> "Transaction":
        if self.transaction_type in _ADJUSTMENTS and not (self.description or "").strip():
            raise ValueError("adjustment transactions require a description explaining the reason")
        return self

    @model_validator(mode="after")
    def _transfer_legs_are_linked(self) -> "Transaction":
        is_transfer = self.transaction_type in TRANSFER_TYPES
        if is_transfer != (self.transfer_id is not None) or is_transfer != (self.counterpart_source_id is not None):
            raise ValueError("transfer transactions are made in pairs, with the transfer action")
        if is_transfer and self.category_id is not None:
            raise ValueError("transfers cannot have a category")
        return self

    @property
    def is_transfer(self) -> bool:
        return self.transfer_id is not None

    @property
    def signed_amount(self) -> Decimal:
        """The amount with its direction: positive for inflows, negative for outflows."""
        return self.amount if self.transaction_type in INFLOW_TYPES else -self.amount

    @property
    def balance_effect(self) -> Decimal:
        """Signed change this transaction makes to its source's balance (zero unless completed)."""
        return self.signed_amount if self.status == TransactionStatus.COMPLETED else Decimal("0")

    class Settings:
        name = "transactions"
        indexes = [
            IndexModel([("source_id", 1), ("transaction_date", -1)]),
            IndexModel([("category_id", 1)]),
            IndexModel([("transfer_id", 1)], sparse=True),
        ]
