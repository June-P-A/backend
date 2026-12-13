from decimal import Decimal
from uuid import UUID

from beanie.operators import Inc, Set
from pymongo.asynchronous.client_session import AsyncClientSession

from june_backend.exceptions import NotFoundError
from june_backend.models.finance import MoneySource
from june_backend.models.base import utc_now
from june_backend.repositories.base import BaseRepository


class MoneySourceRepository(BaseRepository[MoneySource]):
    model = MoneySource

    async def search(self, is_active: bool | None = None) -> list[MoneySource]:
        conditions = [] if is_active is None else [MoneySource.is_active == is_active]
        return await MoneySource.find_many(*conditions).sort("name").to_list()

    async def update_details(
        self, source: MoneySource, db_session: AsyncClientSession | None = None
    ) -> MoneySource:
        """Persist edits to the descriptive fields only.

        The balance is deliberately left out so a stale copy can never overwrite a concurrent
        `adjust_balance`. Returns the freshly stored document.
        """
        result = await MoneySource.find_one(MoneySource.id == source.id, session=db_session).update(
            Set(
                {
                    MoneySource.name: source.name,
                    MoneySource.source_type: source.source_type,
                    MoneySource.description: source.description,
                    MoneySource.is_active: source.is_active,
                    MoneySource.bank_name: source.bank_name,
                    MoneySource.branch: source.branch,
                    MoneySource.account_holder: source.account_holder,
                    MoneySource.encrypted_account_number: source.encrypted_account_number,
                    MoneySource.account_last4: source.account_last4,
                    MoneySource.updated_at: utc_now(),
                }
            )
        )
        if result is None or result.matched_count == 0:
            raise NotFoundError(f"MoneySource {source.id} not found")
        return await self.get_or_raise(source.id, db_session)

    async def adjust_balance(
        self, source_id: UUID, delta: Decimal, db_session: AsyncClientSession | None = None
    ) -> None:
        """Atomically add `delta` (may be negative) to the cached balance."""
        result = await MoneySource.find_one(MoneySource.id == source_id, session=db_session).update(
            Inc({MoneySource.current_balance: delta}),
            Set({MoneySource.updated_at: utc_now()}),
        )
        if result is None or result.matched_count == 0:
            raise NotFoundError(f"MoneySource {source_id} not found")

    async def set_balance(
        self, source_id: UUID, balance: Decimal, db_session: AsyncClientSession | None = None
    ) -> None:
        """Replace the cached balance; only to repair it from the ledger."""
        result = await MoneySource.find_one(MoneySource.id == source_id, session=db_session).update(
            Set({MoneySource.current_balance: balance, MoneySource.updated_at: utc_now()}),
        )
        if result is None or result.matched_count == 0:
            raise NotFoundError(f"MoneySource {source_id} not found")
