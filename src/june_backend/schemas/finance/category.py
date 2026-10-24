from datetime import datetime
from uuid import UUID

from pydantic import Field

from june_backend.models.finance import CategoryType
from june_backend.schemas.common import OptionalText, PatchModel, RequestModel, ResponseModel


class CategoryCreate(RequestModel):
    name: str = Field(min_length=1, max_length=80)
    category_type: CategoryType
    description: OptionalText = None
    is_active: bool = True


class CategoryUpdate(PatchModel):
    """A category's type is fixed because existing transactions depend on it."""

    nullable_fields = frozenset({"description"})

    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: OptionalText = None
    is_active: bool | None = None


class CategoryResponse(ResponseModel):
    id: UUID
    name: str
    category_type: CategoryType
    description: str | None
    is_active: bool
    created_at: datetime
