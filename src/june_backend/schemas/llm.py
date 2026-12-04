from datetime import datetime
from typing import Annotated, Self
from urllib.parse import urlparse
from uuid import UUID

from pydantic import AfterValidator, Field, SecretStr

from june_backend.models.llm import AgentName, LLMModel, Provider
from june_backend.schemas.common import PatchModel, RequestModel, ResponseModel

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


# Cloud servers answer secrets at these addresses; a model address must never point there.
_METADATA_HOSTS = {"metadata", "metadata.google.internal", "169.254.169.254", "fd00:ec2::254"}


def _http_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Enter a full address starting with http:// or https://")
    host = (parsed.hostname or "").lower()
    if host in _METADATA_HOSTS or host.startswith("169.254."):
        raise ValueError("That address can't be used for a model")
    return value.rstrip("/")


BaseUrl = Annotated[str, Field(max_length=300), AfterValidator(_http_url)]


def is_local(model: LLMModel) -> bool:
    """True if the model runs on this computer, so nothing you type leaves it."""
    if model.base_url:
        return (urlparse(model.base_url).hostname or "") in _LOCAL_HOSTS
    return model.provider == Provider.OLLAMA


class LLMModelCreate(RequestModel):
    label: str = Field(min_length=1, max_length=80)
    provider: Provider
    model_name: str = Field(min_length=1, max_length=200)
    base_url: BaseUrl | None = None
    api_key: SecretStr | None = None
    temperature: float = Field(default=0, ge=0, le=2)
    reasoning: bool = False


class LLMModelUpdate(PatchModel):
    """The provider is fixed; add a new model to use another one. A `null` key removes the saved key."""

    nullable_fields = frozenset({"base_url", "api_key"})

    label: str | None = Field(default=None, min_length=1, max_length=80)
    model_name: str | None = Field(default=None, min_length=1, max_length=200)
    base_url: BaseUrl | None = None
    api_key: SecretStr | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    reasoning: bool | None = None


class LLMModelResponse(ResponseModel):
    id: UUID
    label: str
    provider: Provider
    model_name: str
    base_url: str | None
    has_api_key: bool
    temperature: float
    reasoning: bool
    supports_tools: bool | None
    is_local: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, model: LLMModel) -> Self:
        """The key itself is never part of a response, only whether one is saved."""
        return cls(
            id=model.id,
            label=model.label,
            provider=model.provider,
            model_name=model.model_name,
            base_url=model.base_url,
            has_api_key=model.encrypted_api_key is not None,
            temperature=model.temperature,
            reasoning=model.reasoning,
            supports_tools=model.supports_tools,
            is_local=is_local(model),
            created_at=model.created_at,
            updated_at=model.updated_at,
        )


class LLMModelTestResult(ResponseModel):
    """What testing a model found. `ok` means it answered; `supports_tools` says if it can call tools."""

    ok: bool
    supports_tools: bool | None
    latency_ms: int
    error: str | None = None


class AgentModelUpdate(RequestModel):
    model_id: UUID
    fallback_model_id: UUID | None = None


class AgentModelResponse(ResponseModel):
    agent: AgentName
    model_id: UUID
    fallback_model_id: UUID | None
    updated_at: datetime
