from uuid import UUID

from june_backend.exceptions import BusinessRuleError
from june_backend.models.finance import MoneySource, SourceType
from june_backend.repositories.finance import CardRepository, MoneySourceRepository
from june_backend.schemas.finance import MoneySourceCreate, MoneySourceUpdate
from june_backend.services.finance.base import build, patched


class MoneySourceService:
    def __init__(
        self,
        sources: MoneySourceRepository | None = None,
        cards: CardRepository | None = None,
    ) -> None:
        self._sources = sources or MoneySourceRepository()
        self._cards = cards or CardRepository()

    async def create(self, data: MoneySourceCreate) -> MoneySource:
        source = build(MoneySource, {**data.model_dump(), "current_balance": data.opening_balance})
        return await self._sources.add(source)

    async def search(self, is_active: bool | None = None) -> list[MoneySource]:
        return await self._sources.search(is_active)

    async def get(self, source_id: UUID) -> MoneySource:
        return await self._sources.get_or_raise(source_id)

    async def update(self, source_id: UUID, data: MoneySourceUpdate) -> MoneySource:
        current = await self._sources.get_or_raise(source_id)
        source = patched(current, data)
        becomes_cash = source.source_type == SourceType.CASH and current.source_type != SourceType.CASH
        if becomes_cash and await self._cards.count_active(source_id):
            raise BusinessRuleError(
                "Deactivate this source's cards before changing it to cash", field="source_type"
            )
        return await self._sources.update_details(source)

    async def deactivate(self, source_id: UUID) -> None:
        source = await self._sources.get_or_raise(source_id)
        if source.is_active:
            source.is_active = False
            await self._sources.update_details(source)
