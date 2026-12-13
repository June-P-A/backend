from uuid import UUID

from june_backend.models.llm import AgentModel, AgentName
from june_backend.schemas.llm import (
    AgentModelResponse,
    AgentModelUpdate,
    LLMModelCreate,
    LLMModelResponse,
    LLMModelTestResult,
    LLMModelUpdate,
)
from june_backend.services.llm import llm_service


def _assignment(assignment: AgentModel) -> AgentModelResponse:
    return AgentModelResponse(
        agent=assignment.id,
        model_id=assignment.model_id,
        fallback_model_id=assignment.fallback_model_id,
        updated_at=assignment.updated_at,
    )


async def create_model(data: LLMModelCreate) -> LLMModelResponse:
    return LLMModelResponse.of(await llm_service.create(data))


async def list_models() -> list[LLMModelResponse]:
    return [LLMModelResponse.of(model) for model in await llm_service.list()]


async def get_model(model_id: UUID) -> LLMModelResponse:
    return LLMModelResponse.of(await llm_service.get(model_id))


async def update_model(model_id: UUID, data: LLMModelUpdate) -> LLMModelResponse:
    return LLMModelResponse.of(await llm_service.update(model_id, data))


async def delete_model(model_id: UUID) -> None:
    await llm_service.delete(model_id)


async def test_model(model_id: UUID) -> LLMModelTestResult:
    # Imported here: the model clients take a second to load, and only this needs them.
    from june_backend.agent.models import probe_tool_support

    result = await probe_tool_support(await llm_service.get(model_id))
    if result.ok:  # when the model couldn't be reached, what was known before still stands
        await llm_service.record_tool_support(model_id, result.supports_tools)
    return result


async def list_agent_models() -> list[AgentModelResponse]:
    return [_assignment(assignment) for assignment in await llm_service.assignments()]


async def assign_agent_model(agent: AgentName, data: AgentModelUpdate) -> AgentModelResponse:
    return _assignment(await llm_service.assign(agent, data))
