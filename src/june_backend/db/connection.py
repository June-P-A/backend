import logging

from beanie import init_beanie
from pymongo import AsyncMongoClient

from june_backend import config
from june_backend.models import DOCUMENT_MODELS

logger = logging.getLogger(__name__)

_client: AsyncMongoClient | None = None
_indexes_ensured = False


async def connect_db() -> None:
    """Open the MongoDB client and register the Beanie documents.

    On Vercel the indexes are not checked here: that is a round trip per collection on every cold start, which
    the user waits for. `/hooks/cron` makes sure of them instead (see `ensure_indexes`).
    """
    global _client, _indexes_ensured
    if not config.MONGODB_URI:
        raise RuntimeError("MONGODB_URI is not set (see .env.example)")

    _client = AsyncMongoClient(config.MONGODB_URI, uuidRepresentation="standard", tz_aware=True)
    await init_beanie(
        database=_client[config.MONGODB_DB], document_models=DOCUMENT_MODELS, skip_indexes=config.SERVERLESS
    )
    _indexes_ensured = not config.SERVERLESS
    logger.info("Connected to MongoDB database %r", config.MONGODB_DB)


async def ensure_indexes() -> bool:
    """Create any missing index, once per process. True if it did the work on this call."""
    global _indexes_ensured
    if _indexes_ensured:
        return False
    await init_beanie(database=get_client()[config.MONGODB_DB], document_models=DOCUMENT_MODELS)
    _indexes_ensured = True
    logger.info("MongoDB indexes are in place")
    return True


def get_client() -> AsyncMongoClient:
    if _client is None:
        raise RuntimeError("Database is not connected; call connect_db() first")
    return _client


async def close_db() -> None:
    global _client, _indexes_ensured
    if _client is not None:
        await _client.close()
        _client = None
    _indexes_ensured = False
