import logging
from typing import Any
from uuid import UUID

from pydantic import SecretStr

from june_backend.crypto import decrypt, encrypt
from june_backend.exceptions import BusinessRuleError, NotFoundError
from june_backend.models.finance import MoneySource, SourceType
from june_backend.repositories.finance import MoneySourceRepository
from june_backend.schemas.finance import MoneySourceCreate, MoneySourceUpdate
from june_backend.services.base import build

logger = logging.getLogger(__name__)

_NO_NUMBER_FOR_CASH = "Cash has no account number"


def _number_fields(number: SecretStr | None) -> dict[str, Any]:
    """The stored form of an account number: encrypted, plus the last four digits on their own."""
    if number is None:
        return {"encrypted_account_number": None, "account_last4": None}
    digits = number.get_secret_value()
    return {"encrypted_account_number": encrypt(digits), "account_last4": digits[-4:]}


class MoneySourceService:
    def __init__(self, sources: MoneySourceRepository | None = None) -> None:
        self._sources = sources or MoneySourceRepository()

    async def create(self, data: MoneySourceCreate) -> MoneySource:
        if data.account_number is not None and data.source_type == SourceType.CASH:
            raise BusinessRuleError(_NO_NUMBER_FOR_CASH, field="account_number")
        fields = data.model_dump(exclude={"account_number"})
        source = build(
            MoneySource,
            {**fields, **_number_fields(data.account_number), "current_balance": data.opening_balance},
        )
        return await self._sources.add(source)

    async def search(self, is_active: bool | None = None) -> list[MoneySource]:
        return await self._sources.search(is_active)

    async def get(self, source_id: UUID) -> MoneySource:
        return await self._sources.get_or_raise(source_id)

    async def update(self, source_id: UUID, data: MoneySourceUpdate) -> MoneySource:
        current = await self._sources.get_or_raise(source_id)
        changes = data.model_dump(exclude_unset=True, exclude={"account_number"})
        if "account_number" in data.model_fields_set:
            changes.update(_number_fields(data.account_number))
        source = build(MoneySource, {**current.model_dump(), **changes})
        if source.source_type == SourceType.CASH and source.has_account_number:
            raise BusinessRuleError(_NO_NUMBER_FOR_CASH, field="account_number")
        return await self._sources.update_details(source)

    async def deactivate(self, source_id: UUID) -> None:
        source = await self._sources.get_or_raise(source_id)
        if source.is_active:
            source.is_active = False
            await self._sources.update_details(source)

    async def account_number(self, source_id: UUID) -> str:
        """The full number, to show the user. Logged without the number, so there is a record it was read."""
        source = await self._sources.get_or_raise(source_id)
        if source.encrypted_account_number is None:
            raise NotFoundError(f"{source.name} has no account number saved")
        logger.info("Account number of money source %s was revealed", source_id)
        return decrypt(source.encrypted_account_number)
