from collections import defaultdict
from decimal import Decimal
from uuid import UUID, uuid4

from pymongo.asynchronous.client_session import AsyncClientSession

from june_backend.db import transaction
from june_backend.exceptions import BusinessRuleError, NotFoundError
from june_backend.models.finance import TRANSFER_TYPES, CategoryType, MoneySource, Transaction, TransactionType
from june_backend.repositories.finance import (
    CategoryRepository,
    MoneySourceRepository,
    TransactionRepository,
)
from june_backend.schemas.finance import (
    TransactionCreate,
    TransactionFilters,
    TransactionUpdate,
    TransferCreate,
    TransferUpdate,
)
from june_backend.services.base import build, patched, require_usable

# Which category type each transaction type may use. Adjustments take no category.
_CATEGORY_FOR_TYPE = {
    TransactionType.INCOME: CategoryType.INCOME,
    TransactionType.EXPENSE: CategoryType.EXPENSE,
}
_USE_TRANSFER = "Moving money between your own sources is a transfer: use the transfer action"
_EDIT_AS_TRANSFER = "This is part of a transfer: edit the transfer, so both sides stay the same"
# The fields both legs of a transfer share.
_SHARED = ("amount", "title", "description", "status", "transaction_date")


class TransactionService:
    """Records transactions and keeps each money source's cached balance in step with them.

    Every write that touches a transaction and a balance runs inside one database transaction,
    so either both are saved or neither is.
    """

    def __init__(
        self,
        transactions: TransactionRepository | None = None,
        sources: MoneySourceRepository | None = None,
        categories: CategoryRepository | None = None,
    ) -> None:
        self._transactions = transactions or TransactionRepository()
        self._sources = sources or MoneySourceRepository()
        self._categories = categories or CategoryRepository()

    async def create(self, data: TransactionCreate) -> Transaction:
        if data.transaction_type in TRANSFER_TYPES:
            raise BusinessRuleError(_USE_TRANSFER, field="transaction_type")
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
            if previous.is_transfer:
                raise BusinessRuleError(_EDIT_AS_TRANSFER)
            if data.transaction_type in TRANSFER_TYPES:
                raise BusinessRuleError(_USE_TRANSFER, field="transaction_type")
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
        """Delete a transaction and undo its effect. Deleting one side of a transfer deletes the whole transfer."""
        async with transaction() as db_session:
            record = await self._transactions.get_or_raise(transaction_id, db_session)
            records = await self._legs(record.transfer_id, db_session) if record.is_transfer else [record]
            changes: defaultdict[UUID, Decimal] = defaultdict(Decimal)
            for item in records:
                await self._transactions.delete(item, db_session)
                changes[item.source_id] -= item.balance_effect
            await self._apply_balance_changes(changes, db_session)

    # --- transfers: two linked legs, always written, changed and deleted together ------------------------

    async def create_transfer(self, data: TransferCreate) -> list[Transaction]:
        """Move money from one source to another: the leg out, then the leg in, in one database transaction."""
        transfer_id = uuid4()
        fields = data.model_dump(include=set(_SHARED))
        legs = [
            self._leg(transfer_id, TransactionType.TRANSFER_OUT, data.from_source_id, data.to_source_id, fields),
            self._leg(transfer_id, TransactionType.TRANSFER_IN, data.to_source_id, data.from_source_id, fields),
        ]
        async with transaction() as db_session:
            await self._check_transfer(legs, None, db_session)
            changes: defaultdict[UUID, Decimal] = defaultdict(Decimal)
            for leg in legs:
                await self._transactions.add(leg, db_session)
                changes[leg.source_id] += leg.balance_effect
            await self._apply_balance_changes(changes, db_session)
        return legs

    async def get_transfer(self, transfer_id: UUID) -> list[Transaction]:
        return await self._legs(transfer_id, None)

    async def update_transfer(self, transfer_id: UUID, data: TransferUpdate) -> list[Transaction]:
        async with transaction() as db_session:
            previous = await self._legs(transfer_id, db_session)
            out, into = previous
            sent = data.model_dump(exclude_unset=True)
            from_id = sent.get("from_source_id", out.source_id)
            to_id = sent.get("to_source_id", into.source_id)
            if from_id == to_id:
                raise BusinessRuleError("A transfer needs two different money sources", field="to_source_id")
            fields = {name: sent.get(name, getattr(out, name)) for name in _SHARED}
            legs = [
                self._leg(transfer_id, TransactionType.TRANSFER_OUT, from_id, to_id, fields, keep=out),
                self._leg(transfer_id, TransactionType.TRANSFER_IN, to_id, from_id, fields, keep=into),
            ]
            await self._check_transfer(legs, previous, db_session)
            changes: defaultdict[UUID, Decimal] = defaultdict(Decimal)
            for old, new in zip(previous, legs, strict=True):
                await self._transactions.save(new, db_session)
                changes[old.source_id] -= old.balance_effect
                changes[new.source_id] += new.balance_effect
            await self._apply_balance_changes(changes, db_session)
        return legs

    async def delete_transfer(self, transfer_id: UUID) -> None:
        legs = await self._legs(transfer_id, None)
        await self.delete(legs[0].id)

    @staticmethod
    def _leg(
        transfer_id: UUID,
        kind: TransactionType,
        source_id: UUID,
        counterpart_id: UUID,
        fields: dict,
        keep: Transaction | None = None,
    ) -> Transaction:
        """One side of a transfer. When editing, `keep` is the stored leg, whose id and creation time stay."""
        base = keep.model_dump() if keep else {}
        return build(
            Transaction,
            {
                **base,
                **fields,
                "source_id": source_id,
                "counterpart_source_id": counterpart_id,
                "transfer_id": transfer_id,
                "transaction_type": kind,
                "category_id": None,
            },
        )

    async def _legs(self, transfer_id: UUID | None, db_session: AsyncClientSession | None) -> list[Transaction]:
        legs = await self._transactions.legs(transfer_id, db_session) if transfer_id else []
        if len(legs) != 2:
            raise NotFoundError(f"Transfer {transfer_id} not found")
        return legs

    async def _check_transfer(
        self, legs: list[Transaction], previous: list[Transaction] | None, db_session: AsyncClientSession
    ) -> None:
        """Both sources exist, new ones are active, and they hold the same currency."""
        sources: list[MoneySource] = []
        for index, (leg, field) in enumerate(zip(legs, ("from_source_id", "to_source_id"), strict=True)):
            source = await self._sources.get(leg.source_id, db_session)
            changed = previous is None or previous[index].source_id != leg.source_id
            sources.append(require_usable(source, "money source", field=field, must_be_active=changed))
        if sources[0].currency != sources[1].currency:
            raise BusinessRuleError(
                f"{sources[0].name} holds {sources[0].currency} and {sources[1].name} holds {sources[1].currency}; "
                "a transfer must be between sources of the same currency",
                field="to_source_id",
            )

    async def _apply_balance_changes(
        self, changes: dict[UUID, Decimal], db_session: AsyncClientSession
    ) -> None:
        for source_id, delta in changes.items():
            if delta:
                await self._sources.adjust_balance(source_id, delta, db_session)

    async def _check_references(
        self, record: Transaction, previous: Transaction | None, db_session: AsyncClientSession
    ) -> None:
        """Validate the source and category a transaction points at.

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

        if record.category_id is not None:
            expected_type = _CATEGORY_FOR_TYPE.get(record.transaction_type)
            if expected_type is None:
                raise BusinessRuleError(
                    f"{record.transaction_type.replace('_', ' ').capitalize()} transactions cannot have a category",
                    field="category_id",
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
