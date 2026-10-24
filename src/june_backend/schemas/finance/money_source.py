from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import Field

from june_backend.models.finance import SourceType
from june_backend.schemas.common import Money, OptionalText, PatchModel, RequestModel, ResponseModel


class MoneySourceCreate(RequestModel):
    name: str = Field(min_length=1, max_length=100)
    source_type: SourceType
    currency: str = Field(default="LKR", pattern=r"^[A-Za-z]{3}$")
    opening_balance: Money = Decimal("0.00")
    description: OptionalText = None
    is_active: bool = True


class MoneySourceUpdate(PatchModel):
    """Balances and currency are not editable; the balance only moves through transactions."""

    nullable_fields = frozenset({"description"})

    name: str | None = Field(default=None, min_length=1, max_length=100)
    source_type: SourceType | None = None
    description: OptionalText = None
    is_active: bool | None = None


class MoneySourceResponse(ResponseModel):
    id: UUID
    name: str
    source_type: SourceType
    currency: str
    opening_balance: Decimal
    current_balance: Decimal
    description: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
