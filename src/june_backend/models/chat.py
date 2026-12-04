from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from june_backend.schemas.thread import ThreadId


class UIMessage(BaseModel):
    """A Vercel AI SDK `UIMessage`; `parts` keep the SDK's own shapes."""

    id: str | None = None
    role: str
    parts: list[dict[str, Any]] = []

    @property
    def text(self) -> str:
        return "".join(part.get("text", "") for part in self.parts if part.get("type") == "text")


class Answer(BaseModel):
    """The user's answer to one question the agent asked before acting."""

    type: Literal["approve", "edit", "reject"]
    args: dict[str, Any] | None = None  # the changed values, for "edit"
    message: str | None = Field(default=None, max_length=500)  # why, for "reject"


class UIChatRequest(BaseModel):
    """Body posted by the AI SDK `DefaultChatTransport`: the chat id, and either a new message or answers.

    The backend keeps the conversation under the chat id, so earlier messages are not sent. `resume` answers the
    questions the run is waiting on, keyed by question id.
    """

    id: ThreadId
    message: UIMessage | None = None
    resume: dict[str, Answer] | None = None

    @model_validator(mode="after")
    def _one_of_message_or_resume(self) -> Self:
        if (self.message is None) == (self.resume is None):
            raise ValueError("Send either a message or answers to approvals")
        if self.message and (self.message.role != "user" or not self.message.text.strip()):
            raise ValueError("Send a user message with some text")
        if self.resume is not None and not self.resume:
            raise ValueError("Send at least one answer")
        return self
