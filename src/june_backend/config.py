import os
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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


# The first model is created from these on startup; after that models are managed through the API.
MODEL = os.getenv("JUNE_MODEL", "qwen3.5:0.8b")
REASONING = _flag("JUNE_REASONING", True)
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL") or None
# Encrypts the API keys saved for hosted models. Without it, only models that need no key can be added.
TOKEN_KEY = os.getenv("JUNE_TOKEN_KEY") or None
# DeepSeek models with no saved key use this one, so the key can live in .env instead of the database.
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY") or None
CORS_ORIGINS = _list("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")


def _timezone() -> ZoneInfo | None:
    name = os.getenv("JUNE_TIMEZONE")
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise RuntimeError(f"JUNE_TIMEZONE={name!r} is not a timezone name, e.g. Asia/Colombo") from None


# What "today" means to the agents. None = this computer's own time zone. Dates are stored in UTC either way.
TIMEZONE = _timezone()


def local_timezone() -> tzinfo:
    """The time zone people mean when they say "3pm": `JUNE_TIMEZONE`, else this computer's."""
    return TIMEZONE or datetime.now().astimezone().tzinfo or UTC


# Google Calendar. Create an OAuth client (type "Web application") in Google Cloud and add the redirect address below
# to its authorized redirect URIs. Without a client id and secret the Task Manager says Calendar isn't set up.
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID") or None
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET") or None
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/api/v1/integrations/google/callback")

# Reminders are sent to this Telegram chat by this bot. Without both, reminders are saved but never sent.
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or None
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID") or None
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
