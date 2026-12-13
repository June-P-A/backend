from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from june_backend.controllers.finance.transaction import (
    create_transaction,
    create_transfer,
    delete_transaction,
    delete_transfer,
    get_transaction,
    get_transaction_balances,
    get_transfer,
    list_transactions,
    update_transaction,
    update_transfer,
)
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

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.post("", response_model=TransactionResponse, status_code=201)
async def create(data: TransactionCreate) -> TransactionResponse:
    """Record a transaction. If it is `completed`, the money source balance is updated atomically."""
    return await create_transaction(data)


@router.post("/transfers", response_model=TransferResponse, status_code=201)
async def create_transfer_route(data: TransferCreate) -> TransferResponse:
    """Move money between two of your own sources. Both sides are recorded together and are not counted
    as income or spending."""
    return await create_transfer(data)


@router.get("/transfers/{transfer_id}", response_model=TransferResponse)
async def get_transfer_route(transfer_id: UUID) -> TransferResponse:
    return await get_transfer(transfer_id)


@router.patch("/transfers/{transfer_id}", response_model=TransferResponse)
async def update_transfer_route(transfer_id: UUID, data: TransferUpdate) -> TransferResponse:
    """Edit a transfer; both sides and all affected balances change together."""
    return await update_transfer(transfer_id, data)


@router.delete("/transfers/{transfer_id}", status_code=204)
async def delete_transfer_route(transfer_id: UUID) -> None:
    """Hard delete both sides of a transfer, reverting their balance effects."""
    await delete_transfer(transfer_id)


@router.get("", response_model=Page[TransactionResponse])
async def list_all(filters: Annotated[TransactionFilters, Query()]) -> Page[TransactionResponse]:
    return await list_transactions(filters)


@router.get("/{transaction_id}", response_model=TransactionResponse)
async def get_one(transaction_id: UUID) -> TransactionResponse:
    return await get_transaction(transaction_id)


@router.get("/{transaction_id}/balances", response_model=TransactionBalances)
async def balances(transaction_id: UUID) -> TransactionBalances:
    """The source's balance just before and after this transaction; both sides for a transfer."""
    return await get_transaction_balances(transaction_id)


@router.patch("/{transaction_id}", response_model=TransactionResponse)
async def update(transaction_id: UUID, data: TransactionUpdate) -> TransactionResponse:
    """Edit a transaction (including completing or cancelling it); balances are corrected atomically."""
    return await update_transaction(transaction_id, data)


@router.delete("/{transaction_id}", status_code=204)
async def delete(transaction_id: UUID) -> None:
    """Hard delete; if the transaction was completed its balance effect is reverted."""
    await delete_transaction(transaction_id)
