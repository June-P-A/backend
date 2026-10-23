from uuid import UUID

from june_backend.schemas.common import Page
from june_backend.schemas.finance import (
    TransactionCreate,
    TransactionFilters,
    TransactionResponse,
    TransactionUpdate,
)
from june_backend.services.finance import transaction_service


async def create_transaction(data: TransactionCreate) -> TransactionResponse:
    return TransactionResponse.model_validate(await transaction_service.create(data))


async def list_transactions(filters: TransactionFilters) -> Page[TransactionResponse]:
    records, total = await transaction_service.search(filters)
    return Page[TransactionResponse](
        items=[TransactionResponse.model_validate(record) for record in records],
        total=total,
        limit=filters.limit,
        offset=filters.offset,
    )


async def get_transaction(transaction_id: UUID) -> TransactionResponse:
    return TransactionResponse.model_validate(await transaction_service.get(transaction_id))


async def update_transaction(transaction_id: UUID, data: TransactionUpdate) -> TransactionResponse:
    return TransactionResponse.model_validate(await transaction_service.update(transaction_id, data))


async def delete_transaction(transaction_id: UUID) -> None:
    await transaction_service.delete(transaction_id)
