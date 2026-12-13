"""The finance queries against a real MongoDB: running balances, transfers in real transactions, and reports.

Skipped unless TEST_MONGODB_URI points at a MongoDB replica set (transactions need one), e.g. a local
`mongod --replSet rs0` or a free Atlas cluster. Each run uses a database of its own and drops it afterwards;
never point this at the database June really uses.
"""

import os
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from beanie import init_beanie
from pymongo import AsyncMongoClient

from june_backend.db import connection
from june_backend.exceptions import BusinessRuleError
from june_backend.models import DOCUMENT_MODELS
from june_backend.models.finance import MoneySource, SourceType, Transaction, TransactionStatus, TransactionType
from june_backend.repositories.finance import TransactionRepository
from june_backend.schemas.finance import (
    StatementQuery,
    TransactionCreate,
    TransactionQuery,
    TransactionUpdate,
    TransferCreate,
    TransferUpdate,
)
from june_backend.services.finance import MoneySourceService, ReportService, TransactionService

URI = os.getenv("TEST_MONGODB_URI")
pytestmark = pytest.mark.skipif(not URI, reason="set TEST_MONGODB_URI to a MongoDB replica set to run these")

COMPLETED, PENDING, CANCELLED = TransactionStatus.COMPLETED, TransactionStatus.PENDING, TransactionStatus.CANCELLED
INCOME, EXPENSE = TransactionType.INCOME, TransactionType.EXPENSE
T0 = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
async def database(monkeypatch):
    monkeypatch.undo()  # the shared conftest stubs out collections; these tests use real ones
    client = AsyncMongoClient(URI, uuidRepresentation="standard", tz_aware=True)
    name = f"june_test_{uuid4().hex[:12]}"
    await init_beanie(database=client[name], document_models=DOCUMENT_MODELS)
    monkeypatch.setattr(connection, "_client", client)
    yield
    await client.drop_database(name)
    await client.close()


async def source(name="Bank", opening="1000.00", currency="LKR"):
    found = MoneySource(
        name=name, source_type=SourceType.BANK, currency=currency, opening_balance=Decimal(opening), current_balance=Decimal(opening)
    )
    return await found.insert()


async def balance(of):
    return (await MoneySource.get(of.id)).current_balance


def replay(rows, opening):
    """The oracle: walk the rows from the oldest, in the order the list shows them reversed."""
    running, result = opening, {}
    for row in reversed(rows):
        result[row.id] = (running, running + row.balance_effect)
        running += row.balance_effect
    return result, running


async def check(statements, of):
    full = await statements.statement(of.id, StatementQuery(limit=200))
    expected, ledger = replay(full.page.items and [await Transaction.get(i.id) for i in full.page.items], of.opening_balance)
    for size in (1, 3, 4, 200):
        items, offset = [], 0
        while offset < full.page.total:
            items += (await statements.statement(of.id, StatementQuery(limit=size, offset=offset))).page.items
            offset += size
        assert [(i.balance_before, i.balance_after) for i in items] == [expected[i.id] for i in items]
    assert full.ledger_balance == ledger == await balance(of) and full.balance_matches
    # One transaction on its own, through the real `$or` query, shows what its statement row shows.
    for row_id, (before, after) in expected.items():
        mine = [s for s in (await statements.balances_around(row_id)).sides if s.source_id == of.id]
        assert [(s.balance_before, s.balance_after) for s in mine] == [(before, after)]


async def test_running_balances_match_a_replay_with_ties_and_back_dated_rows():
    service, statements = TransactionService(), MoneySourceService()
    bank = await source(opening="250.00")
    generator = random.Random(7)
    for _ in range(25):
        await service.create(
            TransactionCreate(
                source_id=bank.id,
                title="row",
                amount=Decimal(f"{generator.randint(1, 99999) / 100:.2f}"),
                transaction_type=generator.choice([INCOME, EXPENSE]),
                status=generator.choice([COMPLETED, COMPLETED, PENDING, CANCELLED]),
                transaction_date=T0 + timedelta(days=generator.randint(-3, 3)),  # many share a date
            )
        )
    made = datetime(2026, 11, 2, tzinfo=UTC)
    for amount in ("1.00", "2.00", "3.00"):  # same date and creation time: only `_id` orders them
        row = Transaction(source_id=bank.id, title="tie", amount=Decimal(amount), transaction_type=EXPENSE, status=COMPLETED, transaction_date=T0, created_at=made)
        await row.insert()
        await bank.set({MoneySource.current_balance: (await balance(bank)) - row.amount})
    await check(statements, bank)


async def test_signed_sums_are_exact_decimals():
    service, statements = TransactionService(), MoneySourceService()
    wallet = await source(opening="0.00")
    for amount, kind in (("0.10", INCOME), ("0.20", INCOME), ("0.05", EXPENSE)):
        await service.create(TransactionCreate(source_id=wallet.id, title="c", amount=Decimal(amount), transaction_type=kind, status=COMPLETED, transaction_date=T0))
    statement = await statements.statement(wallet.id, StatementQuery())
    assert statement.ledger_balance == Decimal("0.25") == await balance(wallet)


async def test_date_windows_and_edits_on_real_queries():
    service, statements = TransactionService(), MoneySourceService()
    bank, cash = await source(), await source("Cash", "0.00")
    rows = [
        await service.create(TransactionCreate(source_id=bank.id, title=str(d), amount=Decimal("10.00"), transaction_type=EXPENSE, status=COMPLETED, transaction_date=T0 + timedelta(days=d)))
        for d in range(8)
    ]
    window = await statements.statement(bank.id, StatementQuery(date_from=T0 + timedelta(days=2), date_to=T0 + timedelta(days=4)))
    assert (window.opening_balance, window.closing_balance) == (Decimal("980.00"), Decimal("950.00"))
    assert window.page.items[-1].balance_before == window.opening_balance

    await service.update(rows[1].id, TransactionUpdate(amount=Decimal("33.33"), transaction_date=T0 + timedelta(days=20)))
    await service.update(rows[2].id, TransactionUpdate(source_id=cash.id))
    await service.delete(rows[3].id)
    await check(statements, bank)
    await check(statements, cash)


async def test_transfers_are_atomic_and_left_out_of_overall_reports():
    service, statements, reports = TransactionService(), MoneySourceService(), ReportService()
    bank, cash, dollars = await source(), await source("Cash", "0.00"), await source("USD", "0.00", currency="USD")
    await service.create(TransactionCreate(source_id=bank.id, title="Pay", amount=Decimal("500.00"), transaction_type=INCOME, status=COMPLETED, transaction_date=T0))
    out, _ = await service.create_transfer(TransferCreate(from_source_id=bank.id, to_source_id=cash.id, amount=Decimal("200.00"), transaction_date=T0))

    with pytest.raises(BusinessRuleError):
        await service.create_transfer(TransferCreate(from_source_id=bank.id, to_source_id=dollars.id, amount=Decimal("1.00")))
    assert await Transaction.find_many(Transaction.source_id == dollars.id).count() == 0
    assert (await balance(bank), await balance(cash), await balance(dollars)) == (Decimal("1300.00"), Decimal("200.00"), Decimal("0.00"))

    overall = await reports.summary(TransactionQuery())
    assert (overall.inflow, overall.outflow) == (Decimal("500.00"), Decimal("0"))
    for_cash = await reports.summary(TransactionQuery(source_id=cash.id))
    assert for_cash.inflow == Decimal("200.00")
    months = await reports.monthly(1)
    assert all(m.inflow in (Decimal("0"), Decimal("500.00")) and m.outflow == Decimal("0") for m in months)

    await service.update_transfer(out.transfer_id, TransferUpdate(amount=Decimal("50.00"), status=PENDING))
    assert (await balance(bank), await balance(cash)) == (Decimal("1500.00"), Decimal("0.00"))
    await service.update_transfer(out.transfer_id, TransferUpdate(status=COMPLETED))
    legs = await TransactionRepository().legs(out.transfer_id)
    await service.delete(legs[1].id)
    assert await Transaction.find_many(Transaction.transfer_id == out.transfer_id).count() == 0
    assert (await balance(bank), await balance(cash)) == (Decimal("1500.00"), Decimal("0.00"))
    await check(statements, bank)


async def test_recalculating_repairs_a_drifted_balance():
    service, statements = TransactionService(), MoneySourceService()
    bank = await source()
    await service.create(TransactionCreate(source_id=bank.id, title="x", amount=Decimal("1.00"), transaction_type=EXPENSE, status=COMPLETED, transaction_date=T0))
    await bank.set({MoneySource.current_balance: Decimal("5.00")})
    assert not (await statements.statement(bank.id, StatementQuery())).balance_matches
    assert (await statements.recalculate_balance(bank.id)).current_balance == Decimal("999.00")
