from collections.abc import Iterator
from contextlib import contextmanager

from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.errors import DuplicateKeyError

from june_backend.exceptions import ConflictError
from june_backend.models.finance import Category, CategoryType
from june_backend.repositories.finance.base import BaseRepository


@contextmanager
def _unique_name_per_type() -> Iterator[None]:
    try:
        yield
    except DuplicateKeyError as exc:
        raise ConflictError("A category with this name and type already exists", field="name") from exc


class CategoryRepository(BaseRepository[Category]):
    model = Category

    async def search(
        self, category_type: CategoryType | None = None, is_active: bool | None = None
    ) -> list[Category]:
        conditions = []
        if category_type is not None:
            conditions.append(Category.category_type == category_type)
        if is_active is not None:
            conditions.append(Category.is_active == is_active)
        return await Category.find_many(*conditions).sort("name").to_list()

    async def add(self, document: Category, db_session: AsyncClientSession | None = None) -> Category:
        with _unique_name_per_type():
            return await super().add(document, db_session)

    async def save(self, document: Category, db_session: AsyncClientSession | None = None) -> Category:
        with _unique_name_per_type():
            return await super().save(document, db_session)
