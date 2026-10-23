from uuid import UUID

from beanie import Document
from pymongo.asynchronous.client_session import AsyncClientSession

from june_backend.exceptions import NotFoundError


class BaseRepository[T: Document]:
    """Generic persistence operations for one Beanie document type.

    Every method accepts an optional `db_session`; when given, the call joins that database
    transaction (see `june_backend.db.transaction`).
    """

    model: type[T]

    async def get(self, document_id: UUID, db_session: AsyncClientSession | None = None) -> T | None:
        return await self.model.get(document_id, session=db_session)

    async def get_or_raise(self, document_id: UUID, db_session: AsyncClientSession | None = None) -> T:
        document = await self.get(document_id, db_session)
        if document is None:
            raise NotFoundError(f"{self.model.__name__} {document_id} not found")
        return document

    async def add(self, document: T, db_session: AsyncClientSession | None = None) -> T:
        return await document.insert(session=db_session)

    async def save(self, document: T, db_session: AsyncClientSession | None = None) -> T:
        return await document.save(session=db_session)

    async def delete(self, document: T, db_session: AsyncClientSession | None = None) -> None:
        await document.delete(session=db_session)
