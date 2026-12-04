"""Remove every saved debit card, now that June keeps no card details.

    uv run python -m june_backend.scripts.remove_cards                      # shows what would change
    uv run python -m june_backend.scripts.remove_cards --apply              # makes the change
    uv run python -m june_backend.scripts.remove_cards --apply --purge-chat-history

`--apply` drops the `cards` collection and removes `card_id` (and its index) from every transaction.
`--purge-chat-history` also deletes every saved conversation, since old chats may quote card digits. It asks you
to type DELETE first. Nothing else is touched.
"""

import argparse
import asyncio

from pymongo import AsyncMongoClient
from pymongo.errors import OperationFailure

from june_backend import config

CARDS = "cards"
TRANSACTIONS = "transactions"
CARD_INDEX = "card_id_1"
CHAT_COLLECTIONS = ("agent_checkpoints", "agent_checkpoint_writes")


async def run(apply: bool, purge_chat_history: bool) -> None:
    if not config.MONGODB_URI:
        raise SystemExit("MONGODB_URI is not set (see .env.example).")
    client = AsyncMongoClient(config.MONGODB_URI, uuidRepresentation="standard", tz_aware=True)
    try:
        db = client[config.MONGODB_DB]
        names = set(await db.list_collection_names())
        cards = await db[CARDS].count_documents({}) if CARDS in names else 0
        linked = await db[TRANSACTIONS].count_documents({"card_id": {"$exists": True}}) if TRANSACTIONS in names else 0
        indexes = (await db[TRANSACTIONS].index_information()) if TRANSACTIONS in names else {}
        chats = {name: await db[name].count_documents({}) for name in CHAT_COLLECTIONS if name in names}

        print(f"Cards saved:                     {cards}")
        print(f"Transactions with a card_id:     {linked}")
        print(f"card_id index on transactions:   {'yes' if CARD_INDEX in indexes else 'no'}")
        if purge_chat_history:
            for name, count in chats.items():
                print(f"Conversation records in {name}: {count}")

        if not apply:
            print("\nNothing changed. Run again with --apply to make these changes.")
            return

        if purge_chat_history and chats:
            answer = input("\nThis deletes ALL saved conversations (web and Telegram). Type DELETE to go on: ")
            if answer.strip() != "DELETE":
                raise SystemExit("Stopped; nothing was changed.")

        if CARDS in names:
            await db.drop_collection(CARDS)
        if linked:
            await db[TRANSACTIONS].update_many({"card_id": {"$exists": True}}, {"$unset": {"card_id": ""}})
        if CARD_INDEX in indexes:
            try:
                await db[TRANSACTIONS].drop_index(CARD_INDEX)
            except OperationFailure:
                pass  # already gone
        if purge_chat_history:
            for name in chats:
                await db.drop_collection(name)
        print("\nDone. Card details are gone" + (" and so are the saved conversations." if purge_chat_history else "."))
    finally:
        await client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="make the changes (without it, only show them)")
    parser.add_argument(
        "--purge-chat-history", action="store_true", help="also delete every saved conversation (asks first)"
    )
    args = parser.parse_args()
    asyncio.run(run(args.apply, args.purge_chat_history))


if __name__ == "__main__":
    main()
