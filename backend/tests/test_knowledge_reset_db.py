"""The eval harness's reset_db() must not touch the knowledge tables (separate metadata)."""
from pathlib import Path

import pytest
from sqlalchemy import func, select

from database.knowledge_models import KbChunk, KbDocument, KbIngestRun
from database.session import AsyncSessionLocal
from knowledge.ingest import ingest_corpus

pytestmark = pytest.mark.usefixtures("clean_kb")


async def kb_counts() -> tuple[int, int, int]:
    """Row counts of kb_documents, kb_chunks, kb_ingest_runs."""
    counts = []
    async with AsyncSessionLocal() as session:
        for model in (KbDocument, KbChunk, KbIngestRun):
            counts.append((await session.execute(select(func.count()).select_from(model))).scalar_one())
    return tuple(counts)


async def test_reset_db_leaves_knowledge_tables_intact(fixture_corpus: Path) -> None:
    """safety.reset_db([]) drops and recreates Base tables only; kb_* rows survive."""
    from evals import safety

    await ingest_corpus(fixture_corpus)
    before = await kb_counts()
    assert all(n > 0 for n in before)

    await safety.reset_db([])

    assert await kb_counts() == before
