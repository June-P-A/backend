from uuid import UUID

from june_backend.models.finance import Card
from june_backend.repositories.finance.base import BaseRepository


class CardRepository(BaseRepository[Card]):
    model = Card

    async def search(self, source_id: UUID | None = None, is_active: bool | None = None) -> list[Card]:
        conditions = []
        if source_id is not None:
            conditions.append(Card.source_id == source_id)
        if is_active is not None:
            conditions.append(Card.is_active == is_active)
        return await Card.find_many(*conditions).sort("card_name").to_list()

    async def count_active(self, source_id: UUID) -> int:
        return await Card.find_many(Card.source_id == source_id, Card.is_active == True).count()  # noqa: E712
