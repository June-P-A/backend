from typing import Any

from pydantic import BaseModel


class ChatRequest(BaseModel):
    message: str
    conversation_id: str | None = None


class UIMessage(BaseModel):
    """A Vercel AI SDK `UIMessage`; `parts` keep the SDK's own shapes."""

    id: str | None = None
    role: str
    parts: list[dict[str, Any]] = []


class UIChatRequest(BaseModel):
    """Body posted by the AI SDK `DefaultChatTransport`."""

    id: str | None = None
    messages: list[UIMessage]
    trigger: str | None = None
    messageId: str | None = None
