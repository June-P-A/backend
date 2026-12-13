import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, SecretStr

from june_backend.models.finance import SourceType
from june_backend.schemas.common import (
    DateRangeQuery,
    Money,
    OptionalText,
    Page,
    PatchModel,
    RequestModel,
    ResponseModel,
)
from june_backend.schemas.finance.transaction import TransactionResponse

_SEPARATORS = re.compile(r"[\s-]")


def _blank_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


def _account_digits(value: SecretStr) -> SecretStr:
    """Spaces and dashes are allowed when typing it; what is kept is 6 to 20 digits."""
    digits = _SEPARATORS.sub("", value.get_secret_value())
    if not digits.isdigit() or not 6 <= len(digits) <= 20:
        raise ValueError("An account number is 6 to 20 digits")
    return SecretStr(digits)


# A bank name, branch or holder; blank input is stored as null.
AccountText = Annotated[Annotated[str, Field(max_length=100)] | None, BeforeValidator(_blank_to_none)]
# Never logged or returned: `SecretStr` hides it in reprs and errors.
AccountNumber = Annotated[SecretStr, AfterValidator(_account_digits)]


class MoneySourceCreate(RequestModel):
    name: str = Field(min_length=1, max_length=100)
    source_type: SourceType
    currency: str = Field(default="LKR", pattern=r"^[A-Za-z]{3}$")
    opening_balance: Money = Decimal("0.00")
    description: OptionalText = None
    is_active: bool = True
    bank_name: AccountText = None
    branch: AccountText = None
    account_holder: AccountText = None
    account_number: AccountNumber | None = None


class MoneySourceUpdate(PatchModel):
    """Balances and currency are not editable; the balance only moves through transactions.

    `account_number: null` removes the saved number; leaving it out keeps it.
    """

    nullable_fields = frozenset({"description", "bank_name", "branch", "account_holder", "account_number"})

    name: str | None = Field(default=None, min_length=1, max_length=100)
    source_type: SourceType | None = None
    description: OptionalText = None
    is_active: bool | None = None
    bank_name: AccountText = None
    branch: AccountText = None
    account_holder: AccountText = None
    account_number: AccountNumber | None = None


class MoneySourceResponse(ResponseModel):
    """The full account number is never part of a response: only the masked form and whether one is saved."""

    id: UUID
    name: str
    source_type: SourceType
    currency: str
    opening_balance: Decimal
    current_balance: Decimal
    description: str | None
    is_active: bool
    bank_name: str | None
    branch: str | None
    account_holder: str | None
    account_number_masked: str | None
    has_account_number: bool
    created_at: datetime
    updated_at: datetime


class AccountNumberResponse(BaseModel):
    """Only from `GET /money-sources/{id}/account-number`, to show the number to the user."""

    account_number: str


class StatementQuery(DateRangeQuery):
    """One page of a money source's statement, newest first."""

    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class StatementEntry(TransactionResponse):
    """A transaction with the source's balance just before and just after it. Only completed transactions move
    the balance, so for pending and cancelled ones both are the same."""

    balance_before: Decimal
    balance_after: Decimal


class BalanceSide(BaseModel):
    """One money source's balance just before and just after a transaction."""

    source_id: UUID
    source_name: str
    currency: str
    balance_before: Decimal
    balance_after: Decimal


class TransactionBalances(BaseModel):
    """What a transaction did to its source's balance; a transfer has two sides, the one money left first."""

    transaction_id: UUID
    counts: bool = Field(description="Only completed transactions move a balance")
    sides: list[BalanceSide]


class SourceStatement(BaseModel):
    """A money source's transactions with running balances, worked out from its ledger when asked, so edits,
    deletions and back-dated entries are always reflected."""

    source_id: UUID
    name: str
    currency: str
    opening_balance: Decimal = Field(description="The balance at the start of the period (before date_from)")
    closing_balance: Decimal = Field(description="The balance at the end of the period (after date_to)")
    current_balance: Decimal = Field(description="The balance June keeps for the source")
    ledger_balance: Decimal = Field(description="The opening balance plus every completed transaction")
    balance_matches: bool = Field(description="False when the kept balance has drifted from the ledger")
    page: Page[StatementEntry]
