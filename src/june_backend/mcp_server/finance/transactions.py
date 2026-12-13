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
from june_backend.mcp_server.finance.views import TransactionView, TransferView, transaction_page, transaction_view
from june_backend.schemas.finance import TransactionCreate, TransactionFilters, TransactionUpdate, TransferCreate

TransactionId = Annotated[UUID, Field(description="Id of the transaction, from search_transactions")]
Title = Annotated[str, Field(min_length=1, max_length=150)]
SourceId = Annotated[UUID, Field(description="Id of the money source, from list_money_sources")]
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
        category_id: UUID | None = None,
        transaction_type: TransactionType | None = None,
        status: TransactionStatus | None = None,
        date_from: UtcDateTime | None = None,
        date_to: UtcDateTime | None = None,
        limit: Annotated[int, Field(ge=1, le=MAX_RESULTS, description=f"Rows to return, 1-{MAX_RESULTS}; default 10")] = 10,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> Page[TransactionView]:
        """Search transactions, newest first. All filters are optional; use offset to read further pages.

        For "the last N transactions" use limit=N (at most 25); the newest come first."""
        filters = TransactionFilters(
            q=q,
            source_id=source_id,
            category_id=category_id,
            transaction_type=transaction_type,
            status=status,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            offset=offset,
        )
        return transaction_page(await controller.list_transactions(filters))

    @kit.read
    async def get_transaction(transaction_id: TransactionId) -> TransactionView:
        """Get one transaction by id."""
        return transaction_view(await controller.get_transaction(transaction_id))

    @kit.write
    async def record_transaction(
        source_id: SourceId,
        title: Title,
        amount: Annotated[PositiveMoney, Field(description="Always positive; transaction_type sets the direction")],
        transaction_type: TransactionType,
        status: TransactionStatus = TransactionStatus.COMPLETED,
        category_id: CategoryId | None = None,
        description: OptionalText = None,
        transaction_date: BusinessDate | None = None,
    ) -> TransactionView:
        """Record income, an expense or a balance adjustment.

        A completed transaction (the default) changes the money source's balance; a pending or cancelled one
        does not. Income and expense transactions need a category of the same type; adjustments take none.
        The transaction date defaults to now.
        """
        fields = {
            "source_id": source_id,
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
        return transaction_view(await controller.create_transaction(data))

    @kit.write
    async def record_transfer(
        from_source_id: Annotated[UUID, Field(description="Id of the money source the money leaves, from list_money_sources")],
        to_source_id: Annotated[UUID, Field(description="Id of the money source the money goes into")],
        amount: PositiveMoney,
        title: Title = "Transfer",
        status: TransactionStatus = TransactionStatus.COMPLETED,
        description: OptionalText = None,
        transaction_date: BusinessDate | None = None,
    ) -> TransferView:
        """Move money between two of the user's own sources, e.g. a bank withdrawal into cash or a top-up of an
        e-wallet. Records both sides at once; it is not income or spending. Both sources need the same currency.
        Use this, not an expense plus an income, whenever money only moves between the user's own sources.
        """
        fields = {
            "from_source_id": from_source_id,
            "to_source_id": to_source_id,
            "amount": amount,
            "title": title,
            "status": status,
            "description": description,
        }
        if transaction_date is not None:
            fields["transaction_date"] = transaction_date
        return TransferView.model_validate(await controller.create_transfer(TransferCreate(**fields)))

    @kit.write
    async def update_transaction(
        transaction_id: TransactionId,
        source_id: SourceId | None = None,
        category_id: CategoryId | None = None,
        title: Annotated[str | None, Field(min_length=1, max_length=150)] = None,
        description: OptionalText = None,
        amount: PositiveMoney | None = None,
        transaction_type: TransactionType | None = None,
        status: TransactionStatus | None = None,
        transaction_date: BusinessDate | None = None,
    ) -> TransactionView:
        """Edit a transaction, including completing or cancelling it. Balances are corrected automatically.
        One side of a transfer can't be edited here; the user edits transfers in the June app."""
        data = TransactionUpdate(
            **changes(
                source_id=source_id,
                category_id=category_id,
                title=title,
                description=description,
                amount=amount,
                transaction_type=transaction_type,
                status=status,
                transaction_date=transaction_date,
            )
        )
        return transaction_view(await controller.update_transaction(transaction_id, data))

    @kit.destructive
    async def delete_transaction(transaction_id: TransactionId, ctx: Context) -> dict[str, str]:
        """Permanently delete a transaction; if it was completed, its effect on the balance is reverted.
        Deleting one side of a transfer deletes both sides.

        Asks the user to confirm.
        """
        record = await controller.get_transaction(transaction_id)
        what = "transfer (both sides)" if record.transfer_id else record.transaction_type
        await confirm_destructive(
            ctx,
            f"Permanently delete the {what} '{record.title}' of {record.amount} "
            f"dated {record.transaction_date:%Y-%m-%d}? This can't be undone.",
        )
        await controller.delete_transaction(transaction_id)
        return {"status": "deleted", "id": str(transaction_id)}
