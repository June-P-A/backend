from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from june_backend.models.finance import CategoryType
from june_backend.schemas.common import PatchModel, ResponseModel


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    category_type: CategoryType
    description: str | None = None


class CategoryUpdate(PatchModel):
    """A category's type is fixed because existing transactions depend on it."""

    nullable_fields = frozenset({"description"})

    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = None
    is_active: bool | None = None


class CategoryResponse(ResponseModel):
    id: UUID
    name: str
    category_type: CategoryType
    description: str | None
    is_active: bool
    created_at: datetime
