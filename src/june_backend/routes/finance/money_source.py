from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from june_backend.controllers.finance.money_source import (
    create_money_source,
    deactivate_money_source,
    get_money_source,
    get_statement,
    list_money_sources,
    recalculate_balance,
    reveal_account_number,
    update_money_source,
)
from june_backend.schemas.finance import (
    AccountNumberResponse,
    MoneySourceCreate,
    MoneySourceResponse,
    MoneySourceUpdate,
    SourceStatement,
    StatementQuery,
)

router = APIRouter(prefix="/money-sources", tags=["money-sources"])


@router.post("", response_model=MoneySourceResponse, status_code=201)
async def create(data: MoneySourceCreate) -> MoneySourceResponse:
    return await create_money_source(data)


@router.get("", response_model=list[MoneySourceResponse])
async def list_all(is_active: Annotated[bool | None, Query()] = None) -> list[MoneySourceResponse]:
    return await list_money_sources(is_active)


@router.get("/{source_id}", response_model=MoneySourceResponse)
async def get_one(source_id: UUID) -> MoneySourceResponse:
    return await get_money_source(source_id)


@router.get("/{source_id}/account-number", response_model=AccountNumberResponse)
async def account_number(source_id: UUID) -> AccountNumberResponse:
    """The full account number. The only place it is ever returned; everything else shows "•••• 1234"."""
    return await reveal_account_number(source_id)


@router.get("/{source_id}/statement", response_model=SourceStatement)
async def statement(source_id: UUID, query: Annotated[StatementQuery, Query()]) -> SourceStatement:
    """The source's transactions, newest first, with its balance before and after each one."""
    return await get_statement(source_id, query)


@router.post("/{source_id}/recalculate-balance", response_model=MoneySourceResponse)
async def recalculate(source_id: UUID) -> MoneySourceResponse:
    """Repair the kept balance from the ledger, if it ever drifted."""
    return await recalculate_balance(source_id)


@router.patch("/{source_id}", response_model=MoneySourceResponse)
async def update(source_id: UUID, data: MoneySourceUpdate) -> MoneySourceResponse:
    return await update_money_source(source_id, data)


@router.delete("/{source_id}", status_code=204)
async def deactivate(source_id: UUID) -> None:
    """Soft delete: marks the money source inactive; its history is kept."""
    await deactivate_money_source(source_id)
