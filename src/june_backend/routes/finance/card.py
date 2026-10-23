from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from june_backend.controllers.finance.card import (
    create_card,
    deactivate_card,
    get_card,
    list_cards,
    update_card,
)
from june_backend.schemas.finance import CardCreate, CardResponse, CardUpdate

router = APIRouter(prefix="/cards", tags=["cards"])


@router.post("", response_model=CardResponse, status_code=201)
async def create(data: CardCreate) -> CardResponse:
    return await create_card(data)


@router.get("", response_model=list[CardResponse])
async def list_all(
    source_id: Annotated[UUID | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
) -> list[CardResponse]:
    return await list_cards(source_id, is_active)


@router.get("/{card_id}", response_model=CardResponse)
async def get_one(card_id: UUID) -> CardResponse:
    return await get_card(card_id)


@router.patch("/{card_id}", response_model=CardResponse)
async def update(card_id: UUID, data: CardUpdate) -> CardResponse:
    return await update_card(card_id, data)


@router.delete("/{card_id}", status_code=204)
async def deactivate(card_id: UUID) -> None:
    """Soft delete: marks the card inactive; its history is kept."""
    await deactivate_card(card_id)
