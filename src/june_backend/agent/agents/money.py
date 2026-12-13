from collections.abc import Sequence
from typing import Any

from langchain.agents import create_agent
from langchain_core.tools import BaseTool

from june_backend.agent.middleware import AgentModelMiddleware, instructions, privacy, run_limits, tool_safety
from june_backend.agent.models import NO_MODEL
from june_backend.agent.tools import approvals, ask_agent
from june_backend.models.llm import AgentName

# What this agent may use from the finance MCP server: everything except what only outside clients should do.
# Reads and recording (a transaction or a transfer) run straight away. Other changes need the user's approval
# first, and deleting or deactivating asks for confirmation (see `approvals`).
TOOLS = (
    "list_money_sources",
    "get_source_statement",
    "list_categories",
    "search_transactions",
    "get_transaction",
    "get_summary",
    "get_monthly_cashflow",
    "get_spending_by_category",
    "record_transaction",
    "record_transfer",
    "update_transaction",
    "delete_transaction",
    "create_money_source",
    "update_money_source",
    "deactivate_money_source",
    "create_category",
    "update_category",
    "deactivate_category",
)

# Recording is how this agent is usually used, it can be edited afterwards, and the UI shows it: no approval.
_WITHOUT_APPROVAL = ("record_transaction", "record_transfer")

_ASK = (
    "Ask the Money Manager to look something up, record something or change something about the user's money: "
    "accounts and their bank details, categories, balances, an account's statement, spending, income, transactions or "
    "transfers between the user's own accounts. The app asks the user to approve "
    "changes and deletions, so do not ask for confirmation in the task. It cannot see this conversation, so write the task "
    "with everything it needs, including exact dates and amounts. Returns its answer as text."
)


def build_money_agent(tools: Sequence[BaseTool]) -> Any:
    return create_agent(
        NO_MODEL,
        tools=list(tools),
        middleware=[
            AgentModelMiddleware(AgentName.MONEY),
            instructions("money"),
            *approvals(tools, without=_WITHOUT_APPROVAL),  # before tool_safety, so it wraps it
            *tool_safety(),
            *run_limits(model_calls=12, tool_calls=12),
            *privacy(),  # last: it sees exactly what is sent
        ],
        name="money",
    )


def ask_money_manager(agent: Any) -> BaseTool:
    return ask_agent("ask_money_manager", _ASK, agent)
