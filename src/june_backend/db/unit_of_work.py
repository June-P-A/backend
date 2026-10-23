from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pymongo.asynchronous.client_session import AsyncClientSession

from june_backend.db.connection import get_client


@asynccontextmanager
async def transaction() -> AsyncIterator[AsyncClientSession]:
    """Group several writes so they all commit, or all roll back if anything raises.

    The yielded `db_session` is a MongoDB transaction handle (not an auth session). Pass it as
    `db_session=` to every repository call that must belong to the same atomic unit.
    """
    async with get_client().start_session() as db_session:
        async with await db_session.start_transaction():
            yield db_session
