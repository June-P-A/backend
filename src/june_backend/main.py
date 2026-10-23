from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from june_backend import config
from june_backend.db import close_db, connect_db
from june_backend.exceptions import register_exception_handlers
from june_backend.routes.chat import router as chat_router
from june_backend.routes.finance import router as finance_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    await connect_db()
    yield
    await close_db()


app = FastAPI(
    title="June AI Backend",
    description="Backend for June AI",
    version="0.1.0",
    lifespan=lifespan,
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
