"""Vercel entrypoint: serves the FastAPI app in backend/main.py as one Python function.

backend/ modules import each other as top-level packages (`from config import settings`),
so backend/ goes on sys.path first. Configured by pyproject.toml ([tool.vercel]) and
vercel.json; see docs/deploy.md.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

from main import app  # noqa: E402

__all__ = ["app"]
