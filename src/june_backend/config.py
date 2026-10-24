import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
# Atlas onboarding writes its credentials to a separate, git-ignored file in the project root.
load_dotenv(Path(__file__).resolve().parents[2] / "atlas-credentials.env")


def _flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


MODEL = os.getenv("JUNE_MODEL", "qwen3.5:0.8b")
REASONING = _flag("JUNE_REASONING", True)
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL") or None
CORS_ORIGINS = _list("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
MONGODB_URI = os.getenv("MONGODB_URI") or None
MONGODB_DB = os.getenv("MONGODB_DB", "june_ai")

# Trace of each agent run in the logs: off (errors only), summary, or full (includes prompts, tool arguments
# and results, which is personal financial data).
AGENT_TRACE = os.getenv("JUNE_AGENT_TRACE", "summary").strip().lower()
if AGENT_TRACE not in {"off", "summary", "full"}:
    AGENT_TRACE = "summary"
AGENT_TRACE_MAX_CHARS = int(os.getenv("JUNE_AGENT_TRACE_MAX_CHARS", "1500"))
AGENT_TRACE_FILE = os.getenv("JUNE_AGENT_TRACE_FILE") or None

# MCP servers. The HTTP endpoints at /mcp/<name> are only mounted when a long enough key is set.
MCP_API_KEY = os.getenv("MCP_API_KEY") or None
MCP_API_KEY_MIN_LENGTH = 32
MCP_API_KEY_SCOPES = _list("MCP_API_KEY_SCOPES", "finance:read,finance:write")
# Tools the in-app agent may use ("*" = every tool that needs no confirmation).
MCP_AGENT_TOOLS = _list(
    "MCP_AGENT_TOOLS",
    "list_money_sources,list_cards,list_categories,search_transactions,get_transaction,"
    "get_summary,get_monthly_cashflow,get_spending_by_category,record_transaction",
)
