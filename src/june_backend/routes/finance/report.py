from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from june_backend.controllers.finance.report import (
    export_transactions_csv,
    get_category_totals,
    get_monthly_cashflow,
    get_transaction_summary,
)
from june_backend.schemas.finance import (
    CategoryBreakdownQuery,
    CategoryTotal,
    MonthlyCashflow,
    TransactionQuery,
    TransactionSummary,
)

# Shares the /transactions prefix; must be included before the transaction router so these
# fixed paths are not captured by `/transactions/{transaction_id}`.
router = APIRouter(prefix="/transactions", tags=["reports"])


@router.get("/summary", response_model=TransactionSummary)
async def summary(query: Annotated[TransactionQuery, Query()]) -> TransactionSummary:
    """Totals of completed transactions matching the same filters as the transaction list."""
    return await get_transaction_summary(query)


@router.get("/monthly", response_model=list[MonthlyCashflow])
async def monthly(months: Annotated[int, Query(ge=1, le=24)] = 6) -> list[MonthlyCashflow]:
    """Completed inflow and outflow for each of the last `months` calendar months (UTC)."""
    return await get_monthly_cashflow(months)


@router.get("/by-category", response_model=list[CategoryTotal])
async def by_category(query: Annotated[CategoryBreakdownQuery, Query()]) -> list[CategoryTotal]:
    """Completed totals per category, largest first."""
    return await get_category_totals(query)


@router.get("/export", response_class=StreamingResponse)
async def export(query: Annotated[TransactionQuery, Query()]) -> StreamingResponse:
    """Download matching transactions as CSV."""
    filename, rows = export_transactions_csv(query)
    return StreamingResponse(
        rows,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
