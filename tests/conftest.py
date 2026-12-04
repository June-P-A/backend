from typing import Any

import pytest
from beanie import Document
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import ChatGeneration, ChatResult


class ScriptedModel(BaseChatModel):
    """A chat model that replays the given AI messages in order and records what it was asked."""

    replies: Any
    seen: list[Any] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedModel":
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.seen.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=next(self.replies))])


def tool_call(name: str, args: dict, call_id: str) -> dict:
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


@pytest.fixture
def scripted():
    """Build a `ScriptedModel` from the AI messages it should answer with."""

    def make(*replies) -> ScriptedModel:
        return ScriptedModel(replies=iter(replies), seen=[])

    return make



@pytest.fixture(autouse=True)
def documents_without_a_database(monkeypatch):
    """Beanie refuses to create a document before `init_beanie`, which needs a live server.

    These tests use fake repositories and never reach a database, so the collection check is skipped.
    """
    monkeypatch.setattr(Document, "get_pymongo_collection", classmethod(lambda cls: None))
