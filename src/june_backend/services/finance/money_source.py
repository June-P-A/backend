import logging
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import SecretStr

from june_backend.crypto import decrypt, encrypt
from june_backend.db import transaction
from june_backend.exceptions import BusinessRuleError, NotFoundError
from june_backend.models.finance import MoneySource, SourceType, Transaction, TransactionStatus
from june_backend.repositories.finance import MoneySourceRepository, TransactionRepository
from june_backend.schemas.common import Page
from june_backend.schemas.finance import (
    BalanceSide,
    MoneySourceCreate,
    MoneySourceUpdate,
    SourceStatement,
    StatementEntry,
    StatementQuery,
    TransactionBalances,
    TransactionFilters,
    TransactionResponse,
)
from june_backend.services.base import build

logger = logging.getLogger(__name__)

_NO_NUMBER_FOR_CASH = "Cash has no account number"


def _number_fields(number: SecretStr | None) -> dict[str, Any]:
    """The stored form of an account number: encrypted, plus the last four digits on their own."""
    if number is None:
        return {"encrypted_account_number": None, "account_last4": None}
    digits = number.get_secret_value()
    return {"encrypted_account_number": encrypt(digits), "account_last4": digits[-4:]}


class MoneySourceService:
    def __init__(
        self, sources: MoneySourceRepository | None = None, transactions: TransactionRepository | None = None
    ) -> None:
        self._sources = sources or MoneySourceRepository()
        self._transactions = transactions or TransactionRepository()

    async def create(self, data: MoneySourceCreate) -> MoneySource:
        if data.account_number is not None and data.source_type == SourceType.CASH:
            raise BusinessRuleError(_NO_NUMBER_FOR_CASH, field="account_number")
        fields = data.model_dump(exclude={"account_number"})
        source = build(
            MoneySource,
            {**fields, **_number_fields(data.account_number), "current_balance": data.opening_balance},
        )
        return await self._sources.add(source)

    async def search(self, is_active: bool | None = None) -> list[MoneySource]:
        return await self._sources.search(is_active)

    async def get(self, source_id: UUID) -> MoneySource:
        return await self._sources.get_or_raise(source_id)

    async def update(self, source_id: UUID, data: MoneySourceUpdate) -> MoneySource:
        current = await self._sources.get_or_raise(source_id)
        changes = data.model_dump(exclude_unset=True, exclude={"account_number"})
        if "account_number" in data.model_fields_set:
            changes.update(_number_fields(data.account_number))
        source = build(MoneySource, {**current.model_dump(), **changes})
        if source.source_type == SourceType.CASH and source.has_account_number:
            raise BusinessRuleError(_NO_NUMBER_FOR_CASH, field="account_number")
        return await self._sources.update_details(source)

    async def deactivate(self, source_id: UUID) -> None:
        source = await self._sources.get_or_raise(source_id)
        if source.is_active:
            source.is_active = False
            await self._sources.update_details(source)

    async def account_number(self, source_id: UUID) -> str:
        """The full number, to show the user. Logged without the number, so there is a record it was read."""
        source = await self._sources.get_or_raise(source_id)
        if source.encrypted_account_number is None:
            raise NotFoundError(f"{source.name} has no account number saved")
        logger.info("Account number of money source %s was revealed", source_id)
        return decrypt(source.encrypted_account_number)

    async def statement(self, source_id: UUID, query: StatementQuery) -> SourceStatement:
        """One page of the source's transactions, newest first, each with the balance before and after it.

        Worked out from the ledger every time (opening balance plus completed transactions, oldest first), so it
        is right after any edit, deletion or back-dated entry.
        """
        source = await self._sources.get_or_raise(source_id)
        filters = TransactionFilters(
            source_id=source_id, date_from=query.date_from, date_to=query.date_to, limit=query.limit, offset=query.offset
        )
        records, total = await self._transactions.search(filters)
        opening = source.opening_balance
        ledger = opening + await self._transactions.effect(source_id)
        period_opening = opening
        if query.date_from is not None:
            period_opening += await self._transactions.effect(source_id, before=query.date_from)
        period_closing = ledger
        if query.date_to is not None:
            period_closing = opening + await self._transactions.effect(source_id, until=query.date_to)

        entries: list[StatementEntry] = []
        if records:
            balance = opening + await self._transactions.effect(source_id, older_than=records[-1])
            for record in reversed(records):  # oldest on the page first
                before, balance = balance, balance + record.balance_effect
                entries.append(_entry(record, before, balance))
            entries.reverse()

        return SourceStatement(
            source_id=source.id,
            name=source.name,
            currency=source.currency,
            opening_balance=period_opening,
            closing_balance=period_closing,
            current_balance=source.current_balance,
            ledger_balance=ledger,
            balance_matches=ledger == source.current_balance,
            page=Page[StatementEntry](items=entries, total=total, limit=query.limit, offset=query.offset),
        )

    async def balances_around(self, transaction_id: UUID) -> TransactionBalances:
        """The source's balance just before and after one transaction, the same as its statement row shows.

        A transfer gives both sides, each with its own source's balances.
        """
        record = await self._transactions.get_or_raise(transaction_id)
        rows = await self._transactions.legs(record.transfer_id) if record.transfer_id else [record]
        sides = []
        for row in rows:
            source = await self._sources.get_or_raise(row.source_id)
            before = source.opening_balance + await self._transactions.effect(row.source_id, older_than=row)
            sides.append(
                BalanceSide(
                    source_id=source.id,
                    source_name=source.name,
                    currency=source.currency,
                    balance_before=before,
                    balance_after=before + row.balance_effect,
                )
            )
        return TransactionBalances(
            transaction_id=record.id, counts=record.status == TransactionStatus.COMPLETED, sides=sides
        )

    async def recalculate_balance(self, source_id: UUID) -> MoneySource:
        """Set the kept balance to what the ledger says. Repairs drift; changes nothing when they agree."""
        async with transaction() as db_session:
            source = await self._sources.get_or_raise(source_id, db_session)
            ledger = source.opening_balance + await self._transactions.effect(source_id, db_session=db_session)
            if ledger != source.current_balance:
                logger.warning(
                    "Balance of money source %s drifted from its ledger by %s; repaired",
                    source_id,
                    source.current_balance - ledger,
                )
                await self._sources.set_balance(source_id, ledger, db_session)
        return await self._sources.get_or_raise(source_id)


def _entry(record: Transaction, before: Decimal, after: Decimal) -> StatementEntry:
    fields = TransactionResponse.model_validate(record).model_dump()
    return StatementEntry(**fields, balance_before=before, balance_after=after)
