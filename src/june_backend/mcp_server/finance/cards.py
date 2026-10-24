from typing import Annotated
from uuid import UUID

from fastmcp import Context
from pydantic import Field

from june_backend.controllers.finance import card as controller
from june_backend.mcp_server.core.args import changes
from june_backend.mcp_server.core.confirm import confirm_destructive
from june_backend.mcp_server.core.toolkit import Toolkit
from june_backend.schemas.common import OptionalText
from june_backend.schemas.finance import CardCreate, CardResponse, CardUpdate

CardId = Annotated[UUID, Field(description="Id of the card, from list_cards")]
LastFour = Annotated[str | None, Field(pattern=r"^\d{4}$", description="Last four digits of the card number")]
ExpiryMonth = Annotated[int | None, Field(ge=1, le=12)]
ExpiryYear = Annotated[int | None, Field(ge=2000, le=2100)]


def register(kit: Toolkit) -> None:
    @kit.read
    async def list_cards(
        source_id: Annotated[UUID | None, Field(description="Only cards of this money source")] = None,
        is_active: bool | None = True,
    ) -> list[CardResponse]:
        """List debit cards. Only active cards are returned unless is_active is false or null (all)."""
        return await controller.list_cards(source_id, is_active)

    @kit.write
    async def create_card(
        source_id: Annotated[UUID, Field(description="Bank or e-wallet money source the card spends from")],
        card_name: Annotated[str, Field(min_length=1, max_length=100)],
        last_four_digits: LastFour = None,
        expiry_month: ExpiryMonth = None,
        expiry_year: ExpiryYear = None,
        description: OptionalText = None,
    ) -> CardResponse:
        """Link a debit card to a bank or e-wallet money source. Cash sources can't have cards."""
        data = CardCreate(
            source_id=source_id,
            card_name=card_name,
            last_four_digits=last_four_digits,
            expiry_month=expiry_month,
            expiry_year=expiry_year,
            description=description,
        )
        return await controller.create_card(data)

    @kit.write
    async def update_card(
        card_id: CardId,
        card_name: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
        last_four_digits: LastFour = None,
        expiry_month: ExpiryMonth = None,
        expiry_year: ExpiryYear = None,
        description: OptionalText = None,
    ) -> CardResponse:
        """Change a card's details. A card can't be moved to another money source."""
        data = CardUpdate(
            **changes(
                card_name=card_name,
                last_four_digits=last_four_digits,
                expiry_month=expiry_month,
                expiry_year=expiry_year,
                description=description,
            )
        )
        return await controller.update_card(card_id, data)

    @kit.destructive
    async def deactivate_card(card_id: CardId, ctx: Context) -> dict[str, str]:
        """Deactivate a card so it can't be used for new transactions. Asks the user to confirm."""
        card = await controller.get_card(card_id)
        await confirm_destructive(
            ctx, f"Deactivate the card '{card.card_name}'? It can no longer be used for new transactions."
        )
        await controller.deactivate_card(card_id)
        return {"status": "deactivated", "id": str(card_id)}
