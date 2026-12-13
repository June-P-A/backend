from uuid import UUID

from june_backend.models.finance import Transaction
from june_backend.schemas.common import Page
from june_backend.schemas.finance import (
    TransactionBalances,
    TransactionCreate,
    TransactionFilters,
    TransactionResponse,
    TransactionUpdate,
    TransferCreate,
    TransferResponse,
    TransferUpdate,
)
from june_backend.services.finance import money_source_service, transaction_service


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


def _transfer(legs: list[Transaction]) -> TransferResponse:
    out, into = legs
    return TransferResponse(
        transfer_id=out.transfer_id,
        from_source_id=out.source_id,
        to_source_id=into.source_id,
        amount=out.amount,
        title=out.title,
        description=out.description,
        status=out.status,
        transaction_date=out.transaction_date,
        legs=[TransactionResponse.model_validate(leg) for leg in legs],
    )


async def create_transfer(data: TransferCreate) -> TransferResponse:
    return _transfer(await transaction_service.create_transfer(data))


async def get_transfer(transfer_id: UUID) -> TransferResponse:
    return _transfer(await transaction_service.get_transfer(transfer_id))


async def update_transfer(transfer_id: UUID, data: TransferUpdate) -> TransferResponse:
    return _transfer(await transaction_service.update_transfer(transfer_id, data))


async def delete_transfer(transfer_id: UUID) -> None:
    await transaction_service.delete_transfer(transfer_id)


async def get_transaction_balances(transaction_id: UUID) -> TransactionBalances:
    return await money_source_service.balances_around(transaction_id)
