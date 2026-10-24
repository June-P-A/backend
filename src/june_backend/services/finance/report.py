import csv
import io
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from june_backend.models.finance import CategoryType, TransactionType
from june_backend.models.finance.base import utc_now
from june_backend.repositories.finance import (
    CardRepository,
    CategoryRepository,
    MoneySourceRepository,
    TransactionRepository,
)
from june_backend.schemas.finance import (
    CategoryBreakdownQuery,
    CategoryTotal,
    MonthlyCashflow,
    TransactionQuery,
    TransactionSummary,
)

_TYPE_FOR_CATEGORY = {
    CategoryType.INCOME: TransactionType.INCOME,
    CategoryType.EXPENSE: TransactionType.EXPENSE,
}
_CSV_HEADER = ["date", "title", "description", "source", "card", "category", "type", "status", "amount"]
# Spreadsheet apps run cells starting with these as formulas.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_cell(value: str | None) -> str:
    text = value or ""
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def _csv_line(cells: Iterable[Any]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerow(cells)
    return buffer.getvalue()


def _recent_months(count: int, now: datetime) -> list[datetime]:
    """The first instant (UTC) of the last `count` calendar months, oldest first, ending with now's."""
    months = []
    year, month = now.year, now.month
    for _ in range(count):
        months.append(datetime(year, month, 1, tzinfo=UTC))
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    return months[::-1]


class ReportService:
    """Read-only figures and exports built from transactions."""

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

    async def summary(self, query: TransactionQuery) -> TransactionSummary:
        totals = await self._transactions.totals(query)
        inflow, inflow_count = totals.get(True, (Decimal("0"), 0))
        outflow, outflow_count = totals.get(False, (Decimal("0"), 0))
        return TransactionSummary(
            inflow=inflow,
            outflow=outflow,
            net=inflow - outflow,
            inflow_count=inflow_count,
            outflow_count=outflow_count,
        )

    async def monthly(self, months: int) -> list[MonthlyCashflow]:
        starts = _recent_months(months, utc_now())
        totals = await self._transactions.monthly_totals(starts[0])
        zero = (Decimal("0"), Decimal("0"))
        rows = []
        for start in starts:
            label = f"{start:%Y-%m}"
            inflow, outflow = totals.get(label, zero)
            rows.append(MonthlyCashflow(month=label, inflow=inflow, outflow=outflow))
        return rows

    async def by_category(self, query: CategoryBreakdownQuery) -> list[CategoryTotal]:
        rows = await self._transactions.totals_by_category(
            _TYPE_FOR_CATEGORY[query.category_type], query.date_from, query.date_to
        )
        names = {category.id: category.name for category in await self._categories.search()}
        return [
            CategoryTotal(category_id=category_id, name=names.get(category_id, "Unknown"), total=total, count=count)
            for category_id, total, count in rows
        ]

    async def export_csv(self, query: TransactionQuery) -> AsyncIterator[str]:
        """Stream matching transactions as CSV rows, with ids resolved to readable names."""
        sources = {source.id: source.name for source in await self._sources.search()}
        cards = {card.id: card.card_name for card in await self._cards.search()}
        categories = {category.id: category.name for category in await self._categories.search()}

        yield _csv_line(_CSV_HEADER)
        async for record in self._transactions.stream(query):
            yield _csv_line(
                [
                    record.transaction_date.isoformat(),
                    _safe_cell(record.title),
                    _safe_cell(record.description),
                    _safe_cell(sources.get(record.source_id)),
                    _safe_cell(cards.get(record.card_id) if record.card_id else None),
                    _safe_cell(categories.get(record.category_id) if record.category_id else None),
                    record.transaction_type.value,
                    record.status.value,
                    f"{record.signed_amount:.2f}",
                ]
            )
