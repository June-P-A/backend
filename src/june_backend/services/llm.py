from datetime import UTC, datetime
from uuid import UUID

from june_backend import config
from june_backend.crypto import encrypt
from june_backend.exceptions import BusinessRuleError, ConflictError
from june_backend.models.llm import AgentModel, AgentName, LLMModel, Provider
from june_backend.net import refused_url
from june_backend.repositories.llm import AgentModelRepository, LLMModelRepository
from june_backend.schemas.llm import AgentModelUpdate, LLMModelCreate, LLMModelUpdate

_NEEDS_KEY = {Provider.ANTHROPIC, Provider.OPENAI, Provider.GOOGLE}
# Changing any of these means the model may behave differently, so it has to be tested again.
_RETEST = {"model_name", "base_url", "api_key"}


async def check_address(model: LLMModel) -> None:
    """Refuses an address whose name points somewhere a model must never be reached (see `net.py`)."""
    if model.base_url and await refused_url(model.base_url):
        raise BusinessRuleError("That address can't be used for a model", field="base_url")


def _check_connection(model: LLMModel) -> None:
    if model.provider in _NEEDS_KEY and model.encrypted_api_key is None:
        raise BusinessRuleError("This provider needs an API key", field="api_key")
    if model.provider == Provider.DEEPSEEK and model.encrypted_api_key is None and not config.DEEPSEEK_API_KEY:
        raise BusinessRuleError("Enter an API key, or set DEEPSEEK_API_KEY for the backend", field="api_key")
    if model.provider == Provider.OPENAI_COMPATIBLE and not model.base_url:
        raise BusinessRuleError("Enter the address of the server", field="base_url")


class LLMService:
    def __init__(
        self, models: LLMModelRepository | None = None, assignments: AgentModelRepository | None = None
    ) -> None:
        self._models = models or LLMModelRepository()
        self._assignments = assignments or AgentModelRepository()

    async def create(self, data: LLMModelCreate) -> LLMModel:
        fields = data.model_dump(exclude={"api_key"})
        if data.api_key is not None:
            fields["encrypted_api_key"] = encrypt(data.api_key.get_secret_value())
        model = LLMModel(**fields)
        _check_connection(model)
        await check_address(model)
        return await self._models.add(model)

    async def list(self) -> list[LLMModel]:
        return await self._models.list()

    async def get(self, model_id: UUID) -> LLMModel:
        return await self._models.get_or_raise(model_id)

    async def update(self, model_id: UUID, data: LLMModelUpdate) -> LLMModel:
        model = await self._models.get_or_raise(model_id)
        changes = data.model_dump(exclude_unset=True, exclude={"api_key"})
        moved = "base_url" in changes and changes["base_url"] != model.base_url
        for name, value in changes.items():
            setattr(model, name, value)
        if "api_key" in data.model_fields_set:
            key = data.api_key.get_secret_value() if data.api_key is not None else None
            model.encrypted_api_key = encrypt(key) if key else None
        elif moved:
            # The saved key belongs to the old server. Sending it to a new address could hand it to anyone,
            # so it has to be entered again.
            model.encrypted_api_key = None
        _check_connection(model)
        if moved:
            await check_address(model)
        if _RETEST & data.model_fields_set:
            model.supports_tools = None
        model.updated_at = datetime.now(UTC)
        return await self._models.save(model)

    async def delete(self, model_id: UUID) -> None:
        model = await self._models.get_or_raise(model_id)
        if await self._assignments.uses(model_id):
            raise ConflictError("An agent is using this model. Pick another model for it first.")
        await self._models.delete(model)

    async def record_tool_support(self, model_id: UUID, supports_tools: bool | None) -> LLMModel:
        model = await self._models.get_or_raise(model_id)
        model.supports_tools = supports_tools
        model.updated_at = datetime.now(UTC)
        return await self._models.save(model)

    async def assignments(self) -> list[AgentModel]:
        return await self._assignments.list()

    async def assign(self, agent: AgentName, data: AgentModelUpdate) -> AgentModel:
        """Every agent calls tools, so only a model that passed the tool test can be chosen."""
        if data.fallback_model_id == data.model_id:
            raise BusinessRuleError("The fallback must be a different model", field="fallback_model_id")
        for field, model_id in (("model_id", data.model_id), ("fallback_model_id", data.fallback_model_id)):
            if model_id is None:
                continue
            model = await self._models.get_or_raise(model_id)
            if model.supports_tools is not True:
                raise BusinessRuleError(
                    f"{model.label} hasn't passed the tool test. Test it first; every agent needs tools.",
                    field=field,
                )
        assignment = await self._assignments.get(agent) or AgentModel(
            id=agent, model_id=data.model_id, fallback_model_id=data.fallback_model_id
        )
        assignment.model_id = data.model_id
        assignment.fallback_model_id = data.fallback_model_id
        assignment.updated_at = datetime.now(UTC)
        return await self._assignments.save(assignment)

    async def assigned(self, agent: AgentName) -> tuple[LLMModel, LLMModel | None]:
        """The model an agent uses and its fallback, for building the agent's chat model."""
        assignment = await self._assignments.get(agent)
        if assignment is None:
            raise BusinessRuleError(f"No model is chosen for the {agent} yet. Choose one in the model settings.")
        model = await self._models.get_or_raise(assignment.model_id)
        fallback = (
            await self._models.get_or_raise(assignment.fallback_model_id) if assignment.fallback_model_id else None
        )
        return model, fallback

    async def seed_default(self) -> None:
        """Make sure every agent has a model.

        On a fresh install, create the Ollama model from the environment and give it to every agent. When a
        release adds an agent, it starts with the same model (and fallback) as the coordinator.
        """
        if await self._models.count() == 0:
            model = await self._models.add(
                LLMModel(
                    label=config.MODEL,
                    provider=Provider.OLLAMA,
                    model_name=config.MODEL,
                    base_url=config.OLLAMA_BASE_URL,
                    reasoning=config.REASONING,
                )
            )
            await self._assignments.save(AgentModel(id=AgentName.COORDINATOR, model_id=model.id))
        main = await self._assignments.get(AgentName.COORDINATOR)
        if main is None:
            return
        for agent in AgentName:
            if await self._assignments.get(agent) is None:
                await self._assignments.save(
                    AgentModel(id=agent, model_id=main.model_id, fallback_model_id=main.fallback_model_id)
                )


llm_service = LLMService()
