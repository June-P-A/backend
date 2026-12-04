from june_backend.models.google_credential import GoogleCredential


class GoogleCredentialRepository:
    async def get(self) -> GoogleCredential | None:
        return await GoogleCredential.get("primary")

    async def save(self, credential: GoogleCredential) -> GoogleCredential:
        return await credential.save()

    async def delete(self) -> None:
        credential = await self.get()
        if credential is not None:
            await credential.delete()
