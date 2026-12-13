from enum import StrEnum


class SourceType(StrEnum):
    BANK = "bank"
    CASH = "cash"
    EWALLET = "ewallet"


class CategoryType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"


class TransactionType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"
    ADJUSTMENT_IN = "adjustment_in"
    ADJUSTMENT_OUT = "adjustment_out"
    # The two legs of a move between the user's own sources: neither is income or spending.
    TRANSFER_IN = "transfer_in"
    TRANSFER_OUT = "transfer_out"


# Transaction types that add money to a source; every other type takes money out.
INFLOW_TYPES = frozenset({TransactionType.INCOME, TransactionType.ADJUSTMENT_IN, TransactionType.TRANSFER_IN})
TRANSFER_TYPES = frozenset({TransactionType.TRANSFER_IN, TransactionType.TRANSFER_OUT})


class TransactionStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
