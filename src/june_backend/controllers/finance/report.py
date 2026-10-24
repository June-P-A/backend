from collections.abc import AsyncIterator

from june_backend.models.finance.base import utc_now
from june_backend.schemas.finance import (
    CategoryBreakdownQuery,
    CategoryTotal,
    MonthlyCashflow,
    TransactionQuery,
    TransactionSummary,
)
from june_backend.services.finance import report_service


async def get_transaction_summary(query: TransactionQuery) -> TransactionSummary:
    return await report_service.summary(query)


async def get_monthly_cashflow(months: int) -> list[MonthlyCashflow]:
    return await report_service.monthly(months)


async def get_category_totals(query: CategoryBreakdownQuery) -> list[CategoryTotal]:
    return await report_service.by_category(query)


def export_transactions_csv(query: TransactionQuery) -> tuple[str, AsyncIterator[str]]:
    """The download filename and the CSV rows to stream."""
    return f"transactions-{utc_now():%Y%m%d}.csv", report_service.export_csv(query)
