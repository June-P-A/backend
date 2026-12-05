"""Point your Telegram bot at the deployed backend, or back at polling.

    uv run python -m june_backend.scripts.telegram_webhook set https://<your-backend>.vercel.app
    uv run python -m june_backend.scripts.telegram_webhook delete

`set` makes Telegram post every message to <backend>/hooks/telegram with TELEGRAM_WEBHOOK_SECRET, which must be
the same here (.env) and on the backend. While a webhook is set, the app running on this computer hears nothing
from Telegram: `delete` switches back to polling.
"""

import argparse
import asyncio

from june_backend import config
from june_backend.services.telegram import telegram_service


async def run(action: str, backend: str | None) -> None:
    if not telegram_service.configured:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env first.")
    if action == "delete":
        await telegram_service.delete_webhook()
        print("Webhook removed: the app polls Telegram again.")
        return
    if not backend or not backend.startswith("https://"):
        raise SystemExit("Give the backend's https address, e.g. https://my-backend.vercel.app")
    if not config.TELEGRAM_WEBHOOK_SECRET:
        raise SystemExit(f"Set TELEGRAM_WEBHOOK_SECRET ({config.HOOK_SECRET_MIN_LENGTH}+ characters) in .env first.")
    url = backend.rstrip("/") + "/hooks/telegram"
    await telegram_service.set_webhook(url, config.TELEGRAM_WEBHOOK_SECRET)
    print(f"Telegram now sends messages to {url}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["set", "delete"])
    parser.add_argument("backend", nargs="?", help="the deployed backend's address (for set)")
    args = parser.parse_args()
    asyncio.run(run(args.action, args.backend))


if __name__ == "__main__":
    main()
