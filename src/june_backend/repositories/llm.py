from uuid import UUID

from pymongo.errors import DuplicateKeyError

from june_backend.exceptions import ConflictError, NotFoundError
from june_backend.models.llm import AgentModel, AgentName, LLMModel


class LLMModelRepository:
    async def get(self, model_id: UUID) -> LLMModel | None:
        return await LLMModel.get(model_id)

    async def get_or_raise(self, model_id: UUID) -> LLMModel:
        model = await self.get(model_id)
        if model is None:
            raise NotFoundError(f"Model {model_id} not found")
        return model

    async def list(self) -> list[LLMModel]:
        return await LLMModel.find_all().sort("label").to_list()

    async def count(self) -> int:
        return await LLMModel.count()

    async def add(self, model: LLMModel) -> LLMModel:
        try:
            return await model.insert()
        except DuplicateKeyError as exc:
            raise ConflictError("A model with this label already exists", field="label") from exc

    async def save(self, model: LLMModel) -> LLMModel:
        try:
            return await model.save()
        except DuplicateKeyError as exc:
            raise ConflictError("A model with this label already exists", field="label") from exc

    async def delete(self, model: LLMModel) -> None:
        await model.delete()


class AgentModelRepository:
    async def get(self, agent: AgentName) -> AgentModel | None:
        return await AgentModel.get(agent)

    async def list(self) -> list[AgentModel]:
        return await AgentModel.find_all().to_list()

    async def uses(self, model_id: UUID) -> bool:
        """True if any agent has this model, or falls back to it."""
        return await AgentModel.find(
            {"$or": [{"model_id": model_id}, {"fallback_model_id": model_id}]}
        ).count() > 0

    async def save(self, assignment: AgentModel) -> AgentModel:
        return await assignment.save()
