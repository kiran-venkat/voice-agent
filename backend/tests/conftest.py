"""Pytest setup: point every test at the test database before any app module is imported.

Same rule as evals/safety.py: DATABASE_URL comes from EVAL_DATABASE_URL (default
voice_agent_test), and the run stops if the database name does not contain "test".
"""
import os
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import pytest

from evals.safety import TEST_DB_DEFAULT, UNUSED_REQUIRED

os.environ["DATABASE_URL"] = os.environ.get("EVAL_DATABASE_URL", TEST_DB_DEFAULT)
os.environ["APP_ENV"] = "test"  # turns off SQL echo
for _name in UNUSED_REQUIRED:
    os.environ.setdefault(_name, "unused-in-tests")

_db_name = urlparse(os.environ["DATABASE_URL"]).path.lstrip("/")
if "test" not in _db_name:
    pytest.exit(f"Refusing to run: database '{_db_name}' does not contain 'test'.", returncode=2)

FIXTURE_CORPUS = Path(__file__).resolve().parent / "fixtures" / "knowledge_corpus"


@pytest.fixture(scope="session")
async def kb_tables() -> AsyncIterator[None]:
    """Create the vector extension and all tables once; dispose the engine at the end."""
    from database.session import create_tables, engine

    await create_tables()
    yield
    await engine.dispose()


@pytest.fixture
async def clean_kb(kb_tables: None) -> None:
    """Empty the knowledge tables (test database only) before a test."""
    from sqlalchemy import text

    from database.session import engine

    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE kb_chunks, kb_documents, kb_ingest_runs"))


@pytest.fixture
def fixture_corpus(tmp_path: Path) -> Path:
    """A writable copy of the small fixture corpus."""
    dest = tmp_path / "corpus"
    shutil.copytree(FIXTURE_CORPUS, dest)
    return dest
