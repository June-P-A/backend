from datetime import datetime
from decimal import Decimal
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from june_backend.models.finance import TransactionStatus, TransactionType
from june_backend.models.finance.base import utc_now
from june_backend.schemas.common import PatchModel, PositiveMoney, ResponseModel


class TransactionCreate(BaseModel):
    source_id: UUID
    card_id: UUID | None = None
    category_id: UUID | None = None
    title: str = Field(min_length=1, max_length=150)
    description: str | None = None
    amount: PositiveMoney
    transaction_type: TransactionType
    status: TransactionStatus = TransactionStatus.PENDING
    transaction_date: datetime = Field(default_factory=utc_now)


class TransactionUpdate(PatchModel):
    nullable_fields = frozenset({"card_id", "category_id", "description"})

    source_id: UUID | None = None
    card_id: UUID | None = None
    category_id: UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = None
    amount: PositiveMoney | None = None
    transaction_type: TransactionType | None = None
    status: TransactionStatus | None = None
    transaction_date: datetime | None = None


class TransactionFilters(BaseModel):
    """Query parameters for listing transactions."""

    model_config = ConfigDict(extra="forbid")

    source_id: UUID | None = None
    card_id: UUID | None = None
    category_id: UUID | None = None
    transaction_type: TransactionType | None = None
    status: TransactionStatus | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _date_range_is_ordered(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must not be after date_to")
        return self


class TransactionResponse(ResponseModel):
    id: UUID
    source_id: UUID
    card_id: UUID | None
    category_id: UUID | None
    title: str
    description: str | None
    amount: Decimal
    transaction_type: TransactionType
    status: TransactionStatus
    transaction_date: datetime
    created_at: datetime
    updated_at: datetime
