def main() -> None:
    """Entry point for `uv run june-backend`."""
    import uvicorn

    uvicorn.run("june_backend.main:app", host="127.0.0.1", port=8000)
