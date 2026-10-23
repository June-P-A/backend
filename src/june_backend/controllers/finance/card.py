from uuid import UUID

from june_backend.schemas.finance import CardCreate, CardResponse, CardUpdate
from june_backend.services.finance import card_service


async def create_card(data: CardCreate) -> CardResponse:
    return CardResponse.model_validate(await card_service.create(data))


async def list_cards(source_id: UUID | None, is_active: bool | None) -> list[CardResponse]:
    cards = await card_service.search(source_id, is_active)
    return [CardResponse.model_validate(card) for card in cards]


async def get_card(card_id: UUID) -> CardResponse:
    return CardResponse.model_validate(await card_service.get(card_id))


async def update_card(card_id: UUID, data: CardUpdate) -> CardResponse:
    return CardResponse.model_validate(await card_service.update(card_id, data))


async def deactivate_card(card_id: UUID) -> None:
    await card_service.deactivate(card_id)
