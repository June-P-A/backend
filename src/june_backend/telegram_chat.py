"""Find your Telegram chat id: `uv run python -m june_backend.telegram_chat`.

Send your bot any message first. Prints the chats that wrote to it; put the id in `.env` as TELEGRAM_CHAT_ID.
The bot token is never printed.
"""

import httpx

from june_backend import config


def main() -> None:
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env first (create a bot with @BotFather).")
    try:
        response = httpx.get(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/getUpdates", timeout=15)
    except httpx.HTTPError as exc:
        raise SystemExit(f"Could not reach Telegram ({type(exc).__name__}).") from None
    if response.is_error:
        raise SystemExit(f"Telegram refused the request ({response.status_code}); is the token right?")
    chats = {}
    for update in response.json().get("result", []):
        chat = (update.get("message") or update.get("my_chat_member") or {}).get("chat") or {}
        if chat.get("type") == "private":
            chats[chat["id"]] = chat.get("first_name") or chat.get("username") or "?"
    if not chats:
        raise SystemExit("No messages yet. Open your bot in Telegram, press Start, send it a message, and run this again.")
    for chat_id, name in chats.items():
        print(f"TELEGRAM_CHAT_ID={chat_id}    ({name})")


if __name__ == "__main__":
    main()
