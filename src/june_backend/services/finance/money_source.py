from uuid import UUID

from june_backend.models.finance import MoneySource
from june_backend.repositories.finance import MoneySourceRepository
from june_backend.schemas.finance import MoneySourceCreate, MoneySourceUpdate
from june_backend.services.finance.base import build, patched


class MoneySourceService:
    def __init__(self, sources: MoneySourceRepository | None = None) -> None:
        self._sources = sources or MoneySourceRepository()

    async def create(self, data: MoneySourceCreate) -> MoneySource:
        source = build(MoneySource, {**data.model_dump(), "current_balance": data.opening_balance})
        return await self._sources.add(source)

    async def search(self, is_active: bool | None = None) -> list[MoneySource]:
        return await self._sources.search(is_active)

    async def get(self, source_id: UUID) -> MoneySource:
        return await self._sources.get_or_raise(source_id)

    async def update(self, source_id: UUID, data: MoneySourceUpdate) -> MoneySource:
        source = patched(await self._sources.get_or_raise(source_id), data)
        return await self._sources.update_details(source)

    async def deactivate(self, source_id: UUID) -> None:
        source = await self._sources.get_or_raise(source_id)
        if source.is_active:
            source.is_active = False
            await self._sources.update_details(source)
