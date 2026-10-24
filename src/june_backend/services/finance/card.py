from uuid import UUID

from june_backend.exceptions import BusinessRuleError
from june_backend.models.finance import Card, SourceType
from june_backend.repositories.finance import CardRepository, MoneySourceRepository
from june_backend.schemas.finance import CardCreate, CardUpdate
from june_backend.services.finance.base import build, patched, require_usable


class CardService:
    def __init__(
        self,
        cards: CardRepository | None = None,
        sources: MoneySourceRepository | None = None,
    ) -> None:
        self._cards = cards or CardRepository()
        self._sources = sources or MoneySourceRepository()

    async def create(self, data: CardCreate) -> Card:
        source = await self._sources.get(data.source_id)
        source = require_usable(source, "money source", field="source_id", must_be_active=True)
        if source.source_type == SourceType.CASH:
            raise BusinessRuleError("Cards can only be linked to bank or e-wallet sources", field="source_id")
        return await self._cards.add(build(Card, data.model_dump()))

    async def search(self, source_id: UUID | None = None, is_active: bool | None = None) -> list[Card]:
        return await self._cards.search(source_id, is_active)

    async def get(self, card_id: UUID) -> Card:
        return await self._cards.get_or_raise(card_id)

    async def update(self, card_id: UUID, data: CardUpdate) -> Card:
        card = patched(await self._cards.get_or_raise(card_id), data)
        return await self._cards.save(card)

    async def deactivate(self, card_id: UUID) -> None:
        card = await self._cards.get_or_raise(card_id)
        if card.is_active:
            card.is_active = False
            await self._cards.save(card)
