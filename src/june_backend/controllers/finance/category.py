from uuid import UUID

from june_backend.models.finance import CategoryType
from june_backend.schemas.finance import CategoryCreate, CategoryResponse, CategoryUpdate
from june_backend.services.finance import category_service


async def create_category(data: CategoryCreate) -> CategoryResponse:
    return CategoryResponse.model_validate(await category_service.create(data))


async def list_categories(category_type: CategoryType | None, is_active: bool | None) -> list[CategoryResponse]:
    categories = await category_service.search(category_type, is_active)
    return [CategoryResponse.model_validate(category) for category in categories]


async def get_category(category_id: UUID) -> CategoryResponse:
    return CategoryResponse.model_validate(await category_service.get(category_id))


async def update_category(category_id: UUID, data: CategoryUpdate) -> CategoryResponse:
    return CategoryResponse.model_validate(await category_service.update(category_id, data))


async def deactivate_category(category_id: UUID) -> None:
    await category_service.deactivate(category_id)
