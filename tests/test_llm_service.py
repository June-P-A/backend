from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from june_backend import config
from june_backend.exceptions import BusinessRuleError, ConflictError, NotFoundError
from june_backend.models.llm import AgentModel, AgentName, LLMModel, Provider
from june_backend.schemas.llm import (
    AgentModelUpdate,
    LLMModelCreate,
    LLMModelResponse,
    LLMModelUpdate,
)
from june_backend.services.llm import LLMService


class FakeModels:
    def __init__(self):
        self.items: dict[UUID, LLMModel] = {}

    async def get(self, model_id):
        return self.items.get(model_id)

    async def get_or_raise(self, model_id):
        if model_id not in self.items:
            raise NotFoundError("Model not found")
        return self.items[model_id]

    async def list(self):
        return sorted(self.items.values(), key=lambda m: m.label)

    async def count(self):
        return len(self.items)

    async def add(self, model):
        if any(m.label == model.label for m in self.items.values()):
            raise ConflictError("A model with this label already exists", field="label")
        self.items[model.id] = model
        return model

    async def save(self, model):
        self.items[model.id] = model
        return model

    async def delete(self, model):
        del self.items[model.id]


class FakeAssignments:
    def __init__(self):
        self.items: dict[AgentName, AgentModel] = {}

    async def get(self, agent):
        return self.items.get(agent)

    async def list(self):
        return list(self.items.values())

    async def uses(self, model_id):
        return any(model_id in (a.model_id, a.fallback_model_id) for a in self.items.values())

    async def save(self, assignment):
        self.items[assignment.id] = assignment
        return assignment


@pytest.fixture
def key(monkeypatch):
    value = Fernet.generate_key().decode()
    monkeypatch.setattr(config, "TOKEN_KEY", value)
    return value


@pytest.fixture
def service():
    return LLMService(FakeModels(), FakeAssignments())


def ollama(label="local", **extra):
    return LLMModelCreate(label=label, provider=Provider.OLLAMA, model_name="qwen3.5:4b", **extra)


def claude(label="claude", api_key="sk-secret-123"):
    return LLMModelCreate(
        label=label, provider=Provider.ANTHROPIC, model_name="claude-sonnet-5-5", api_key=SecretStr(api_key)
    )


async def with_tools_verified(service, data):
    model = await service.create(data)
    return await service.record_tool_support(model.id, True)


async def test_a_local_model_needs_no_key(service):
    model = await service.create(ollama())
    assert model.encrypted_api_key is None
    assert model.supports_tools is None


async def test_the_api_key_is_saved_encrypted_and_never_returned(service, key):
    model = await service.create(claude())
    assert "sk-secret-123" not in model.encrypted_api_key
    response = LLMModelResponse.of(model)
    assert response.has_api_key is True
    assert "sk-secret-123" not in response.model_dump_json()
    assert "encrypted_api_key" not in response.model_dump_json()


async def test_saving_a_key_needs_the_token_key(service, monkeypatch):
    monkeypatch.setattr(config, "TOKEN_KEY", None)
    with pytest.raises(BusinessRuleError, match="JUNE_TOKEN_KEY"):
        await service.create(claude())


async def test_hosted_models_need_a_key_and_compatible_servers_need_an_address(service, key):
    with pytest.raises(BusinessRuleError, match="API key"):
        await service.create(LLMModelCreate(label="x", provider=Provider.OPENAI, model_name="gpt"))
    with pytest.raises(BusinessRuleError, match="address"):
        await service.create(LLMModelCreate(label="y", provider=Provider.OPENAI_COMPATIBLE, model_name="m"))
    assert await service.create(
        LLMModelCreate(
            label="lm", provider=Provider.OPENAI_COMPATIBLE, model_name="m", base_url="http://localhost:1234/v1/"
        )
    )


async def test_labels_are_unique(service):
    await service.create(ollama())
    with pytest.raises(ConflictError):
        await service.create(ollama())


def test_the_address_must_be_a_full_http_url():
    with pytest.raises(ValueError):
        ollama(base_url="localhost:11434")
    assert ollama(base_url="http://localhost:11434/").base_url == "http://localhost:11434"


def test_where_a_model_runs():
    def where(data):
        return LLMModelResponse.of(LLMModel(**data.model_dump(exclude={"api_key"}), encrypted_api_key="x")).is_local

    assert where(ollama()) is True
    assert where(ollama(base_url="http://192.168.1.20:11434")) is False
    assert where(claude()) is False
    local_server = LLMModelCreate(
        label="lm", provider=Provider.OPENAI_COMPATIBLE, model_name="m", base_url="http://127.0.0.1:1234/v1"
    )
    assert where(local_server) is True


async def test_changing_what_the_model_is_means_testing_it_again(service, key):
    model = await with_tools_verified(service, claude())
    assert (await service.update(model.id, LLMModelUpdate(temperature=0.5))).supports_tools is True
    assert (await service.update(model.id, LLMModelUpdate(model_name="claude-haiku-5-5"))).supports_tools is None


async def test_the_key_can_be_replaced_but_not_removed_from_a_provider_that_needs_it(service, key):
    model = await service.create(claude())
    before = model.encrypted_api_key
    updated = await service.update(model.id, LLMModelUpdate(api_key=SecretStr("sk-new")))
    assert updated.encrypted_api_key != before
    with pytest.raises(BusinessRuleError, match="API key"):
        await service.update(model.id, LLMModelUpdate(api_key=None))


async def test_an_agent_can_only_use_a_model_that_passed_the_tool_test(service):
    model = await service.create(ollama())
    with pytest.raises(BusinessRuleError, match="tool test"):
        await service.assign(AgentName.COORDINATOR, AgentModelUpdate(model_id=model.id))
    await service.record_tool_support(model.id, False)
    with pytest.raises(BusinessRuleError, match="tool test"):
        await service.assign(AgentName.COORDINATOR, AgentModelUpdate(model_id=model.id))
    await service.record_tool_support(model.id, True)
    assignment = await service.assign(AgentName.COORDINATOR, AgentModelUpdate(model_id=model.id))
    assert assignment.model_id == model.id


async def test_the_fallback_must_be_another_tested_model(service):
    first = await with_tools_verified(service, ollama("a"))
    untested = await service.create(ollama("b"))
    with pytest.raises(BusinessRuleError, match="different"):
        await service.assign(AgentName.COORDINATOR, AgentModelUpdate(model_id=first.id, fallback_model_id=first.id))
    with pytest.raises(BusinessRuleError, match="tool test"):
        await service.assign(
            AgentName.COORDINATOR, AgentModelUpdate(model_id=first.id, fallback_model_id=untested.id)
        )


async def test_a_model_in_use_cannot_be_deleted(service):
    primary = await with_tools_verified(service, ollama("a"))
    fallback = await with_tools_verified(service, ollama("b"))
    spare = await service.create(ollama("c"))
    await service.assign(AgentName.COORDINATOR, AgentModelUpdate(model_id=primary.id, fallback_model_id=fallback.id))
    for in_use in (primary, fallback):
        with pytest.raises(ConflictError):
            await service.delete(in_use.id)
    await service.delete(spare.id)
    assert [m.label for m in await service.list()] == ["a", "b"]


async def test_choosing_again_replaces_the_choice(service):
    first = await with_tools_verified(service, ollama("a"))
    second = await with_tools_verified(service, ollama("b"))
    await service.assign(AgentName.COORDINATOR, AgentModelUpdate(model_id=first.id))
    await service.assign(AgentName.COORDINATOR, AgentModelUpdate(model_id=second.id))
    assert len(await service.assignments()) == 1
    model, fallback = await service.assigned(AgentName.COORDINATOR)
    assert model.id == second.id
    assert fallback is None
    await service.delete(first.id)


async def test_an_agent_with_no_model_says_so(service):
    with pytest.raises(BusinessRuleError, match="No model is chosen"):
        await service.assigned(AgentName.COORDINATOR)


async def test_a_fresh_install_gets_the_environment_model_for_every_agent(service, monkeypatch):
    monkeypatch.setattr(config, "MODEL", "qwen3.5:4b")
    monkeypatch.setattr(config, "REASONING", True)
    await service.seed_default()
    [model] = await service.list()
    assert (model.provider, model.model_name, model.reasoning) == (Provider.OLLAMA, "qwen3.5:4b", True)
    for agent in AgentName:
        assigned, _ = await service.assigned(agent)
        assert assigned.id == model.id


async def test_seeding_never_touches_existing_models(service):
    model = await service.create(ollama("mine"))
    await service.seed_default()
    assert [m.id for m in await service.list()] == [model.id]
    assert await service.assignments() == []


async def test_an_agent_added_by_a_release_starts_with_the_coordinators_model(service):
    first = await with_tools_verified(service, ollama("a"))
    second = await with_tools_verified(service, ollama("b"))
    await service._assignments.save(
        AgentModel(id=AgentName.COORDINATOR, model_id=first.id, fallback_model_id=second.id)
    )
    await service.seed_default()
    for agent in AgentName:
        model, fallback = await service.assigned(agent)
        assert (model.id, fallback.id) == (first.id, second.id)


async def test_an_agent_that_already_has_a_model_keeps_it(service):
    first = await with_tools_verified(service, ollama("a"))
    second = await with_tools_verified(service, ollama("b"))
    await service.assign(AgentName.COORDINATOR, AgentModelUpdate(model_id=first.id))
    await service.assign(AgentName.MONEY, AgentModelUpdate(model_id=second.id))
    await service.seed_default()
    assert (await service.assigned(AgentName.MONEY))[0].id == second.id
