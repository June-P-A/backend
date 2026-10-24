from typing import Annotated
from uuid import UUID

from fastmcp import Context
from pydantic import Field

from june_backend.controllers.finance import transaction as controller
from june_backend.mcp_server.core.args import changes
from june_backend.mcp_server.core.confirm import confirm_destructive
from june_backend.mcp_server.core.toolkit import Toolkit
from june_backend.models.finance import TransactionStatus, TransactionType
from june_backend.schemas.common import BusinessDate, OptionalText, Page, PositiveMoney, UtcDateTime
from june_backend.schemas.finance import (
    TransactionCreate,
    TransactionFilters,
    TransactionResponse,
    TransactionUpdate,
)

TransactionId = Annotated[UUID, Field(description="Id of the transaction, from search_transactions")]
Title = Annotated[str, Field(min_length=1, max_length=150)]
SourceId = Annotated[UUID, Field(description="Id of the money source, from list_money_sources")]
CardId = Annotated[UUID, Field(description="Id of a card linked to the same money source, from list_cards")]
CategoryId = Annotated[
    UUID, Field(description="Id of a category whose type matches the transaction, from list_categories")
]

# Searches return small pages so a model isn't flooded; it can page with offset.
MAX_RESULTS = 25


def register(kit: Toolkit) -> None:
    @kit.read
    async def search_transactions(
        q: Annotated[str | None, Field(max_length=100, description="Text to look for in the title or description")] = None,
        source_id: UUID | None = None,
        card_id: UUID | None = None,
        category_id: UUID | None = None,
        transaction_type: TransactionType | None = None,
        status: TransactionStatus | None = None,
        date_from: UtcDateTime | None = None,
        date_to: UtcDateTime | None = None,
        limit: Annotated[int, Field(ge=1, le=MAX_RESULTS, description=f"Rows to return, 1-{MAX_RESULTS}; default 10")] = 10,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> Page[TransactionResponse]:
        """Search transactions, newest first. All filters are optional; use offset to read further pages.

        For "the last N transactions" use limit=N (at most 25); the newest come first."""
        filters = TransactionFilters(
            q=q,
            source_id=source_id,
            card_id=card_id,
            category_id=category_id,
            transaction_type=transaction_type,
            status=status,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            offset=offset,
        )
        return await controller.list_transactions(filters)

    @kit.read
    async def get_transaction(transaction_id: TransactionId) -> TransactionResponse:
        """Get one transaction by id."""
        return await controller.get_transaction(transaction_id)

    @kit.write
    async def record_transaction(
        source_id: SourceId,
        title: Title,
        amount: Annotated[PositiveMoney, Field(description="Always positive; transaction_type sets the direction")],
        transaction_type: TransactionType,
        status: TransactionStatus = TransactionStatus.COMPLETED,
        category_id: CategoryId | None = None,
        card_id: CardId | None = None,
        description: OptionalText = None,
        transaction_date: BusinessDate | None = None,
    ) -> TransactionResponse:
        """Record income, an expense or a balance adjustment.

        A completed transaction (the default) changes the money source's balance; a pending or cancelled one
        does not. Income and expense transactions need a category of the same type; adjustments take none.
        The transaction date defaults to now.
        """
        fields = {
            "source_id": source_id,
            "card_id": card_id,
            "category_id": category_id,
            "title": title,
            "description": description,
            "amount": amount,
            "transaction_type": transaction_type,
            "status": status,
        }
        if transaction_date is not None:
            fields["transaction_date"] = transaction_date
        data = TransactionCreate(**fields)
        return await controller.create_transaction(data)

    @kit.write
    async def update_transaction(
        transaction_id: TransactionId,
        source_id: SourceId | None = None,
        card_id: CardId | None = None,
        category_id: CategoryId | None = None,
        title: Annotated[str | None, Field(min_length=1, max_length=150)] = None,
        description: OptionalText = None,
        amount: PositiveMoney | None = None,
        transaction_type: TransactionType | None = None,
        status: TransactionStatus | None = None,
        transaction_date: BusinessDate | None = None,
    ) -> TransactionResponse:
        """Edit a transaction, including completing or cancelling it. Balances are corrected automatically."""
        data = TransactionUpdate(
            **changes(
                source_id=source_id,
                card_id=card_id,
                category_id=category_id,
                title=title,
                description=description,
                amount=amount,
                transaction_type=transaction_type,
                status=status,
                transaction_date=transaction_date,
            )
        )
        return await controller.update_transaction(transaction_id, data)

    @kit.destructive
    async def delete_transaction(transaction_id: TransactionId, ctx: Context) -> dict[str, str]:
        """Permanently delete a transaction; if it was completed, its effect on the balance is reverted.

        Asks the user to confirm.
        """
        record = await controller.get_transaction(transaction_id)
        await confirm_destructive(
            ctx,
            f"Permanently delete the {record.transaction_type} '{record.title}' of {record.amount} "
            f"dated {record.transaction_date:%Y-%m-%d}? This can't be undone.",
        )
        await controller.delete_transaction(transaction_id)
        return {"status": "deleted", "id": str(transaction_id)}
