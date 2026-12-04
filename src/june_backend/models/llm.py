from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from beanie import Document
from pydantic import Field
from pymongo import IndexModel


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Provider(StrEnum):
    OLLAMA = "ollama"
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GOOGLE = "google_genai"
    DEEPSEEK = "deepseek"
    # Any server that speaks the OpenAI API at a `base_url` (OpenRouter, Groq, LM Studio, vLLM, ...).
    OPENAI_COMPATIBLE = "openai_compatible"


class AgentName(StrEnum):
    COORDINATOR = "coordinator"
    MONEY = "money"
    MEMORIZER = "memorizer"
    TASK = "task"
    DYNAMIC = "dynamic"


class LLMModel(Document):
    """A chat model the agents can use, local or hosted."""

    id: UUID = Field(default_factory=uuid4)
    label: str = Field(min_length=1, max_length=80)
    provider: Provider
    model_name: str = Field(min_length=1, max_length=200)
    base_url: str | None = None
    # Fernet-encrypted (see `june_backend.crypto`); never returned by the API.
    encrypted_api_key: str | None = None
    temperature: float = Field(default=0, ge=0, le=2)
    # Ollama: stream the model's thinking. DeepSeek: thinking mode on or off.
    reasoning: bool = False
    # None until the model has been tested.
    supports_tools: bool | None = None
    created_at: datetime = Field(default_factory=_utc_now)
    updated_at: datetime = Field(default_factory=_utc_now)

    class Settings:
        name = "llm_models"
        indexes = [IndexModel([("label", 1)], unique=True, name="uq_label")]


class AgentModel(Document):
    """The model an agent uses, and the one to fall back to if that fails."""

    id: AgentName
    model_id: UUID
    fallback_model_id: UUID | None = None
    updated_at: datetime = Field(default_factory=_utc_now)

    class Settings:
        name = "agent_models"
