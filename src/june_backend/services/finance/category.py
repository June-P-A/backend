from uuid import UUID

from june_backend.models.finance import Category, CategoryType
from june_backend.repositories.finance import CategoryRepository
from june_backend.schemas.finance import CategoryCreate, CategoryUpdate
from june_backend.services.finance.base import build, patched


class CategoryService:
    def __init__(self, categories: CategoryRepository | None = None) -> None:
        self._categories = categories or CategoryRepository()

    async def create(self, data: CategoryCreate) -> Category:
        return await self._categories.add(build(Category, data.model_dump()))

    async def search(
        self, category_type: CategoryType | None = None, is_active: bool | None = None
    ) -> list[Category]:
        return await self._categories.search(category_type, is_active)

    async def get(self, category_id: UUID) -> Category:
        return await self._categories.get_or_raise(category_id)

    async def update(self, category_id: UUID, data: CategoryUpdate) -> Category:
        category = patched(await self._categories.get_or_raise(category_id), data)
        return await self._categories.save(category)

    async def deactivate(self, category_id: UUID) -> None:
        category = await self._categories.get_or_raise(category_id)
        if category.is_active:
            category.is_active = False
            await self._categories.save(category)
