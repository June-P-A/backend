from datetime import datetime

from june_backend.models.google_credential import GoogleCredential, GoogleLogin


class GoogleCredentialRepository:
    async def get(self) -> GoogleCredential | None:
        return await GoogleCredential.get("primary")

    async def save(self, credential: GoogleCredential) -> GoogleCredential:
        return await credential.save()

    async def delete(self) -> None:
        credential = await self.get()
        if credential is not None:
            await credential.delete()

    async def add_login(self, login: GoogleLogin) -> None:
        await login.insert()

    async def take_login(self, login_id: str) -> tuple[str, datetime] | None:
        """The login's PKCE verifier and expiry, removed in the same step, so it can be finished only once."""
        found = await GoogleLogin.get_pymongo_collection().find_one_and_delete({"_id": login_id})
        return (found["code_verifier"], found["expires_at"]) if found else None
