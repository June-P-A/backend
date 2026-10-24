import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastmcp.utilities.lifespan import combine_lifespans

from june_backend import config
from june_backend.agent import agent_lifespan
from june_backend.db import close_db, connect_db
from june_backend.exceptions import register_exception_handlers
from june_backend.mcp_server import SERVER_BUILDERS
from june_backend.routes.chat import router as chat_router
from june_backend.routes.finance import router as finance_router

# uvicorn only configures its own loggers; without this our INFO logs (e.g. the MCP audit trail) are dropped.
logging.basicConfig(
    level=logging.WARNING, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S"
)
logging.getLogger("june_backend").setLevel(logging.INFO)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await connect_db()
    try:
        async with agent_lifespan():
            yield
    finally:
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
    return {name: build(secured=True).http_app(path="/") for name, build in SERVER_BUILDERS.items()}


mcp_apps = _mcp_apps()

app = FastAPI(
    title="June AI Backend",
    description="Backend for June AI",
    version="0.1.0",
    lifespan=combine_lifespans(lifespan, *(mcp_app.lifespan for mcp_app in mcp_apps.values())),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["x-vercel-ai-ui-message-stream"],
)


@app.get("/")
def read_root():
    return {"Hello": "World"}

register_exception_handlers(app)

app.include_router(chat_router, prefix="/api/v1", tags=["chat"])
app.include_router(finance_router, prefix="/api/v1")

for name, mcp_app in mcp_apps.items():
    app.mount(f"/mcp/{name}", mcp_app)
