from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from pymongo.asynchronous.client_session import AsyncClientSession

from june_backend.db import transaction
from june_backend.exceptions import BusinessRuleError
from june_backend.models.finance import CategoryType, Transaction, TransactionType
from june_backend.repositories.finance import (
    CardRepository,
    CategoryRepository,
    MoneySourceRepository,
    TransactionRepository,
)
from june_backend.schemas.finance import TransactionCreate, TransactionFilters, TransactionUpdate
from june_backend.services.finance.base import build, patched, require_usable

# Which category type each transaction type may use. Adjustments take no category.
_CATEGORY_FOR_TYPE = {
    TransactionType.INCOME: CategoryType.INCOME,
    TransactionType.EXPENSE: CategoryType.EXPENSE,
}


class TransactionService:
    """Records transactions and keeps each money source's cached balance in step with them.

    Every write that touches a transaction and a balance runs inside one database transaction,
    so either both are saved or neither is.
    """

    def __init__(
        self,
        transactions: TransactionRepository | None = None,
        sources: MoneySourceRepository | None = None,
        cards: CardRepository | None = None,
        categories: CategoryRepository | None = None,
    ) -> None:
        self._transactions = transactions or TransactionRepository()
        self._sources = sources or MoneySourceRepository()
        self._cards = cards or CardRepository()
        self._categories = categories or CategoryRepository()

    async def create(self, data: TransactionCreate) -> Transaction:
        record = build(Transaction, data.model_dump())
        async with transaction() as db_session:
            await self._check_references(record, None, db_session)
            await self._transactions.add(record, db_session)
            await self._apply_balance_changes({record.source_id: record.balance_effect}, db_session)
        return record

    async def search(self, filters: TransactionFilters) -> tuple[list[Transaction], int]:
        return await self._transactions.search(filters)

    async def get(self, transaction_id: UUID) -> Transaction:
        return await self._transactions.get_or_raise(transaction_id)

    async def update(self, transaction_id: UUID, data: TransactionUpdate) -> Transaction:
        async with transaction() as db_session:
            previous = await self._transactions.get_or_raise(transaction_id, db_session)
            record = patched(previous, data)
            await self._check_references(record, previous, db_session)
            await self._transactions.save(record, db_session)

            # Undo the old effect and apply the new one; different sources are handled separately.
            changes: defaultdict[UUID, Decimal] = defaultdict(Decimal)
            changes[previous.source_id] -= previous.balance_effect
            changes[record.source_id] += record.balance_effect
            await self._apply_balance_changes(changes, db_session)
        return record

    async def delete(self, transaction_id: UUID) -> None:
        async with transaction() as db_session:
            record = await self._transactions.get_or_raise(transaction_id, db_session)
            await self._transactions.delete(record, db_session)
            await self._apply_balance_changes({record.source_id: -record.balance_effect}, db_session)

    async def _apply_balance_changes(
        self, changes: dict[UUID, Decimal], db_session: AsyncClientSession
    ) -> None:
        for source_id, delta in changes.items():
            if delta:
                await self._sources.adjust_balance(source_id, delta, db_session)

    async def _check_references(
        self, record: Transaction, previous: Transaction | None, db_session: AsyncClientSession
    ) -> None:
        """Validate the source, card and category a transaction points at.

        References must exist and agree with each other. They must also be active, but only when
        they are new or changed, so old transactions stay editable after something is deactivated.
        """
        source = await self._sources.get(record.source_id, db_session)
        require_usable(
            source,
            "money source",
            field="source_id",
            must_be_active=previous is None or previous.source_id != record.source_id,
        )

        if record.card_id is not None:
            card = await self._cards.get(record.card_id, db_session)
            card = require_usable(
                card,
                "card",
                field="card_id",
                must_be_active=previous is None or previous.card_id != record.card_id,
            )
            if card.source_id != record.source_id:
                raise BusinessRuleError(
                    "The card does not belong to the selected money source", field="card_id"
                )

        if record.category_id is not None:
            expected_type = _CATEGORY_FOR_TYPE.get(record.transaction_type)
            if expected_type is None:
                raise BusinessRuleError(
                    "Adjustment transactions cannot have a category", field="category_id"
                )
            category = await self._categories.get(record.category_id, db_session)
            category = require_usable(
                category,
                "category",
                field="category_id",
                must_be_active=previous is None or previous.category_id != record.category_id,
            )
            if category.category_type != expected_type:
                raise BusinessRuleError(
                    # Both category types start with a vowel, hence "an".
                    f"{record.transaction_type.capitalize()} transactions need an {expected_type} category",
                    field="category_id",
                )
