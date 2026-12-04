from uuid import UUID

from fastapi import APIRouter

from june_backend.controllers.llm import (
    assign_agent_model,
    create_model,
    delete_model,
    get_model,
    list_agent_models,
    list_models,
    test_model,
    update_model,
)
from june_backend.models.llm import AgentName
from june_backend.schemas.llm import (
    AgentModelResponse,
    AgentModelUpdate,
    LLMModelCreate,
    LLMModelResponse,
    LLMModelTestResult,
    LLMModelUpdate,
)

router = APIRouter(tags=["models"])


@router.post("/llm-models", response_model=LLMModelResponse, status_code=201)
async def create(data: LLMModelCreate) -> LLMModelResponse:
    """Add a model. API keys are saved encrypted and never returned."""
    return await create_model(data)


@router.get("/llm-models", response_model=list[LLMModelResponse])
async def list_all() -> list[LLMModelResponse]:
    return await list_models()


@router.get("/llm-models/{model_id}", response_model=LLMModelResponse)
async def get_one(model_id: UUID) -> LLMModelResponse:
    return await get_model(model_id)


@router.patch("/llm-models/{model_id}", response_model=LLMModelResponse)
async def update(model_id: UUID, data: LLMModelUpdate) -> LLMModelResponse:
    return await update_model(model_id, data)


@router.delete("/llm-models/{model_id}", status_code=204)
async def delete(model_id: UUID) -> None:
    """Refused while an agent uses the model."""
    await delete_model(model_id)


@router.post("/llm-models/{model_id}/test", response_model=LLMModelTestResult)
async def test(model_id: UUID) -> LLMModelTestResult:
    """Ask the model to call a tool, and remember whether it can. Needed before an agent can use it."""
    return await test_model(model_id)


@router.get("/agent-models", response_model=list[AgentModelResponse])
async def list_assignments() -> list[AgentModelResponse]:
    return await list_agent_models()


@router.put("/agent-models/{agent}", response_model=AgentModelResponse)
async def assign(agent: AgentName, data: AgentModelUpdate) -> AgentModelResponse:
    """Choose the model an agent uses, and optionally one to fall back to. Takes effect on the next message."""
    return await assign_agent_model(agent, data)
