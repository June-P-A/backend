from june_backend.services.google_auth import google_auth_service


def login_url() -> str:
    return google_auth_service.start_login()


async def finish_login(code: str, state: str) -> None:
    await google_auth_service.finish_login(code, state)


async def status() -> dict[str, bool]:
    return {"configured": google_auth_service.configured, "connected": await google_auth_service.is_connected()}


async def disconnect() -> None:
    await google_auth_service.disconnect()
