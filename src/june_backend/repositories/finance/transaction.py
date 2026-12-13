import re
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from beanie.odm.enums import SortDirection
from bson import Decimal128
from pymongo.asynchronous.client_session import AsyncClientSession

from june_backend.models.finance import INFLOW_TYPES, TRANSFER_TYPES, Transaction, TransactionStatus, TransactionType
from june_backend.repositories.base import BaseRepository
from june_backend.schemas.finance.transaction import TransactionFilters, TransactionQuery

# Newest first; `_id` makes pagination order deterministic when dates tie.
_NEWEST_FIRST: list[tuple[str, SortDirection]] = [
    ("transaction_date", SortDirection.DESCENDING),
    ("created_at", SortDirection.DESCENDING),
    ("_id", SortDirection.ASCENDING),
]
_IS_INFLOW = {"$in": ["$transaction_type", sorted(kind.value for kind in INFLOW_TYPES)]}
_SIGNED_AMOUNT = {"$cond": [_IS_INFLOW, "$amount", {"$multiply": ["$amount", -1]}]}
# Moves between the user's own sources are not income or spending, so overall figures leave them out.
_NOT_A_TRANSFER = {"transaction_type": {"$nin": sorted(kind.value for kind in TRANSFER_TYPES)}}


def _to_decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal128):
        return value.to_decimal()
    return Decimal(str(value or 0))


class TransactionRepository(BaseRepository[Transaction]):
    model = Transaction

    async def search(self, filters: TransactionFilters) -> tuple[list[Transaction], int]:
        """Return one page of matching transactions plus the total number of matches."""
        conditions = self._conditions(filters)
        total = await Transaction.find_many(*conditions).count()
        items = (
            await Transaction.find_many(*conditions)
            .sort(_NEWEST_FIRST)
            .skip(filters.offset)
            .limit(filters.limit)
            .to_list()
        )
        return items, total

    async def stream(self, query: TransactionQuery) -> AsyncIterator[Transaction]:
        """Yield every matching transaction, newest first, without loading them all at once."""
        async for record in Transaction.find_many(*self._conditions(query)).sort(_NEWEST_FIRST):
            yield record

    async def totals(self, query: TransactionQuery) -> dict[bool, tuple[Decimal, int]]:
        """Completed totals keyed by direction: True for inflow, False for outflow."""
        conditions = [*self._conditions(query), Transaction.status == TransactionStatus.COMPLETED]
        if query.source_id is None:  # for one source, a transfer is real money in or out of it
            conditions.append(_NOT_A_TRANSFER)
        pipeline = [
            {"$group": {"_id": _IS_INFLOW, "total": {"$sum": "$amount"}, "count": {"$sum": 1}}},
        ]
        rows = await Transaction.find_many(*conditions).aggregate(pipeline).to_list()
        return {bool(row["_id"]): (_to_decimal(row["total"]), row["count"]) for row in rows}

    async def monthly_totals(self, since: datetime) -> dict[str, tuple[Decimal, Decimal]]:
        """Completed inflow/outflow per calendar month (YYYY-MM, UTC) from `since` onwards."""
        pipeline = [
            {
                "$group": {
                    "_id": {"$dateToString": {"format": "%Y-%m", "date": "$transaction_date"}},
                    "inflow": {"$sum": {"$cond": [_IS_INFLOW, "$amount", 0]}},
                    "outflow": {"$sum": {"$cond": [_IS_INFLOW, 0, "$amount"]}},
                }
            },
        ]
        rows = (
            await Transaction.find_many(
                Transaction.status == TransactionStatus.COMPLETED,
                Transaction.transaction_date >= since,
                _NOT_A_TRANSFER,
            )
            .aggregate(pipeline)
            .to_list()
        )
        return {row["_id"]: (_to_decimal(row["inflow"]), _to_decimal(row["outflow"])) for row in rows}

    async def totals_by_category(
        self,
        transaction_type: TransactionType,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> list[tuple[UUID, Decimal, int]]:
        """Completed totals per category for one transaction type, largest first."""
        conditions: list[Any] = [
            Transaction.status == TransactionStatus.COMPLETED,
            Transaction.transaction_type == transaction_type,
            Transaction.category_id != None,  # noqa: E711 - Beanie builds `$ne: null` from this
        ]
        if date_from is not None:
            conditions.append(Transaction.transaction_date >= date_from)
        if date_to is not None:
            conditions.append(Transaction.transaction_date <= date_to)
        pipeline = [
            {"$group": {"_id": "$category_id", "total": {"$sum": "$amount"}, "count": {"$sum": 1}}},
            {"$sort": {"total": -1}},
        ]
        rows = await Transaction.find_many(*conditions).aggregate(pipeline).to_list()
        return [(row["_id"], _to_decimal(row["total"]), row["count"]) for row in rows]

    async def legs(self, transfer_id: UUID, db_session: AsyncClientSession | None = None) -> list[Transaction]:
        """Both legs of a transfer: the one out first, then the one in."""
        found = await Transaction.find_many(Transaction.transfer_id == transfer_id, session=db_session).to_list()
        return sorted(found, key=lambda leg: leg.transaction_type != TransactionType.TRANSFER_OUT)

    async def effect(
        self,
        source_id: UUID,
        *,
        older_than: Transaction | None = None,
        before: datetime | None = None,
        until: datetime | None = None,
        db_session: AsyncClientSession | None = None,
    ) -> Decimal:
        """How much the source's completed transactions changed its balance, all of them or only part.

        `older_than` counts what comes before a row in ledger order, the reverse of the list order
        (date, then created_at, then `_id`), so a statement page carries on exactly where the next one stops.
        `before` and `until` count what is dated before, or up to and including, a moment.
        """
        match: dict[str, Any] = {"source_id": source_id, "status": TransactionStatus.COMPLETED.value}
        if older_than is not None:
            when, made = older_than.transaction_date, older_than.created_at
            match["$or"] = [
                {"transaction_date": {"$lt": when}},
                {"transaction_date": when, "created_at": {"$lt": made}},
                # The list sorts ties by `_id` ascending, newest first; so in ledger order a larger `_id` is older.
                {"transaction_date": when, "created_at": made, "_id": {"$gt": older_than.id}},
            ]
        if before is not None:
            match.setdefault("transaction_date", {})["$lt"] = before
        if until is not None:
            match.setdefault("transaction_date", {})["$lte"] = until
        pipeline = [{"$match": match}, {"$group": {"_id": None, "total": {"$sum": _SIGNED_AMOUNT}}}]
        rows = await Transaction.get_pymongo_collection().aggregate(pipeline, session=db_session)
        rows = await rows.to_list()
        return _to_decimal(rows[0]["total"]) if rows else Decimal("0")

    @staticmethod
    def _conditions(query: TransactionQuery) -> list[Mapping[str, Any] | bool]:
        conditions: list[Any] = []
        if query.q:
            pattern = {"$regex": re.escape(query.q), "$options": "i"}
            conditions.append({"$or": [{"title": pattern}, {"description": pattern}]})
        if query.source_id is not None:
            conditions.append(Transaction.source_id == query.source_id)
        if query.category_id is not None:
            conditions.append(Transaction.category_id == query.category_id)
        if query.transaction_type is not None:
            conditions.append(Transaction.transaction_type == query.transaction_type)
        if query.status is not None:
            conditions.append(Transaction.status == query.status)
        if query.date_from is not None:
            conditions.append(Transaction.transaction_date >= query.date_from)
        if query.date_to is not None:
            conditions.append(Transaction.transaction_date <= query.date_to)
        return conditions
