"""Running balances and transfers, tested hard.

The repositories are replaced by in-memory ones that follow the same rules as the MongoDB ones (list order, ledger
order, what counts towards a balance), and database transactions roll back on errors. Every statement is checked
against a brute-force replay of the whole ledger. `test_finance_mongo.py` checks the real queries against MongoDB.
"""

import copy
import random
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from june_backend.controllers.finance import transaction as transaction_controller
from june_backend.exceptions import BusinessRuleError, NotFoundError
from june_backend.mcp_server.finance import transactions as transaction_tools
from june_backend.models.finance import (
    INFLOW_TYPES,
    MoneySource,
    SourceType,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from june_backend.schemas.finance import (
    StatementQuery,
    TransactionCreate,
    TransactionUpdate,
    TransferCreate,
    TransferUpdate,
)
from june_backend.services.finance import money_source as money_source_module
from june_backend.services.finance import transaction as transaction_module
from june_backend.services.finance.money_source import MoneySourceService
from june_backend.services.finance.transaction import TransactionService

COMPLETED, PENDING, CANCELLED = TransactionStatus.COMPLETED, TransactionStatus.PENDING, TransactionStatus.CANCELLED
INCOME, EXPENSE = TransactionType.INCOME, TransactionType.EXPENSE
T0 = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)


# --- in-memory repositories --------------------------------------------------------------------------------


class Ledger:
    """All the data, so a database transaction can snapshot it and roll it back."""

    def __init__(self):
        self.sources: dict[UUID, MoneySource] = {}
        self.rows: dict[UUID, Transaction] = {}


def list_order(rows):
    """The order lists are shown in: newest first; ties by creation time, newest first; then `_id` ascending."""
    by_id = sorted(rows, key=lambda r: r.id)
    by_created = sorted(by_id, key=lambda r: r.created_at, reverse=True)
    return sorted(by_created, key=lambda r: r.transaction_date, reverse=True)


class FakeSources:
    def __init__(self, ledger):
        self.ledger = ledger

    async def get(self, source_id, db_session=None):
        return self.ledger.sources.get(source_id)

    async def get_or_raise(self, source_id, db_session=None):
        if source_id not in self.ledger.sources:
            raise NotFoundError(f"MoneySource {source_id} not found")
        return self.ledger.sources[source_id]

    async def adjust_balance(self, source_id, delta, db_session=None):
        source = await self.get_or_raise(source_id)
        source.current_balance += delta

    async def set_balance(self, source_id, balance, db_session=None):
        (await self.get_or_raise(source_id)).current_balance = balance


class FakeTransactions:
    def __init__(self, ledger):
        self.ledger = ledger

    async def add(self, record, db_session=None):
        self.ledger.rows[record.id] = record
        return record

    async def save(self, record, db_session=None):
        self.ledger.rows[record.id] = record
        return record

    async def delete(self, record, db_session=None):
        del self.ledger.rows[record.id]

    async def get_or_raise(self, transaction_id, db_session=None):
        if transaction_id not in self.ledger.rows:
            raise NotFoundError(f"Transaction {transaction_id} not found")
        return self.ledger.rows[transaction_id]

    async def legs(self, transfer_id, db_session=None):
        found = [r for r in self.ledger.rows.values() if r.transfer_id == transfer_id]
        return sorted(found, key=lambda leg: leg.transaction_type != TransactionType.TRANSFER_OUT)

    def _of(self, source_id, date_from=None, date_to=None):
        rows = [r for r in self.ledger.rows.values() if r.source_id == source_id]
        if date_from is not None:
            rows = [r for r in rows if r.transaction_date >= date_from]
        if date_to is not None:
            rows = [r for r in rows if r.transaction_date <= date_to]
        return list_order(rows)

    async def search(self, filters):
        rows = self._of(filters.source_id, filters.date_from, filters.date_to)
        return rows[filters.offset : filters.offset + filters.limit], len(rows)

    async def effect(self, source_id, *, older_than=None, before=None, until=None, db_session=None):
        rows = self._of(source_id)
        if older_than is not None:
            rows = rows[[r.id for r in rows].index(older_than.id) + 1 :]  # what the list shows after it
        if before is not None:
            rows = [r for r in rows if r.transaction_date < before]
        if until is not None:
            rows = [r for r in rows if r.transaction_date <= until]
        return sum((r.balance_effect for r in rows), Decimal("0"))


class FakeCategories:
    async def get(self, category_id, db_session=None):
        return None


@pytest.fixture
def ledger(monkeypatch):
    ledger = Ledger()

    @asynccontextmanager
    async def rolled_back_on_error():
        saved = copy.deepcopy((ledger.sources, ledger.rows))
        try:
            yield None
        except BaseException:
            ledger.sources, ledger.rows = saved
            raise

    monkeypatch.setattr(transaction_module, "transaction", rolled_back_on_error)
    monkeypatch.setattr(money_source_module, "transaction", rolled_back_on_error)
    return ledger


@pytest.fixture
def money(ledger, monkeypatch):
    transactions, sources = FakeTransactions(ledger), FakeSources(ledger)
    service = TransactionService(transactions, sources, FakeCategories())
    statements = MoneySourceService(sources, transactions)
    monkeypatch.setattr(transaction_controller, "transaction_service", service)
    return service, statements


def add_source(ledger, name="Bank", opening="1000.00", currency="LKR", active=True):
    source = MoneySource(
        name=name,
        source_type=SourceType.BANK,
        currency=currency,
        opening_balance=Decimal(opening),
        current_balance=Decimal(opening),
        is_active=active,
    )
    ledger.sources[source.id] = source
    return source


async def record(service, source, amount, kind=EXPENSE, status=COMPLETED, when=T0, title="Row"):
    extra = {"description": "fix"} if kind.value.startswith("adjustment") else {}
    data = TransactionCreate(
        source_id=source.id, title=title, amount=Decimal(amount), transaction_type=kind, status=status, transaction_date=when, **extra
    )
    return await service.create(data)


def balance(ledger, source):
    return ledger.sources[source.id].current_balance


# --- the oracle: replay the whole ledger ---------------------------------------------------------------


def replay(ledger, source_id):
    """Each row's balance before and after, by walking the source's ledger from the oldest row."""
    source = ledger.sources[source_id]
    rows = list(reversed(list_order([r for r in ledger.rows.values() if r.source_id == source_id])))
    running, result = source.opening_balance, {}
    for row in rows:
        effect = row.balance_effect
        result[row.id] = (running, running + effect)
        running += effect
    return result, running


async def whole_statement(statements, source_id, page_size, **dates):
    """Every page of a statement, joined."""
    items, offset = [], 0
    while True:
        statement = await statements.statement(source_id, StatementQuery(limit=page_size, offset=offset, **dates))
        items += statement.page.items
        offset += page_size
        if offset >= statement.page.total:
            return statement, items


async def assert_statement_is_right(ledger, statements, source):
    expected, ledger_balance = replay(ledger, source.id)
    for page_size in (1, 2, 3, 5, 7, 200):
        statement, items = await whole_statement(statements, source.id, page_size)
        assert [(i.balance_before, i.balance_after) for i in items] == [expected[i.id] for i in items]
        assert len(items) == len(expected)
        assert statement.ledger_balance == ledger_balance
    assert statement.balance_matches and balance(ledger, source) == ledger_balance
    for newer, older in zip(items, items[1:]):
        assert older.balance_after == newer.balance_before  # the chain has no gaps
    if items:
        assert items[0].balance_after == ledger_balance
        assert items[-1].balance_before == ledger.sources[source.id].opening_balance
    # One transaction on its own shows exactly what its statement row shows.
    for row_id, (before, after) in expected.items():
        sides = (await statements.balances_around(row_id)).sides
        mine = [side for side in sides if side.source_id == source.id]
        assert len(mine) == 1 and (mine[0].balance_before, mine[0].balance_after) == (before, after)


# --- running balances ----------------------------------------------------------------------------------


async def test_only_completed_rows_move_the_balance(ledger, money):
    service, statements = money
    bank = add_source(ledger)
    await record(service, bank, "100.00", EXPENSE, COMPLETED, T0)
    pending = await record(service, bank, "50.00", EXPENSE, PENDING, T0 + timedelta(hours=1))
    cancelled = await record(service, bank, "70.00", INCOME, CANCELLED, T0 + timedelta(hours=2))
    await record(service, bank, "25.50", INCOME, COMPLETED, T0 + timedelta(hours=3))

    statement = await statements.statement(bank.id, StatementQuery())
    rows = {item.id: (item.balance_before, item.balance_after) for item in statement.page.items}
    assert rows[pending.id] == (Decimal("900.00"), Decimal("900.00"))
    assert rows[cancelled.id] == (Decimal("900.00"), Decimal("900.00"))
    assert statement.page.items[0].balance_after == Decimal("925.50") == statement.current_balance
    await assert_statement_is_right(ledger, statements, bank)


async def test_a_back_dated_row_shifts_every_later_balance(ledger, money):
    service, statements = money
    bank = add_source(ledger)
    for day in range(5):
        await record(service, bank, "10.00", EXPENSE, when=T0 + timedelta(days=day))
    late = await record(service, bank, "500.00", INCOME, when=T0 - timedelta(days=30))

    statement = await statements.statement(bank.id, StatementQuery())
    assert statement.page.items[-1].id == late.id
    assert statement.page.items[-1].balance_after == Decimal("1500.00")
    assert [i.balance_after for i in statement.page.items[:-1]] == [Decimal(v) for v in ("1450", "1460", "1470", "1480", "1490")]
    await assert_statement_is_right(ledger, statements, bank)


async def test_rows_on_the_same_moment_chain_in_a_stable_order(ledger, money):
    service, statements = money
    bank = add_source(ledger)
    made = T0 + timedelta(minutes=5)
    for amount in ("1.00", "2.00", "3.00", "4.00", "5.00", "6.00"):
        row = Transaction(
            source_id=bank.id, title=amount, amount=Decimal(amount), transaction_type=EXPENSE, status=COMPLETED,
            transaction_date=T0, created_at=made,  # same date and same creation time: only `_id` tells them apart
        )
        ledger.rows[row.id] = row
        bank.current_balance -= row.amount
    await assert_statement_is_right(ledger, statements, bank)
    first = await statements.statement(bank.id, StatementQuery(limit=200))
    again = await statements.statement(bank.id, StatementQuery(limit=200))
    assert [i.id for i in first.page.items] == [i.id for i in again.page.items]


async def test_random_ledgers_match_a_full_replay_on_every_page_size(ledger, money):
    service, statements = money
    generator = random.Random(20261213)
    bank = add_source(ledger, opening="250.00")
    for _ in range(40):
        await record(
            service,
            bank,
            f"{generator.randint(1, 50000) / 100:.2f}",
            generator.choice([INCOME, EXPENSE, TransactionType.ADJUSTMENT_IN, TransactionType.ADJUSTMENT_OUT]),
            generator.choice([COMPLETED, COMPLETED, COMPLETED, PENDING, CANCELLED]),
            T0 + timedelta(hours=generator.randint(-500, 500)),
        )
    await assert_statement_is_right(ledger, statements, bank)


async def test_a_date_window_opens_and_closes_at_the_right_balances(ledger, money):
    service, statements = money
    bank = add_source(ledger)
    for day in range(10):
        await record(service, bank, "10.00", INCOME if day % 3 == 0 else EXPENSE, when=T0 + timedelta(days=day))
    date_from, date_to = T0 + timedelta(days=3), T0 + timedelta(days=6)

    statement, items = await whole_statement(statements, bank.id, 2, date_from=date_from, date_to=date_to)
    expected, _ = replay(ledger, bank.id)
    assert len(items) == 4 and all(date_from <= i.transaction_date <= date_to for i in items)
    assert statement.opening_balance == items[-1].balance_before == expected[items[-1].id][0]
    assert statement.closing_balance == items[0].balance_after == expected[items[0].id][1]

    empty = await statements.statement(bank.id, StatementQuery(date_from=T0 + timedelta(days=3, hours=1), date_to=T0 + timedelta(days=3, hours=2)))
    assert empty.page.items == [] and empty.opening_balance == empty.closing_balance


async def test_balances_can_go_negative_and_cents_add_up_exactly(ledger, money):
    service, statements = money
    wallet = add_source(ledger, opening="0.00")
    for amount in ("0.10", "0.20"):
        await record(service, wallet, amount, INCOME)
    await record(service, wallet, "1000.05", EXPENSE, when=T0 + timedelta(hours=1))
    statement = await statements.statement(wallet.id, StatementQuery())
    assert statement.ledger_balance == Decimal("-999.75") == balance(ledger, wallet)
    assert Decimal("0.30") in {i.balance_after for i in statement.page.items}
    await assert_statement_is_right(ledger, statements, wallet)


async def test_edits_to_old_rows_keep_every_balance_right(ledger, money):
    service, statements = money
    bank, cash = add_source(ledger), add_source(ledger, "Cash", "200.00")
    rows = [await record(service, bank, "40.00", EXPENSE, when=T0 + timedelta(days=d)) for d in range(6)]
    old = rows[1]

    await service.update(old.id, TransactionUpdate(amount=Decimal("75.25")))
    await assert_statement_is_right(ledger, statements, bank)
    for status in (PENDING, COMPLETED, CANCELLED, COMPLETED):
        await service.update(old.id, TransactionUpdate(status=status))
        await assert_statement_is_right(ledger, statements, bank)
    await service.update(old.id, TransactionUpdate(transaction_date=T0 + timedelta(days=10)))  # now the newest
    await assert_statement_is_right(ledger, statements, bank)
    await service.update(old.id, TransactionUpdate(source_id=cash.id))  # moved to another source
    await assert_statement_is_right(ledger, statements, bank)
    await assert_statement_is_right(ledger, statements, cash)
    assert balance(ledger, cash) == Decimal("124.75")


async def test_deleting_an_old_row_shifts_later_balances(ledger, money):
    service, statements = money
    bank = add_source(ledger)
    rows = [await record(service, bank, "30.00", EXPENSE, when=T0 + timedelta(days=d)) for d in range(4)]
    await service.delete(rows[0].id)
    statement = await statements.statement(bank.id, StatementQuery())
    assert [i.balance_after for i in statement.page.items] == [Decimal("910.00"), Decimal("940.00"), Decimal("970.00")]
    await assert_statement_is_right(ledger, statements, bank)


async def test_a_source_with_no_transactions(ledger, money):
    _, statements = money
    bank = add_source(ledger, opening="42.00")
    statement = await statements.statement(bank.id, StatementQuery(date_from=T0, date_to=T0 + timedelta(days=1)))
    assert statement.page.items == [] and statement.page.total == 0
    assert statement.opening_balance == statement.closing_balance == statement.ledger_balance == Decimal("42.00")
    assert statement.balance_matches


async def test_drift_is_found_and_recalculating_repairs_it(ledger, money):
    service, statements = money
    bank = add_source(ledger)
    await record(service, bank, "100.00", EXPENSE)
    bank.current_balance = Decimal("12345.00")  # changed by hand, behind June's back
    statement = await statements.statement(bank.id, StatementQuery())
    assert not statement.balance_matches and statement.ledger_balance == Decimal("900.00")

    repaired = await statements.recalculate_balance(bank.id)
    assert repaired.current_balance == Decimal("900.00")
    assert (await statements.statement(bank.id, StatementQuery())).balance_matches
    await statements.recalculate_balance(bank.id)  # agreeing balances: nothing changes
    assert balance(ledger, bank) == Decimal("900.00")


async def test_a_statement_for_a_missing_source_is_not_found(ledger, money):
    _, statements = money
    with pytest.raises(NotFoundError):
        await statements.statement(uuid4(), StatementQuery())


# --- transfers -----------------------------------------------------------------------------------------


async def test_one_transaction_shows_its_balances_and_a_transfer_shows_both_sides(ledger, money):
    service, statements = money
    bank, cash = add_source(ledger), add_source(ledger, "Cash", "40.00")
    lunch = await record(service, bank, "120.00", EXPENSE, when=T0)
    waiting = await record(service, bank, "30.00", EXPENSE, PENDING, when=T0 + timedelta(hours=1))
    out, into = await service.create_transfer(transfer(bank, cash, "200.00", title="Top-up"))

    lunch_balances = await statements.balances_around(lunch.id)
    assert lunch_balances.counts and [(s.source_name, s.balance_before, s.balance_after) for s in lunch_balances.sides] == [
        ("Bank", Decimal("1000.00"), Decimal("880.00"))
    ]
    pending = await statements.balances_around(waiting.id)
    # The transfer is dated T0, before the pending row, so it already counts there.
    assert not pending.counts and pending.sides[0].balance_before == pending.sides[0].balance_after == Decimal("680.00")

    # Either leg gives both sides, the one money left first, each with its own source's balances.
    for leg in (out, into):
        both = await statements.balances_around(leg.id)
        assert both.transaction_id == leg.id and both.counts
        assert [(s.source_name, s.balance_before, s.balance_after) for s in both.sides] == [
            ("Bank", Decimal("880.00"), Decimal("680.00")),
            ("Cash", Decimal("40.00"), Decimal("240.00")),
        ]
    await assert_statement_is_right(ledger, statements, bank)
    await assert_statement_is_right(ledger, statements, cash)


async def test_balances_for_a_missing_transaction_are_not_found(ledger, money):
    _, statements = money
    with pytest.raises(NotFoundError):
        await statements.balances_around(uuid4())


def transfer(source_from, source_to, amount="100.00", **fields):
    return TransferCreate(from_source_id=source_from.id, to_source_id=source_to.id, amount=Decimal(amount), transaction_date=T0, **fields)


async def test_a_transfer_moves_money_out_of_one_source_and_into_the_other(ledger, money):
    service, statements = money
    bank, cash = add_source(ledger), add_source(ledger, "Cash", "0.00")
    out, into = await service.create_transfer(transfer(bank, cash, "250.00"))

    assert (out.transaction_type, into.transaction_type) == (TransactionType.TRANSFER_OUT, TransactionType.TRANSFER_IN)
    assert out.transfer_id == into.transfer_id is not None
    assert (out.source_id, out.counterpart_source_id) == (bank.id, cash.id)
    assert (into.source_id, into.counterpart_source_id) == (cash.id, bank.id)
    assert (balance(ledger, bank), balance(ledger, cash)) == (Decimal("750.00"), Decimal("250.00"))
    assert TransactionType.TRANSFER_IN in INFLOW_TYPES and TransactionType.TRANSFER_OUT not in INFLOW_TYPES
    await assert_statement_is_right(ledger, statements, bank)
    await assert_statement_is_right(ledger, statements, cash)


@pytest.mark.parametrize("problem", ["missing", "inactive", "currency"])
async def test_a_refused_transfer_changes_nothing(ledger, money, problem):
    service, _ = money
    bank = add_source(ledger)
    other = add_source(ledger, "Other", "5.00", currency="USD" if problem == "currency" else "LKR", active=problem != "inactive")
    if problem == "missing":
        del ledger.sources[other.id]
    before = copy.deepcopy((ledger.sources, ledger.rows))

    with pytest.raises(BusinessRuleError):
        await service.create_transfer(transfer(bank, other))
    assert (ledger.sources, ledger.rows) == before


@pytest.mark.parametrize("amount", ["0", "-5.00", "1.001"])
def test_a_transfer_needs_a_positive_amount_in_cents(amount):
    a, b = uuid4(), uuid4()
    with pytest.raises(ValidationError):
        TransferCreate(from_source_id=a, to_source_id=b, amount=Decimal(amount))


def test_a_transfer_needs_two_different_sources():
    same = uuid4()
    with pytest.raises(ValidationError):
        TransferCreate(from_source_id=same, to_source_id=same, amount=Decimal("1.00"))


def test_a_transfer_leg_cannot_carry_a_category_or_stand_alone():
    with pytest.raises(ValidationError):
        Transaction(source_id=uuid4(), title="x", amount=Decimal("1"), transaction_type=TransactionType.TRANSFER_IN)
    with pytest.raises(ValidationError):
        Transaction(
            source_id=uuid4(), title="x", amount=Decimal("1"), transaction_type=TransactionType.TRANSFER_IN,
            transfer_id=uuid4(), counterpart_source_id=uuid4(), category_id=uuid4(),
        )


async def test_a_pending_transfer_moves_nothing_until_completed_and_both_sides_change_together(ledger, money):
    service, statements = money
    bank, cash = add_source(ledger), add_source(ledger, "Cash", "0.00")
    out, _ = await service.create_transfer(transfer(bank, cash, status=PENDING))
    assert (balance(ledger, bank), balance(ledger, cash)) == (Decimal("1000.00"), Decimal("0.00"))

    out, into = await service.update_transfer(out.transfer_id, TransferUpdate(status=COMPLETED))
    assert out.status == into.status == COMPLETED
    assert (balance(ledger, bank), balance(ledger, cash)) == (Decimal("900.00"), Decimal("100.00"))
    await service.update_transfer(out.transfer_id, TransferUpdate(status=CANCELLED))
    assert (balance(ledger, bank), balance(ledger, cash)) == (Decimal("1000.00"), Decimal("0.00"))


async def test_editing_a_transfer_moves_every_affected_balance(ledger, money):
    service, statements = money
    bank, cash, wallet = add_source(ledger), add_source(ledger, "Cash", "0.00"), add_source(ledger, "Wallet", "10.00")
    await record(service, bank, "5.00", EXPENSE, when=T0 + timedelta(days=2))
    out, into = await service.create_transfer(transfer(bank, cash))
    ids = (out.id, into.id)

    out, into = await service.update_transfer(
        out.transfer_id,
        TransferUpdate(amount=Decimal("60.00"), to_source_id=wallet.id, transaction_date=T0 + timedelta(days=5)),
    )
    assert (out.id, into.id) == ids  # the same two records, changed
    assert (balance(ledger, bank), balance(ledger, cash), balance(ledger, wallet)) == (
        Decimal("935.00"),
        Decimal("0.00"),
        Decimal("70.00"),
    )
    assert into.source_id == wallet.id and out.counterpart_source_id == wallet.id
    for source in (bank, cash, wallet):
        await assert_statement_is_right(ledger, statements, source)

    with pytest.raises(BusinessRuleError):  # edited into a transfer to itself
        await service.update_transfer(out.transfer_id, TransferUpdate(to_source_id=bank.id))
    assert balance(ledger, bank) == Decimal("935.00")


async def test_one_side_of_a_transfer_is_never_edited_alone_and_deleting_it_removes_both(ledger, money):
    service, statements = money
    bank, cash = add_source(ledger), add_source(ledger, "Cash", "0.00")
    out, into = await service.create_transfer(transfer(bank, cash))

    with pytest.raises(BusinessRuleError, match="edit the transfer"):
        await service.update(into.id, TransactionUpdate(amount=Decimal("1.00")))
    await service.delete(into.id)
    assert ledger.rows == {}
    assert (balance(ledger, bank), balance(ledger, cash)) == (Decimal("1000.00"), Decimal("0.00"))
    with pytest.raises(NotFoundError):
        await service.delete_transfer(out.transfer_id)


async def test_transfer_types_are_refused_outside_the_transfer_action(ledger, money):
    service, _ = money
    bank = add_source(ledger)
    with pytest.raises(BusinessRuleError, match="transfer"):
        await record(service, bank, "5.00", TransactionType.TRANSFER_OUT)
    row = await record(service, bank, "5.00", EXPENSE)
    with pytest.raises(BusinessRuleError, match="transfer"):
        await service.update(row.id, TransactionUpdate(transaction_type=TransactionType.TRANSFER_IN))
    assert balance(ledger, bank) == Decimal("995.00")


async def test_the_ai_records_a_transfer_through_the_controller(ledger, money):
    bank, cash = add_source(ledger), add_source(ledger, "Cash", "0.00")
    tools = {}

    class Kit:
        def _keep(self, tool):
            tools[tool.__name__] = tool
            return tool

        read = write = destructive = _keep

    transaction_tools.register(Kit())
    view = await tools["record_transfer"](from_source_id=bank.id, to_source_id=cash.id, amount=Decimal("40.00"))
    assert (view.from_source_id, view.to_source_id, view.amount) == (bank.id, cash.id, Decimal("40.00"))
    assert (balance(ledger, bank), balance(ledger, cash)) == (Decimal("960.00"), Decimal("40.00"))
    assert len(ledger.rows) == 2
