from typing import Annotated
from uuid import UUID

from fastmcp import Context
from pydantic import Field

from june_backend.controllers.finance import category as controller
from june_backend.mcp_server.core.args import changes
from june_backend.mcp_server.core.confirm import confirm_destructive
from june_backend.mcp_server.core.toolkit import Toolkit
from june_backend.models.finance import CategoryType
from june_backend.schemas.common import OptionalText
from june_backend.schemas.finance import CategoryCreate, CategoryResponse, CategoryUpdate

CategoryId = Annotated[UUID, Field(description="Id of the category, from list_categories")]


def register(kit: Toolkit) -> None:
    @kit.read
    async def list_categories(
        category_type: CategoryType | None = None, is_active: bool | None = True
    ) -> list[CategoryResponse]:
        """List income and expense categories. Only active ones are returned unless is_active is false or null (all)."""
        return await controller.list_categories(category_type, is_active)

    @kit.write
    async def create_category(
        name: Annotated[str, Field(min_length=1, max_length=80)],
        category_type: CategoryType,
        description: OptionalText = None,
    ) -> CategoryResponse:
        """Add an income or expense category."""
        return await controller.create_category(
            CategoryCreate(name=name, category_type=category_type, description=description)
        )

    @kit.write
    async def update_category(
        category_id: CategoryId,
        name: Annotated[str | None, Field(min_length=1, max_length=80)] = None,
        description: OptionalText = None,
    ) -> CategoryResponse:
        """Rename a category or change its description. Its type is fixed."""
        data = CategoryUpdate(**changes(name=name, description=description))
        return await controller.update_category(category_id, data)

    @kit.destructive
    async def deactivate_category(category_id: CategoryId, ctx: Context) -> dict[str, str]:
        """Deactivate a category so it can't be used for new transactions. Asks the user to confirm."""
        category = await controller.get_category(category_id)
        await confirm_destructive(
            ctx, f"Deactivate the {category.category_type} category '{category.name}'? It can no longer be used for new transactions."
        )
        await controller.deactivate_category(category_id)
        return {"status": "deactivated", "id": str(category_id)}
