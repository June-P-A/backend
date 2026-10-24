from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field

from june_backend.models.finance import CategoryType, TransactionStatus, TransactionType
from june_backend.models.finance.base import utc_now
from june_backend.schemas.common import (
    BusinessDate,
    DateRangeQuery,
    OptionalText,
    PatchModel,
    PositiveMoney,
    RequestModel,
    ResponseModel,
)


class TransactionCreate(RequestModel):
    source_id: UUID
    card_id: UUID | None = None
    category_id: UUID | None = None
    title: str = Field(min_length=1, max_length=150)
    description: OptionalText = None
    amount: PositiveMoney
    transaction_type: TransactionType
    status: TransactionStatus = TransactionStatus.PENDING
    transaction_date: BusinessDate = Field(default_factory=utc_now)


class TransactionUpdate(PatchModel):
    nullable_fields = frozenset({"card_id", "category_id", "description"})

    source_id: UUID | None = None
    card_id: UUID | None = None
    category_id: UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=150)
    description: OptionalText = None
    amount: PositiveMoney | None = None
    transaction_type: TransactionType | None = None
    status: TransactionStatus | None = None
    transaction_date: BusinessDate | None = None


class TransactionQuery(DateRangeQuery):
    """Filters shared by the transaction list, summary and CSV export."""

    q: str | None = Field(default=None, max_length=100)
    source_id: UUID | None = None
    card_id: UUID | None = None
    category_id: UUID | None = None
    transaction_type: TransactionType | None = None
    status: TransactionStatus | None = None


class TransactionFilters(TransactionQuery):
    """Query parameters for listing transactions one page at a time."""

    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class CategoryBreakdownQuery(DateRangeQuery):
    category_type: CategoryType = CategoryType.EXPENSE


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


class TransactionSummary(BaseModel):
    """Totals of completed transactions. Inflow = income + adjustment_in; outflow = the rest."""

    inflow: Decimal
    outflow: Decimal
    net: Decimal
    inflow_count: int
    outflow_count: int


class MonthlyCashflow(BaseModel):
    month: str = Field(description="Calendar month as YYYY-MM (UTC)")
    inflow: Decimal
    outflow: Decimal


class CategoryTotal(BaseModel):
    category_id: UUID
    name: str
    total: Decimal
    count: int
