from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastmcp import Context
from pydantic import Field

from june_backend.controllers.finance import money_source as controller
from june_backend.mcp_server.core.args import changes
from june_backend.mcp_server.core.confirm import confirm_destructive
from june_backend.mcp_server.core.toolkit import Toolkit
from june_backend.models.finance import SourceType
from june_backend.schemas.common import Money, OptionalText, UtcDateTime
from june_backend.schemas.finance import MoneySourceCreate, MoneySourceUpdate, StatementQuery
from june_backend.mcp_server.finance.views import MoneySourceView, StatementView, source_view

# Statements return small pages so a model isn't flooded; it can page with offset.
MAX_LINES = 25

SourceId = Annotated[UUID, Field(description="Id of the money source, from list_money_sources")]


def register(kit: Toolkit) -> None:
    @kit.read
    async def list_money_sources(is_active: bool | None = True) -> list[MoneySourceView]:
        """List money sources (bank accounts, e-wallets, cash) with their current balances, bank and branch.

        Account numbers are only shown masked ("•••• 1234"). Only active sources are returned unless
        is_active is false (inactive only) or null (all).
        """
        return [source_view(source) for source in await controller.list_money_sources(is_active)]

    @kit.read
    async def get_source_statement(
        source_id: SourceId,
        date_from: UtcDateTime | None = None,
        date_to: UtcDateTime | None = None,
        limit: Annotated[int, Field(ge=1, le=MAX_LINES, description=f"Rows to return, 1-{MAX_LINES}; default 10")] = 10,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> StatementView:
        """One money source's transactions, newest first, each with the balance before and after it, plus the
        balance at the start and end of the period. Use it for "what happened in my bank account" or "what was
        my cash balance after X"."""
        query = StatementQuery(date_from=date_from, date_to=date_to, limit=limit, offset=offset)
        return StatementView.model_validate(await controller.get_statement(source_id, query))

    @kit.write
    async def create_money_source(
        name: Annotated[str, Field(min_length=1, max_length=100)],
        source_type: SourceType,
        opening_balance: Money = Decimal("0.00"),
        currency: Annotated[str, Field(pattern=r"^[A-Za-z]{3}$", description="ISO currency code")] = "LKR",
        description: OptionalText = None,
    ) -> MoneySourceView:
        """Add a money source. Its balance starts at opening_balance and then changes only through transactions.

        Account details (bank, branch, account number) are entered by the user in the June app, not here.
        """
        data = MoneySourceCreate(
            name=name,
            source_type=source_type,
            opening_balance=opening_balance,
            currency=currency,
            description=description,
        )
        return source_view(await controller.create_money_source(data))

    @kit.write
    async def update_money_source(
        source_id: SourceId,
        name: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
        source_type: SourceType | None = None,
        description: OptionalText = None,
    ) -> MoneySourceView:
        """Change a money source's name, type or description. Balances change only through transactions."""
        data = MoneySourceUpdate(**changes(name=name, source_type=source_type, description=description))
        return source_view(await controller.update_money_source(source_id, data))

    @kit.destructive
    async def deactivate_money_source(source_id: SourceId, ctx: Context) -> dict[str, str]:
        """Deactivate a money source so it can't be used for new transactions. Asks the user to confirm."""
        source = await controller.get_money_source(source_id)
        await confirm_destructive(
            ctx, f"Deactivate the money source '{source.name}'? It can no longer be used for new transactions."
        )
        await controller.deactivate_money_source(source_id)
        return {"status": "deactivated", "id": str(source_id)}
