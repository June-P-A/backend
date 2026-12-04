import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, SecretStr

from june_backend.models.finance import SourceType
from june_backend.schemas.common import Money, OptionalText, PatchModel, RequestModel, ResponseModel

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
