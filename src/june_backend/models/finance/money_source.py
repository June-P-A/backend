from decimal import Decimal

from beanie import DecimalAnnotation
from pydantic import Field, field_validator

from june_backend.models.base import TimestampedDocument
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

    # Account details, for bank accounts and e-wallets.
    bank_name: str | None = Field(default=None, max_length=100)
    branch: str | None = Field(default=None, max_length=100)
    account_holder: str | None = Field(default=None, max_length=100)
    # The full number is Fernet-encrypted (see `june_backend.crypto`) and only decrypted to show it to the user.
    # The last four digits are kept apart so lists and the AI can tell accounts apart without it.
    encrypted_account_number: str | None = None
    account_last4: str | None = Field(default=None, pattern=r"^\d{4}$")

    @field_validator("currency")
    @classmethod
    def _upper_currency(cls, value: str) -> str:
        return value.upper()

    @property
    def has_account_number(self) -> bool:
        return self.encrypted_account_number is not None

    @property
    def account_number_masked(self) -> str | None:
        """E.g. "•••• 4821": all that is ever shown of the number outside the reveal endpoint."""
        return f"•••• {self.account_last4}" if self.account_last4 else None

    class Settings:
        name = "money_sources"
