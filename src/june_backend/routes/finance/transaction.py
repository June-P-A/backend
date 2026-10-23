from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from june_backend.controllers.finance.transaction import (
    create_transaction,
    delete_transaction,
    get_transaction,
    list_transactions,
    update_transaction,
)
from june_backend.schemas.common import Page
from june_backend.schemas.finance import (
    TransactionCreate,
    TransactionFilters,
    TransactionResponse,
    TransactionUpdate,
)

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.post("", response_model=TransactionResponse, status_code=201)
async def create(data: TransactionCreate) -> TransactionResponse:
    """Record a transaction. If it is `completed`, the money source balance is updated atomically."""
    return await create_transaction(data)


@router.get("", response_model=Page[TransactionResponse])
async def list_all(filters: Annotated[TransactionFilters, Query()]) -> Page[TransactionResponse]:
    return await list_transactions(filters)


@router.get("/{transaction_id}", response_model=TransactionResponse)
async def get_one(transaction_id: UUID) -> TransactionResponse:
    return await get_transaction(transaction_id)


@router.patch("/{transaction_id}", response_model=TransactionResponse)
async def update(transaction_id: UUID, data: TransactionUpdate) -> TransactionResponse:
    """Edit a transaction (including completing or cancelling it); balances are corrected atomically."""
    return await update_transaction(transaction_id, data)


@router.delete("/{transaction_id}", status_code=204)
async def delete(transaction_id: UUID) -> None:
    """Hard delete; if the transaction was completed its balance effect is reverted."""
    await delete_transaction(transaction_id)
