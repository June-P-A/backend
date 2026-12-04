from uuid import UUID

from june_backend.schemas.finance import (
    AccountNumberResponse,
    MoneySourceCreate,
    MoneySourceResponse,
    MoneySourceUpdate,
)
from june_backend.services.finance import money_source_service


async def create_money_source(data: MoneySourceCreate) -> MoneySourceResponse:
    return MoneySourceResponse.model_validate(await money_source_service.create(data))


async def list_money_sources(is_active: bool | None) -> list[MoneySourceResponse]:
    sources = await money_source_service.search(is_active)
    return [MoneySourceResponse.model_validate(source) for source in sources]


async def get_money_source(source_id: UUID) -> MoneySourceResponse:
    return MoneySourceResponse.model_validate(await money_source_service.get(source_id))


async def update_money_source(source_id: UUID, data: MoneySourceUpdate) -> MoneySourceResponse:
    return MoneySourceResponse.model_validate(await money_source_service.update(source_id, data))


async def deactivate_money_source(source_id: UUID) -> None:
    await money_source_service.deactivate(source_id)


async def reveal_account_number(source_id: UUID) -> AccountNumberResponse:
    """The full account number, for the user's own screen. Never give this to the AI."""
    return AccountNumberResponse(account_number=await money_source_service.account_number(source_id))
