"""What the finance tools give the AI: only the fields it needs.

Tool results are sent to the model, which may be a hosted provider. So these leave out what the AI has no use
for: timestamps, opening balances, the account holder's name and, above all, the full account number (only the
masked "•••• 1234" is here). The REST API keeps the full responses for the user's own screens.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from june_backend.models.finance import SourceType, TransactionStatus, TransactionType
from june_backend.schemas.common import Page
from june_backend.schemas.finance import MoneySourceResponse, TransactionResponse


class _View(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class MoneySourceView(_View):
    id: UUID
    name: str
    source_type: SourceType
    currency: str
    current_balance: Decimal
    description: str | None
    is_active: bool
    bank_name: str | None
    branch: str | None
    account_number_masked: str | None


class TransactionView(_View):
    id: UUID
    source_id: UUID
    category_id: UUID | None
    title: str
    description: str | None
    amount: Decimal
    transaction_type: TransactionType
    status: TransactionStatus
    transaction_date: datetime
    transfer_id: UUID | None = None
    counterpart_source_id: UUID | None = None


class StatementLineView(TransactionView):
    balance_before: Decimal
    balance_after: Decimal


class StatementView(_View):
    source_id: UUID
    name: str
    currency: str
    opening_balance: Decimal
    closing_balance: Decimal
    current_balance: Decimal
    balance_matches: bool
    page: Page[StatementLineView]


class TransferView(_View):
    transfer_id: UUID
    from_source_id: UUID
    to_source_id: UUID
    amount: Decimal
    title: str
    status: TransactionStatus
    transaction_date: datetime


def source_view(source: MoneySourceResponse) -> MoneySourceView:
    return MoneySourceView.model_validate(source)


def transaction_view(transaction: TransactionResponse) -> TransactionView:
    return TransactionView.model_validate(transaction)


def transaction_page(page: Page[TransactionResponse]) -> Page[TransactionView]:
    return Page[TransactionView](
        items=[transaction_view(item) for item in page.items], total=page.total, limit=page.limit, offset=page.offset
    )
