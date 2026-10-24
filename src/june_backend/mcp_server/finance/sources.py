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
from june_backend.schemas.common import Money, OptionalText
from june_backend.schemas.finance import MoneySourceCreate, MoneySourceResponse, MoneySourceUpdate

SourceId = Annotated[UUID, Field(description="Id of the money source, from list_money_sources")]


def register(kit: Toolkit) -> None:
    @kit.read
    async def list_money_sources(is_active: bool | None = True) -> list[MoneySourceResponse]:
        """List money sources (bank accounts, e-wallets, cash) with their current balances.

        Only active sources are returned unless is_active is false (inactive only) or null (all).
        """
        return await controller.list_money_sources(is_active)

    @kit.write
    async def create_money_source(
        name: Annotated[str, Field(min_length=1, max_length=100)],
        source_type: SourceType,
        opening_balance: Money = Decimal("0.00"),
        currency: Annotated[str, Field(pattern=r"^[A-Za-z]{3}$", description="ISO currency code")] = "LKR",
        description: OptionalText = None,
    ) -> MoneySourceResponse:
        """Add a money source. Its balance starts at opening_balance and then changes only through transactions."""
        data = MoneySourceCreate(
            name=name,
            source_type=source_type,
            opening_balance=opening_balance,
            currency=currency,
            description=description,
        )
        return await controller.create_money_source(data)

    @kit.write
    async def update_money_source(
        source_id: SourceId,
        name: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
        source_type: SourceType | None = None,
        description: OptionalText = None,
    ) -> MoneySourceResponse:
        """Change a money source's name, type or description. Balances change only through transactions."""
        data = MoneySourceUpdate(**changes(name=name, source_type=source_type, description=description))
        return await controller.update_money_source(source_id, data)

    @kit.destructive
    async def deactivate_money_source(source_id: SourceId, ctx: Context) -> dict[str, str]:
        """Deactivate a money source so it can't be used for new transactions. Asks the user to confirm."""
        source = await controller.get_money_source(source_id)
        await confirm_destructive(
            ctx, f"Deactivate the money source '{source.name}'? It can no longer be used for new transactions."
        )
        await controller.deactivate_money_source(source_id)
        return {"status": "deactivated", "id": str(source_id)}
