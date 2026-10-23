from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from june_backend import config
from june_backend.routes.chat import router as chat_router

app = FastAPI(title="June AI Backend", description="Backend for June AI", version="0.1.0")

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

app.include_router(chat_router, prefix="/api/v1", tags=["chat"])
