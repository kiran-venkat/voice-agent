"""Four strategies in one kb_chunks table: a strategy-filtered top-k must still return k rows.

pgvector applies WHERE filters after the HNSW scan (plan, trap 5). With four strategies each is
only ~15-40% of the rows, so a plain HNSW scan with ef_search=40 can come back short. store sets
`hnsw.iterative_scan = relaxed_order`; this test checks k rows per strategy in both the exact
(seqscan) and the forced-HNSW mode, and a negative control shows the filter does starve the scan
when iterative scan is off.
"""
import pytest
from sqlalchemy import select, text

from database.knowledge_models import KbChunk
from database.session import AsyncSessionLocal
from knowledge import embeddings, store
from knowledge.chunking import STRATEGIES
from knowledge.ingest import DEFAULT_CORPUS, ingest_corpus

pytestmark = pytest.mark.usefixtures("clean_kb")

K = 10
QUESTIONS = ["how much does a physio first visit cost", "can I park at the clinic",
             "what happens if I miss my appointment"]


async def strategy_of(chunk_ids: list) -> set[str]:
    """Strategies of the given chunk ids."""
    async with AsyncSessionLocal() as session:
        rows = await session.execute(select(KbChunk.strategy).where(KbChunk.id.in_(chunk_ids)))
        return set(rows.scalars())


async def test_filtered_search_returns_k_rows_per_strategy_in_both_modes() -> None:
    """Every strategy, exact and forced HNSW (EXPLAIN-verified): exactly k rows, all of it."""
    await ingest_corpus(DEFAULT_CORPUS)
    for question in QUESTIONS:
        vec = await embeddings.aembed_query(question)
        for strategy in STRATEGIES:
            for index in ("exact", "hnsw"):
                rows, access, _ = await store.vector_search_index_mode(vec, K, strategy, index)
                assert access == ("seqscan" if index == "exact" else "hnsw")
                assert len(rows) == K, (question, strategy, index)
                assert await strategy_of([r.chunk_id for r in rows]) == {strategy}
            assert len(await store.vector_search(vec, K, strategy)) == K


async def test_without_iterative_scan_the_filter_starves_hnsw() -> None:
    """Negative control: HNSW forced, iterative scan off, ef_search=k -> fewer than k rows for
    the smallest strategy. This is the failure the iterative scan setting prevents."""
    await ingest_corpus(DEFAULT_CORPUS)
    vec = await embeddings.aembed_query(QUESTIONS[0])
    stmt = store._vector_search_stmt(vec, K, "fixed")
    async with AsyncSessionLocal() as session, session.begin():
        for setting in ("hnsw.iterative_scan = off", f"hnsw.ef_search = {K}", "enable_seqscan = off",
                        "enable_bitmapscan = off", "enable_sort = off"):
            await session.execute(text(f"SET LOCAL {setting}"))
        rows = (await session.execute(stmt)).all()
    assert len(rows) < K
