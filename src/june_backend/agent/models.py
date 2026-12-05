"""Turns saved model settings into chat models, and tests that a model can call tools."""

import asyncio
import time
from datetime import datetime
from typing import Any
from uuid import UUID

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import ChatResult
from langchain_core.tools import tool

from june_backend.agent.deepseek import deepseek_model
from june_backend.crypto import decrypt
from june_backend.models.llm import AgentName, LLMModel, Provider
from june_backend.schemas.llm import LLMModelTestResult, is_local
from june_backend.services.llm import check_address, llm_service

# A local model can take a while to load the first time it is used.
_TEST_TIMEOUT_SECONDS = 120

# Built models by id, with the `updated_at` they were built from, so an edit replaces them.
_built: dict[UUID, tuple[datetime, BaseChatModel]] = {}
# Built models that run on this computer, by `id()`. Everything else is hosted, so what it is sent is redacted.
_local: set[int] = set()


def build_chat_model(llm: LLMModel) -> BaseChatModel:
    key = decrypt(llm.encrypted_api_key) if llm.encrypted_api_key else None
    options: dict[str, Any] = {"temperature": llm.temperature}
    match llm.provider:
        case Provider.OLLAMA:
            # With reasoning on, thinking arrives in `additional_kwargs["reasoning_content"]`.
            options["reasoning"] = llm.reasoning
            if llm.base_url:
                options["base_url"] = llm.base_url
            return init_chat_model(f"ollama:{llm.model_name}", **options)
        case Provider.DEEPSEEK:
            return deepseek_model(
                llm.model_name, thinking=llm.reasoning, api_key=key, base_url=llm.base_url, temperature=llm.temperature
            )
        case Provider.OPENAI_COMPATIBLE:
            # Some servers (LM Studio, vLLM) need no key, but the client insists on one.
            return init_chat_model(
                llm.model_name, model_provider="openai", base_url=llm.base_url, api_key=key or "not-needed", **options
            )
        case _:
            return init_chat_model(llm.model_name, model_provider=llm.provider.value, api_key=key, **options)


def _built_model(llm: LLMModel) -> BaseChatModel:
    cached = _built.get(llm.id)
    if cached is None or cached[0] != llm.updated_at:
        cached = _built[llm.id] = (llm.updated_at, build_chat_model(llm))
        if is_local(llm):
            _local.add(id(cached[1]))
    return cached[1]


def runs_locally(model: BaseChatModel) -> bool:
    """Whether `model` runs on this computer. Unknown models count as hosted, so they get redacted text."""
    return id(model) in _local


async def models_for(agent: AgentName) -> tuple[BaseChatModel, BaseChatModel | None]:
    """The agent's chat model and its fallback, as chosen in the settings right now."""
    primary, fallback = await llm_service.assigned(agent)
    return _built_model(primary), _built_model(fallback) if fallback else None


class _NoModel(BaseChatModel):
    """Fills the model slot `create_agent` insists on. The agent's middleware swaps in the chosen model."""

    @property
    def _llm_type(self) -> str:
        return "unset"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_NoModel":
        return self

    def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
        raise RuntimeError("No model was set for this agent")


NO_MODEL = _NoModel()


@tool
def _ping(message: str) -> str:
    """Replies with the message. Call it to show that tools work."""
    return message


def _readable(exc: Exception, llm: LLMModel) -> str:
    """A short description of a failure that can't contain the model's API key."""
    text = f"{type(exc).__name__}: {exc}"[:300]
    try:
        key = decrypt(llm.encrypted_api_key) if llm.encrypted_api_key else None
    except Exception:
        key = None
    return text.replace(key, "***") if key else text


async def probe_tool_support(llm: LLMModel) -> LLMModelTestResult:
    """Ask the model to call a tool. Not answering is a failure; answering without the tool means it can't."""
    started = time.perf_counter()
    try:
        await check_address(llm)  # again: the name may point somewhere else since the model was saved
        model = build_chat_model(llm).bind_tools([_ping])
        reply = await asyncio.wait_for(
            model.ainvoke("Call the _ping tool with the message 'hi'. Do not answer in text."),
            timeout=_TEST_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        return LLMModelTestResult(
            ok=False, supports_tools=None, latency_ms=round((time.perf_counter() - started) * 1000), error=_readable(exc, llm)
        )
    return LLMModelTestResult(
        ok=True, supports_tools=bool(reply.tool_calls), latency_ms=round((time.perf_counter() - started) * 1000)
    )
