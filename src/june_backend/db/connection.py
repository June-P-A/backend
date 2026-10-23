import logging

from beanie import init_beanie
from pymongo import AsyncMongoClient

from june_backend import config
from june_backend.models.finance import DOCUMENT_MODELS

logger = logging.getLogger(__name__)

_client: AsyncMongoClient | None = None


async def connect_db() -> None:
    """Open the MongoDB client and register the Beanie documents."""
    global _client
    if not config.MONGODB_URI:
        raise RuntimeError("MONGODB_URI is not set (see .env.example)")

    _client = AsyncMongoClient(config.MONGODB_URI, uuidRepresentation="standard", tz_aware=True)
    await init_beanie(database=_client[config.MONGODB_DB], document_models=DOCUMENT_MODELS)
    logger.info("Connected to MongoDB database %r", config.MONGODB_DB)


def get_client() -> AsyncMongoClient:
    if _client is None:
        raise RuntimeError("Database is not connected; call connect_db() first")
    return _client


async def close_db() -> None:
    global _client
    if _client is not None:
        await _client.close()
        _client = None
