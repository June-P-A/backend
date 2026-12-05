"""Vercel entrypoint. Vercel runs the source folder without installing the project, so `src/` has to be put on
the import path before `june_backend` can be imported."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from june_backend.main import app  # noqa: E402

__all__ = ["app"]
