import os

from dotenv import load_dotenv

load_dotenv()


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
