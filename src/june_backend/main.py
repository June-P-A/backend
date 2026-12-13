import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from june_backend import config
from june_backend.agent import agent_lifespan
from june_backend.db import close_db, connect_db
from june_backend.exceptions import register_exception_handlers
from june_backend.controllers.telegram_chat import TelegramChat
from june_backend.routes.calendar import router as calendar_router
from june_backend.routes.chat import router as chat_router
from june_backend.routes.finance import router as finance_router
from june_backend.routes.hooks import router as hooks_router
from june_backend.routes.integrations import router as integrations_router
from june_backend.routes.llm import router as llm_router
from june_backend.routes.note import router as note_router
from june_backend.routes.reminder import router as reminder_router
from june_backend.routes.thread import router as thread_router
from june_backend.security import BodySizeLimitMiddleware, ServiceKeyMiddleware, check_service_key
from june_backend.services.reminder import reminder_service
from june_backend.services.calendar_alerts import calendar_alert_service, deliver_calendar_alerts
from june_backend.services.reminder_delivery import deliver_reminders
from june_backend.services.telegram import telegram_service

# uvicorn only configures its own loggers; without this our INFO logs (e.g. the MCP audit trail) are dropped.
logging.basicConfig(
    level=logging.WARNING, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S"
)
logging.getLogger("june_backend").setLevel(logging.INFO)
# httpx logs each request's address at INFO, and Telegram's addresses contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await connect_db()
    telegram_tasks: list[asyncio.Task] = []
    try:
        async with agent_lifespan():
            if config.SERVERLESS:
                logger.info("Serverless: Telegram arrives by webhook, reminders and calendar alerts by /hooks/cron")
            elif telegram_service.configured:
                telegram_tasks = [
                    asyncio.create_task(deliver_reminders(reminder_service, telegram_service)),
                    asyncio.create_task(deliver_calendar_alerts(calendar_alert_service)),
                    asyncio.create_task(TelegramChat(telegram_service).poll_forever()),
                ]
            else:
                logger.warning("Telegram is not set up, so reminders will be saved but not sent, and you can't chat there")
            yield
    finally:
        for task in telegram_tasks:
            task.cancel()
        await close_db()


def _mcp_apps() -> dict:
    """The MCP servers to expose over HTTP, which needs an API key of a safe length."""
    key = config.MCP_API_KEY
    if not key:
        return {}
    if len(key) < config.MCP_API_KEY_MIN_LENGTH:
        logger.warning(
            "MCP_API_KEY is shorter than %d characters, so the MCP endpoints are disabled",
            config.MCP_API_KEY_MIN_LENGTH,
        )
        return {}
    # Imported here: FastMCP takes about a second to load, which a cold start only pays when the endpoints are on.
    from june_backend.mcp_server import SERVER_BUILDERS

    return {name: build(secured=True).http_app(path="/") for name, build in SERVER_BUILDERS.items()}


def _lifespan():
    if not mcp_apps:
        return lifespan
    from fastmcp.utilities.lifespan import combine_lifespans

    return combine_lifespans(lifespan, *(mcp_app.lifespan for mcp_app in mcp_apps.values()))


mcp_apps = _mcp_apps()

check_service_key(config.SERVICE_KEY, production=config.PRODUCTION)

app = FastAPI(
    title="June AI Backend",
    description="Backend for June AI",
    version="0.1.0",
    lifespan=_lifespan(),
    # The API description would show an attacker every route; in production it isn't served at all.
    docs_url=None if config.PRODUCTION else "/docs",
    redoc_url=None if config.PRODUCTION else "/redoc",
    openapi_url=None if config.PRODUCTION else "/openapi.json",
)

# Added last = runs first: oversized requests are refused before anything else reads them. Browsers never call
# this backend (the web app does, from its server), so there is no CORS.
app.add_middleware(ServiceKeyMiddleware, key=config.SERVICE_KEY)
app.add_middleware(BodySizeLimitMiddleware, limit=config.MAX_BODY_BYTES)
if config.PRODUCTION:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.ALLOWED_HOSTS)


@app.get("/health")
def health() -> dict[str, bool]:
    """For uptime checks. Says nothing else, and needs no key."""
    return {"ok": True}

register_exception_handlers(app)

API_PREFIX = "/api/v1"

app.include_router(chat_router, prefix=API_PREFIX, tags=["chat"])
for router in (
    finance_router,
    thread_router,
    llm_router,
    note_router,
    integrations_router,
    reminder_router,
    calendar_router,
):
    app.include_router(router, prefix=API_PREFIX)

app.include_router(hooks_router)

for name, mcp_app in mcp_apps.items():
    app.mount(f"/mcp/{name}", mcp_app)
