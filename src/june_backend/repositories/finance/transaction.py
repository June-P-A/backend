from beanie.odm.enums import SortDirection

from june_backend.models.finance import Transaction
from june_backend.repositories.finance.base import BaseRepository
from june_backend.schemas.finance.transaction import TransactionFilters

# Newest first; `_id` makes pagination order deterministic when dates tie.
_NEWEST_FIRST: list[tuple[str, SortDirection]] = [
    ("transaction_date", SortDirection.DESCENDING),
    ("created_at", SortDirection.DESCENDING),
    ("_id", SortDirection.ASCENDING),
]


class TransactionRepository(BaseRepository[Transaction]):
    model = Transaction

    async def search(self, filters: TransactionFilters) -> tuple[list[Transaction], int]:
        """Return one page of matching transactions plus the total number of matches."""
        conditions = []
        if filters.source_id is not None:
            conditions.append(Transaction.source_id == filters.source_id)
        if filters.card_id is not None:
            conditions.append(Transaction.card_id == filters.card_id)
        if filters.category_id is not None:
            conditions.append(Transaction.category_id == filters.category_id)
        if filters.transaction_type is not None:
            conditions.append(Transaction.transaction_type == filters.transaction_type)
        if filters.status is not None:
            conditions.append(Transaction.status == filters.status)
        if filters.date_from is not None:
            conditions.append(Transaction.transaction_date >= filters.date_from)
        if filters.date_to is not None:
            conditions.append(Transaction.transaction_date <= filters.date_to)

        total = await Transaction.find_many(*conditions).count()
        items = (
            await Transaction.find_many(*conditions)
            .sort(_NEWEST_FIRST)
            .skip(filters.offset)
            .limit(filters.limit)
            .to_list()
        )
        return items, total
