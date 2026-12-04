import pytest
from conftest import ScriptedModel, tool_call
from cryptography.fernet import Fernet
from langchain.messages import AIMessage

from june_backend import config
from june_backend.agent import models
from june_backend.crypto import decrypt, encrypt
from june_backend.exceptions import BusinessRuleError
from june_backend.models.llm import AgentName, LLMModel, Provider

SECRET = "sk-super-secret-value"


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(config, "TOKEN_KEY", Fernet.generate_key().decode())
    models._built.clear()


def saved(provider=Provider.ANTHROPIC, **extra) -> LLMModel:
    fields = {"label": "m", "provider": provider, "model_name": "some-model"}
    if "encrypted_api_key" not in extra:
        extra["encrypted_api_key"] = encrypt(SECRET)
    return LLMModel(**{**fields, **extra})


def test_the_token_key_round_trips_and_a_wrong_one_is_reported(monkeypatch):
    assert decrypt(encrypt("hello")) == "hello"
    token = encrypt("hello")
    monkeypatch.setattr(config, "TOKEN_KEY", Fernet.generate_key().decode())
    with pytest.raises(BusinessRuleError, match="Enter the key again"):
        decrypt(token)


def test_a_malformed_token_key_is_explained(monkeypatch):
    monkeypatch.setattr(config, "TOKEN_KEY", "not-a-key")
    with pytest.raises(BusinessRuleError, match="not a valid key"):
        encrypt("x")


@pytest.mark.parametrize(
    ("provider", "extra", "class_name"),
    [
        (Provider.OLLAMA, {"encrypted_api_key": None, "reasoning": True}, "ChatOllama"),
        (Provider.ANTHROPIC, {}, "ChatAnthropic"),
        (Provider.OPENAI, {}, "ChatOpenAI"),
        (Provider.GOOGLE, {}, "ChatGoogleGenerativeAI"),
        (Provider.OPENAI_COMPATIBLE, {"base_url": "http://localhost:1234/v1"}, "ChatOpenAI"),
    ],
)
def test_each_provider_builds_its_own_chat_model(provider, extra, class_name):
    assert type(models.build_chat_model(saved(provider, **extra))).__name__ == class_name


def test_a_compatible_server_gets_its_address_and_needs_no_key():
    llm = saved(Provider.OPENAI_COMPATIBLE, base_url="http://localhost:1234/v1", encrypted_api_key=None)
    built = models.build_chat_model(llm)
    assert built.openai_api_base == "http://localhost:1234/v1"


def test_ollama_gets_the_address_and_reasoning_setting():
    built = models.build_chat_model(saved(Provider.OLLAMA, encrypted_api_key=None, base_url="http://host:11434", reasoning=True))
    assert built.base_url == "http://host:11434"
    assert built.reasoning is True


def test_models_are_built_once_until_edited(monkeypatch):
    built = []
    monkeypatch.setattr(models, "build_chat_model", lambda llm: built.append(llm) or ScriptedModel(replies=iter([])))
    llm = saved()
    assert models._built_model(llm) is models._built_model(llm)
    assert len(built) == 1
    llm.updated_at = llm.updated_at.replace(year=2030)
    models._built_model(llm)
    assert len(built) == 2


async def test_a_model_that_calls_the_tool_passes(monkeypatch, scripted):
    reply = AIMessage(content="", tool_calls=[tool_call("_ping", {"message": "hi"}, "c1")])
    monkeypatch.setattr(models, "build_chat_model", lambda llm: scripted(reply))
    result = await models.probe_tool_support(saved())
    assert (result.ok, result.supports_tools, result.error) == (True, True, None)


async def test_a_model_that_only_talks_is_reachable_but_cannot_use_tools(monkeypatch, scripted):
    monkeypatch.setattr(models, "build_chat_model", lambda llm: scripted(AIMessage(content="hi there")))
    result = await models.probe_tool_support(saved())
    assert (result.ok, result.supports_tools) == (True, False)


async def test_an_unreachable_model_is_not_judged_and_the_key_is_not_leaked(monkeypatch):
    class Failing(ScriptedModel):
        def _generate(self, *args, **kwargs):
            raise ConnectionError(f"401 for key {SECRET} at the server")

    monkeypatch.setattr(models, "build_chat_model", lambda llm: Failing(replies=iter([])))
    result = await models.probe_tool_support(saved())
    assert (result.ok, result.supports_tools) == (False, None)
    assert "ConnectionError" in result.error
    assert SECRET not in result.error
    assert "***" in result.error


async def test_a_key_that_cannot_be_read_is_reported_not_raised():
    llm = saved()
    llm.encrypted_api_key = "garbage"
    result = await models.probe_tool_support(llm)
    assert result.ok is False
    assert "JUNE_TOKEN_KEY" in result.error


async def test_models_are_looked_up_for_the_agent(monkeypatch):
    main, spare = saved(label="main"), saved(label="spare")
    built = {main.id: ScriptedModel(replies=iter([])), spare.id: ScriptedModel(replies=iter([]))}

    async def assigned(agent):
        return main, spare

    monkeypatch.setattr(models.llm_service, "assigned", assigned)
    monkeypatch.setattr(models, "_built_model", lambda llm: built[llm.id])
    primary, fallback = await models.models_for(AgentName.MONEY)
    assert primary is built[main.id]
    assert fallback is built[spare.id]


async def test_no_fallback_is_none(monkeypatch):
    main = saved()

    async def assigned(agent):
        return main, None

    monkeypatch.setattr(models.llm_service, "assigned", assigned)
    monkeypatch.setattr(models, "_built_model", lambda llm: ScriptedModel(replies=iter([])))
    assert (await models.models_for(AgentName.COORDINATOR))[1] is None
