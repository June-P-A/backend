import logging
from typing import Any

import httpx

from june_backend import config
from june_backend.exceptions import BusinessRuleError

logger = logging.getLogger(__name__)

_NOT_SET_UP = "Telegram isn't set up. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (see the README)."
# Telegram refuses messages longer than 4096 characters.
_LIMIT = 4000

Button = tuple[str, str]  # (label, data sent back when pressed)


def pieces(text: str) -> list[str]:
    """`text` cut into messages Telegram accepts, at line ends where possible."""
    out = []
    while len(text) > _LIMIT:
        cut = text.rfind("\n", 0, _LIMIT)
        cut = cut if cut > _LIMIT // 2 else _LIMIT
        out.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return [*out, text] if text.strip() else out


class TelegramService:
    """Talks to the user's own Telegram chat through their bot. Outbound requests only: no public address needed."""

    def __init__(self, token: str | None = None, chat_id: str | None = None) -> None:
        self._token = token if token is not None else config.TELEGRAM_BOT_TOKEN
        self._chat_id = chat_id if chat_id is not None else config.TELEGRAM_CHAT_ID

    @property
    def configured(self) -> bool:
        return bool(self._token and self._chat_id)

    @property
    def chat_id(self) -> int:
        return int(self._chat_id or 0)

    async def _call(self, method: str, payload: dict[str, Any], timeout: float = 15) -> Any:
        if not self.configured:
            raise BusinessRuleError(_NOT_SET_UP)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(f"https://api.telegram.org/bot{self._token}/{method}", json=payload)
        except httpx.HTTPError as exc:
            # The address contains the bot token, so it must not reach the logs or the user.
            logger.warning("Telegram could not be reached (%s)", type(exc).__name__)
            raise RuntimeError("Telegram could not be reached") from None
        if response.is_error:
            reason = response.text[:200] if method != "getUpdates" else response.status_code
            logger.warning("Telegram refused %s: %s %s", method, response.status_code, reason)
            raise RuntimeError(f"Telegram refused {method} ({response.status_code})")
        return response.json().get("result")

    async def send(
        self, text: str, buttons: list[Button] | None = None, entities: list[dict[str, Any]] | None = None
    ) -> list[int]:
        """Send `text` to the chat, in as many messages as it takes, and return their ids.

        `buttons` go under the last message. `entities` (e.g. a spoiler) are only for text short enough to be
        one message; their offsets count UTF-16 code units, as Telegram does.
        """
        parts = pieces(text) or ["(empty)"]
        ids = []
        for index, part in enumerate(parts):
            payload: dict[str, Any] = {"chat_id": self._chat_id, "text": part}
            if buttons and index == len(parts) - 1:
                payload["reply_markup"] = {"inline_keyboard": [[{"text": label, "callback_data": data} for label, data in buttons]]}
            if entities and len(parts) == 1:
                payload["entities"] = entities
            result = await self._call("sendMessage", payload)
            if isinstance(result, dict) and "message_id" in result:
                ids.append(result["message_id"])
        return ids

    async def delete(self, message_id: int) -> None:
        """Remove a message from the chat (bots can delete their own messages for up to 48 hours)."""
        await self._call("deleteMessage", {"chat_id": self._chat_id, "message_id": message_id})

    async def edit(self, message_id: int, text: str) -> None:
        """Replace a message's text and take its buttons away."""
        await self._call("editMessageText", {"chat_id": self._chat_id, "message_id": message_id, "text": text[:_LIMIT]})

    async def answer_button(self, callback_id: str, text: str = "") -> None:
        await self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    async def typing(self) -> None:
        await self._call("sendChatAction", {"chat_id": self._chat_id, "action": "typing"})

    async def updates(self, offset: int | None, wait: int = 30) -> list[dict[str, Any]]:
        """New messages and button presses. Waits up to `wait` seconds for something to arrive."""
        payload: dict[str, Any] = {"timeout": wait, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        return await self._call("getUpdates", payload, timeout=wait + 10)

    async def set_webhook(self, url: str, secret: str) -> None:
        """Have Telegram post each message to `url`, with `secret` in a header. Polling stops working meanwhile.

        One update at a time (`max_connections`), so they are handled in order; updates queued from before are
        dropped rather than sent to a new address."""
        if not url.startswith("https://"):
            raise ValueError("The webhook address must start with https://")
        payload = {
            "url": url,
            "secret_token": secret,
            "allowed_updates": ["message", "callback_query"],
            "max_connections": 1,
            "drop_pending_updates": True,
        }
        await self._call("setWebhook", payload)

    async def delete_webhook(self) -> None:
        """Back to polling, e.g. to run the app on this computer again."""
        await self._call("deleteWebhook", {})


telegram_service = TelegramService()
