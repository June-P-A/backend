import hmac

from fastmcp.server.auth import AccessToken, TokenVerifier


class ApiKeyVerifier(TokenVerifier):
    """Accepts one static API key as the bearer token and grants it a fixed set of scopes.

    Without a key every token is rejected, so a server built without configuration fails closed.
    """

    def __init__(self, api_key: str | None, scopes: list[str]) -> None:
        super().__init__()
        self._key = api_key.encode() if api_key else None
        self._scopes = list(scopes)

    async def verify_token(self, token: str) -> AccessToken | None:
        # compare_digest keeps the check constant-time; the key is never logged or echoed.
        if self._key is None or not hmac.compare_digest(token.encode(), self._key):
            return None
        return AccessToken(token=token, client_id="api-key", scopes=list(self._scopes))
