import logging
import os
from datetime import UTC, datetime, time, tzinfo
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
# Google sends the user back to the June web app, which checks the login and hands the code to this backend.
GOOGLE_REDIRECT_URI = os.getenv(
    "GOOGLE_REDIRECT_URI", "http://localhost:3000/api/integrations/google/callback"
)

# Reminders are sent to this Telegram chat by this bot. Without both, reminders are saved but never sent.
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or None
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID") or None


AGENDA_DEFAULT = time(7, 0)


def agenda_time(value: str | None) -> time:
    """A time of day written as people write it: 07:00, 7:00, 07.00, 7.30 or 7. Anything else means the default,
    because a typo here must not stop the whole app from starting."""
    if not value or not value.strip():
        return AGENDA_DEFAULT
    hour, _, minute = value.strip().replace(".", ":").partition(":")
    try:
        return time(int(hour), int(minute or 0))
    except ValueError:
        logging.getLogger(__name__).warning("CALENDAR_AGENDA_TIME=%r is not a time like 07:00; using 07:00", value)
        return AGENDA_DEFAULT


# When the day's calendar agenda is sent to Telegram, on the user's clock (JUNE_TIMEZONE). Events also get an alert
# at the times their own Google reminders say.
CALENDAR_AGENDA_TIME = agenda_time(os.getenv("CALENDAR_AGENDA_TIME"))

# On Vercel (which sets VERCEL=1) the app only runs while it answers a request, so nothing can run in the
# background: Telegram calls a webhook instead of being polled, and a scheduler calls /hooks/cron for reminders.
SERVERLESS = bool(os.getenv("VERCEL"))
HOOK_SECRET_MIN_LENGTH = 32


def _secret(name: str) -> str | None:
    """A secret that guards a public hook; too short counts as not set, so the hook stays off."""
    value = os.getenv(name) or None
    return value if value and len(value) >= HOOK_SECRET_MIN_LENGTH else None


# Telegram sends this back with every webhook call (setWebhook's secret_token).
TELEGRAM_WEBHOOK_SECRET = _secret("TELEGRAM_WEBHOOK_SECRET")
# What the scheduler sends as "Authorization: Bearer ..." to /hooks/cron. The same name Vercel Cron uses.
CRON_SECRET = _secret("CRON_SECRET")
MONGODB_URI = os.getenv("MONGODB_URI") or None
MONGODB_DB = os.getenv("MONGODB_DB", "june_ai")

# "production" hides the API docs, requires the service key and turns tracing off by default (see SECURITY.md).
# A serverless deploy is public by nature, so it always counts as production, whatever JUNE_ENV says.
ENV = os.getenv("JUNE_ENV", "development").strip().lower()
PRODUCTION = ENV == "production" or SERVERLESS

# LangChain can send every prompt to LangSmith when these are set anywhere in the environment. June never
# does that unless they are set on purpose.
for _name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
    os.environ.setdefault(_name, "false")

# Trace of each agent run in the logs: off (errors only), summary, or full (includes prompts, tool arguments
# and results, which is personal financial data).
# Off by default in production; a summary never includes what the user wrote.
AGENT_TRACE = os.getenv("JUNE_AGENT_TRACE", "off" if PRODUCTION else "summary").strip().lower()
if AGENT_TRACE not in {"off", "summary", "full"}:
    AGENT_TRACE = "summary"
AGENT_TRACE_MAX_CHARS = int(os.getenv("JUNE_AGENT_TRACE_MAX_CHARS", "1500"))
AGENT_TRACE_FILE = os.getenv("JUNE_AGENT_TRACE_FILE") or None

# Only June's web app may call the REST API: every request must carry this key (see `security.py`).
SERVICE_KEY = os.getenv("JUNE_SERVICE_KEY") or None
SERVICE_KEY_MIN_LENGTH = 32
# Host names the backend answers to in production (comma-separated), e.g. "backend,localhost".
ALLOWED_HOSTS = _list("JUNE_ALLOWED_HOSTS", "localhost,127.0.0.1")
# On Vercel the deploy's own addresses always count (Vercel sets these), so it answers without extra setup.
ALLOWED_HOSTS += [
    host for name in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_URL") if (host := os.getenv(name)) and SERVERLESS
]
# Largest request body accepted, in bytes.
MAX_BODY_BYTES = int(os.getenv("JUNE_MAX_BODY_BYTES", str(1024 * 1024)))

# MCP servers. The HTTP endpoints at /mcp/<name> are only mounted when a long enough key is set.
MCP_API_KEY = os.getenv("MCP_API_KEY") or None
MCP_API_KEY_MIN_LENGTH = 32
MCP_API_KEY_SCOPES = _list("MCP_API_KEY_SCOPES", "finance:read,finance:write")
