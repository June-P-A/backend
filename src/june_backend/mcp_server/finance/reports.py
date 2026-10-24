from typing import Annotated
from uuid import UUID

from pydantic import Field

from june_backend.controllers.finance import report as controller
from june_backend.mcp_server.core.toolkit import Toolkit
from june_backend.models.finance import CategoryType, TransactionStatus, TransactionType
from june_backend.schemas.common import UtcDateTime
from june_backend.schemas.finance import (
    CategoryBreakdownQuery,
    CategoryTotal,
    MonthlyCashflow,
    TransactionQuery,
    TransactionSummary,
)


def register(kit: Toolkit) -> None:
    @kit.read
    async def get_summary(
        q: Annotated[str | None, Field(max_length=100, description="Text to look for in the title or description")] = None,
        source_id: UUID | None = None,
        card_id: UUID | None = None,
        category_id: UUID | None = None,
        transaction_type: TransactionType | None = None,
        status: TransactionStatus | None = None,
        date_from: UtcDateTime | None = None,
        date_to: UtcDateTime | None = None,
    ) -> TransactionSummary:
        """Total inflow, outflow and net of completed transactions matching the filters."""
        query = TransactionQuery(
            q=q,
            source_id=source_id,
            card_id=card_id,
            category_id=category_id,
            transaction_type=transaction_type,
            status=status,
            date_from=date_from,
            date_to=date_to,
        )
        return await controller.get_transaction_summary(query)

    @kit.read
    async def get_monthly_cashflow(months: Annotated[int, Field(ge=1, le=24)] = 6) -> list[MonthlyCashflow]:
        """Completed inflow and outflow for each of the last `months` calendar months (UTC)."""
        return await controller.get_monthly_cashflow(months)

    @kit.read
    async def get_spending_by_category(
        category_type: CategoryType = CategoryType.EXPENSE,
        date_from: UtcDateTime | None = None,
        date_to: UtcDateTime | None = None,
    ) -> list[CategoryTotal]:
        """Completed totals per category, largest first. Use category_type=income for income sources."""
        query = CategoryBreakdownQuery(category_type=category_type, date_from=date_from, date_to=date_to)
        return await controller.get_category_totals(query)
