from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from june_backend.controllers.finance.category import (
    create_category,
    deactivate_category,
    get_category,
    list_categories,
    update_category,
)
from june_backend.models.finance import CategoryType
from june_backend.schemas.finance import CategoryCreate, CategoryResponse, CategoryUpdate

router = APIRouter(prefix="/categories", tags=["categories"])


@router.post("", response_model=CategoryResponse, status_code=201)
async def create(data: CategoryCreate) -> CategoryResponse:
    return await create_category(data)


@router.get("", response_model=list[CategoryResponse])
async def list_all(
    category_type: Annotated[CategoryType | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
) -> list[CategoryResponse]:
    return await list_categories(category_type, is_active)


@router.get("/{category_id}", response_model=CategoryResponse)
async def get_one(category_id: UUID) -> CategoryResponse:
    return await get_category(category_id)


@router.patch("/{category_id}", response_model=CategoryResponse)
async def update(category_id: UUID, data: CategoryUpdate) -> CategoryResponse:
    return await update_category(category_id, data)


@router.delete("/{category_id}", status_code=204)
async def deactivate(category_id: UUID) -> None:
    """Soft delete: marks the category inactive; its history is kept."""
    await deactivate_category(category_id)
