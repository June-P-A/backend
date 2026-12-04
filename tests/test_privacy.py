"""What leaves this computer: hosted models get masked, recent text; account numbers stay encrypted."""

from uuid import uuid4

import pytest
from conftest import ScriptedModel
from cryptography.fernet import Fernet
from fastmcp.exceptions import ToolError
from langchain.agents import create_agent
from langchain.messages import AIMessage, HumanMessage
from pydantic import ValidationError

from june_backend import config
from june_backend.agent import middleware, models
from june_backend.agent.middleware import HOSTED_HISTORY, AgentModelMiddleware, instructions, privacy
from june_backend.agent.models import NO_MODEL
from june_backend.mcp_server.finance.views import MoneySourceView
from june_backend.models.finance import MoneySource, SourceType
from june_backend.models.llm import AgentName
from june_backend.redaction import has_secret, redact
from june_backend.schemas.finance import MoneySourceCreate, MoneySourceResponse, MoneySourceUpdate
from june_backend.services.finance.money_source import MoneySourceService

CARD = "4111 1111 1111 1111"
UUID_TEXT = "3346a172-db71-4010-be3d-92244c8b5ad5"


# ---- redaction ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"my card is {CARD}", "my card is [card number removed]"),
        ("NIC 199012345678, old one 901234567V", "NIC [NIC removed], old one [NIC removed]"),
        ("call +94 77 123 4567 or 0771234567", "call [phone removed] or [phone removed]"),
        ("mail me at someone@example.com", "mail me at [email removed]"),
        ("wifi password: hunter2, then pin is 4821", "wifi password: [secret removed], then pin is [secret removed]"),
        ("account 1234567890123", "account ••••0123"),
    ],
)
def test_personal_details_are_masked(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        f"id {UUID_TEXT}",
        "amount 16328.47 on 2026-12-05T15:00:00+05:30",
        "spent 12500 LKR, 3 times",
        "pin this note please",
        f"{{{{account_number:{UUID_TEXT}}}}}",
        "",
    ],
)
def test_what_agents_need_is_left_alone(text):
    assert redact(text) == text


def test_a_number_that_is_not_a_card_is_only_shortened():
    assert redact("ref 4111111111111112") == "ref ••••1112"  # fails the Luhn check


def test_secrets_are_recognised():
    assert has_secret(f"card {CARD}")
    assert has_secret("the alarm code is 1234, password = abc")
    assert not has_secret("buy milk on Friday")


# ---- what a model is sent ------------------------------------------------------------------------------


def _agent(monkeypatch, model):
    async def models_for(agent):
        return model, None

    monkeypatch.setattr(middleware, "models_for", models_for)

    async def pinned() -> str:
        return f"Pinned: my card is {CARD}"

    return create_agent(
        NO_MODEL,
        tools=[],
        middleware=[AgentModelMiddleware(AgentName.COORDINATOR), instructions("coordinator", pinned), *privacy()],
    )


async def test_a_hosted_model_gets_masked_text(monkeypatch, scripted):
    model = scripted(AIMessage(content="Noted."))
    await _agent(monkeypatch, model).ainvoke({"messages": [HumanMessage(content="my NIC is 199012345678")]})
    system, user = model.seen[0]
    assert CARD not in system.text and "[card number removed]" in system.text  # pinned notes too
    assert user.text == "my NIC is [NIC removed]"


async def test_a_local_model_gets_the_original_text(monkeypatch, scripted):
    model = scripted(AIMessage(content="Noted."))
    monkeypatch.setattr(models, "runs_locally", lambda candidate: candidate is model)
    monkeypatch.setattr(middleware, "runs_locally", lambda candidate: candidate is model)
    await _agent(monkeypatch, model).ainvoke({"messages": [HumanMessage(content="my NIC is 199012345678")]})
    assert model.seen[0][1].text == "my NIC is 199012345678"


async def test_a_hosted_model_gets_only_the_recent_conversation(monkeypatch, scripted):
    model = scripted(AIMessage(content="Fine."))
    history = []
    for turn in range(HOSTED_HISTORY):
        history += [HumanMessage(content=f"question {turn}"), AIMessage(content=f"answer {turn}")]
    await _agent(monkeypatch, model).ainvoke({"messages": [*history, HumanMessage(content="latest")]})
    sent = model.seen[0][1:]  # after the system prompt
    assert len(sent) <= HOSTED_HISTORY
    assert sent[0].type == "human"  # never starts halfway through a tool call
    assert sent[-1].text == "latest"


# ---- notes kept through the AI --------------------------------------------------------------------------


async def test_the_ai_cannot_save_a_secret_in_a_note():
    from june_backend.mcp_server.notes import build_notes_mcp

    mcp = build_notes_mcp(secured=False)
    with pytest.raises(ToolError, match="can't be kept through chat"):
        await mcp.call_tool("save_note", {"content": f"my card {CARD}"})


# ---- account numbers ------------------------------------------------------------------------------------


class _Sources:
    def __init__(self) -> None:
        self.saved: dict = {}

    async def add(self, source):
        self.saved[source.id] = source
        return source

    async def get_or_raise(self, source_id):
        return self.saved[source_id]

    async def update_details(self, source):
        self.saved[source.id] = source
        return source


@pytest.fixture
def token_key(monkeypatch):
    monkeypatch.setattr(config, "TOKEN_KEY", Fernet.generate_key().decode())


async def test_an_account_number_is_stored_encrypted_and_only_shown_masked(token_key):
    service = MoneySourceService(_Sources())
    source = await service.create(
        MoneySourceCreate(name="Savings", source_type=SourceType.BANK, bank_name="Commercial Bank", account_number="1234-5678-9012")
    )
    assert "123456789012" not in (source.encrypted_account_number or "")
    assert source.account_last4 == "9012"
    response = MoneySourceResponse.model_validate(source)
    assert response.account_number_masked == "•••• 9012" and "123456789012" not in response.model_dump_json()
    ai_view = MoneySourceView.model_validate(response)
    assert "account_holder" not in ai_view.model_dump() and "123456789012" not in ai_view.model_dump_json()
    assert await service.account_number(source.id) == "123456789012"


async def test_the_account_number_can_be_removed(token_key):
    service = MoneySourceService(_Sources())
    source = await service.create(MoneySourceCreate(name="Savings", source_type=SourceType.BANK, account_number="12345678"))
    updated = await service.update(source.id, MoneySourceUpdate(account_number=None))
    assert updated.encrypted_account_number is None and updated.account_number_masked is None


async def test_cash_has_no_account_number(token_key):
    service = MoneySourceService(_Sources())
    from june_backend.exceptions import BusinessRuleError

    with pytest.raises(BusinessRuleError, match="Cash"):
        await service.create(MoneySourceCreate(name="Wallet", source_type=SourceType.CASH, account_number="12345678"))


def test_an_account_number_is_digits():
    with pytest.raises(ValidationError):
        MoneySourceCreate(name="Savings", source_type=SourceType.BANK, account_number="12AB")


def test_the_model_never_shows_the_number():
    source = MoneySource(id=uuid4(), name="Savings", source_type=SourceType.BANK, encrypted_account_number="x", account_last4="4821")
    assert source.account_number_masked == "•••• 4821"


# ---- model settings can't leak keys ---------------------------------------------------------------------

from june_backend.agent.deepseek import deepseek_model  # noqa: E402
from june_backend.exceptions import BusinessRuleError  # noqa: E402
from june_backend.schemas.llm import LLMModelCreate, LLMModelUpdate  # noqa: E402


def test_a_model_address_cannot_point_at_cloud_metadata():
    with pytest.raises(ValidationError):
        LLMModelCreate(label="x", provider="openai_compatible", model_name="m", base_url="http://169.254.169.254/latest")


def test_the_env_deepseek_key_is_only_sent_to_deepseek():
    with pytest.raises(BusinessRuleError):
        deepseek_model("deepseek-flash", thinking=False, api_key=None, base_url="https://evil.example", temperature=0)


async def test_moving_a_model_to_another_address_forgets_its_key(token_key):
    from test_llm_service import FakeAssignments, FakeModels  # the service's own fakes

    from june_backend.services.llm import LLMService

    service = LLMService(FakeModels(), FakeAssignments())
    model = await service.create(
        LLMModelCreate(label="Router", provider="openai_compatible", model_name="m", base_url="https://a.example/v1", api_key="sk-1")
    )
    assert model.encrypted_api_key is not None
    moved = await service.update(model.id, LLMModelUpdate(base_url="https://b.example/v1"))
    assert moved.encrypted_api_key is None
    kept = await service.update(model.id, LLMModelUpdate(base_url="https://c.example/v1", api_key="sk-2"))
    assert kept.encrypted_api_key is not None
