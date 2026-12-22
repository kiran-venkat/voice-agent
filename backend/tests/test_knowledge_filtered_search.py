"""Four strategies in one kb_chunks table: a strategy-filtered top-k must still return k rows.

pgvector applies WHERE filters after the HNSW scan (plan, trap 5). With four strategies each is
only ~15-40% of the rows, so a plain HNSW scan with ef_search=40 can come back short. store sets
`hnsw.iterative_scan = relaxed_order`; this test checks k rows per strategy in both the exact
(seqscan) and the forced-HNSW mode, and a negative control shows the filter does starve the scan
when iterative scan is off.

The exact-mode `seqscan` check relies on fresh planner statistics: ingest runs ANALYZE (slice 6
fix-up, item 4); before that the check failed whenever autovacuum had last analyzed a skewed table.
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


async def test_exact_mode_is_a_seqscan_even_after_stale_statistics() -> None:
    """Regression (slice 6 fix-up, item 4): TRUNCATE keeps pg_statistic, so statistics from a
    skewed earlier table (here: only `section` rows) made the planner read the other strategies
    through the `strategy` btree until autovacuum re-analyzed. Ingest now runs ANALYZE, so the
    exact mode is a sequential scan for every strategy whatever autovacuum last saw."""
    from database.session import engine

    await ingest_corpus(DEFAULT_CORPUS)
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(text("DELETE FROM kb_chunks WHERE strategy <> 'section'"))
        await conn.execute(text("ANALYZE kb_chunks"))
        await conn.execute(text("TRUNCATE kb_chunks, kb_documents, kb_ingest_runs"))
    await ingest_corpus(DEFAULT_CORPUS)
    vec = await embeddings.aembed_query(QUESTIONS[0])
    for strategy in STRATEGIES:
        rows, access, _ = await store.vector_search_index_mode(vec, K, strategy, "exact")
        assert access == "seqscan", strategy
        assert len(rows) == K
