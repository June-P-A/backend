"""Encryption for secrets saved in the database (model API keys), using the key in `JUNE_TOKEN_KEY`."""

from cryptography.fernet import Fernet, InvalidToken

from june_backend import config
from june_backend.exceptions import BusinessRuleError

_HOW_TO_MAKE_A_KEY = 'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'


def _fernet() -> Fernet:
    if not config.TOKEN_KEY:
        raise BusinessRuleError(f"Set JUNE_TOKEN_KEY before saving an API key. Make one with: {_HOW_TO_MAKE_A_KEY}")
    try:
        return Fernet(config.TOKEN_KEY)
    except ValueError:
        raise BusinessRuleError(f"JUNE_TOKEN_KEY is not a valid key. Make one with: {_HOW_TO_MAKE_A_KEY}") from None


def encrypt(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise BusinessRuleError(
            "The saved API key can't be read with the current JUNE_TOKEN_KEY. Enter the key again."
        ) from None
