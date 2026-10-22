from fastapi import FastAPI
from june_backend.routes.chat import router as chat_router

app = FastAPI(title="June AI Backend", description="Backend for June AI", version="0.1.0")


@app.get("/")
def read_root():
    return {"Hello": "World"}

app.include_router(chat_router, prefix="/api/v1", tags=["chat"])

