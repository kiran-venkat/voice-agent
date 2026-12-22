"""Lexical (Postgres FTS, not BM25) and hybrid search against the test database.

Covers the OR query builder on awkward input, the empty-tsquery case, hybrid == vector when
lexical finds nothing, filtered queries returning k rows, the GIN index on a forced plan,
and the idempotent tsv migration.
"""
import pytest
from sqlalchemy import func, select, text

from database.knowledge_models import TSV_GIN_INDEX, KbChunk, KbDocument
from database.session import AsyncSessionLocal, create_tables
from knowledge import embeddings, store
from knowledge.ingest import DEFAULT_CORPUS, ingest_corpus
from knowledge.retrieve import hybrid_search, lexical_search_timed, vector_search_timed

pytestmark = pytest.mark.usefixtures("clean_kb")

STRATEGY = "section_min"
K = 10


async def or_query(question: str) -> str:
    """The OR tsquery the lexical search builds for this text, as Postgres prints it."""
    async with AsyncSessionLocal() as session:
        sql = text(f"SELECT ({store.lexical_query_sql('or')})::text")
        return (await session.execute(sql, {"q": question})).scalar_one()


@pytest.mark.parametrize("question, expected", [
    ("the of and is it", ""),  # stopwords only
    ("?!... --- ;;", ""),  # punctuation only
    ("$160", "'160'"),  # the dollar sign is dropped; matches the fee row's '160'
    ("I'm late", "'m' | 'late'"),  # apostrophe splits; 'm' survives as a lexeme
    ("physio & fees | !x", "'physio' | 'fee' | 'x'"),  # tsquery operators in user text are just text
])
async def test_or_query_builder(question: str, expected: str) -> None:
    """User text only reaches SQL through plainto_tsquery; ' & ' is rewritten to ' | '."""
    assert await or_query(question) == expected


async def test_sql_ish_text_is_only_words() -> None:
    """A quote-and-drop string becomes lexemes; the table is still there afterwards."""
    assert await or_query("'; drop table kb_chunks; --") == "'drop' | 'tabl' | 'kb' | 'chunk'"
    async with AsyncSessionLocal() as session:
        assert (await session.execute(select(func.count()).select_from(KbChunk))).scalar_one() == 0


async def test_lexical_search_on_awkward_queries() -> None:
    """Empty tsquery returns [] without error; '$160' finds the fee row; AND is stricter than OR."""
    await ingest_corpus(DEFAULT_CORPUS)
    for q in ("the of and is it", "?!...", "", "'; drop table kb_chunks; --"):
        for form in ("and", "or"):
            assert (await lexical_search_timed(q, K, STRATEGY, form)).hits == [], (q, form)
    hits = (await lexical_search_timed("$160", K, STRATEGY, "or")).hits
    assert hits and "$160" in hits[0].text
    q = "how much does a physiotherapy initial assessment cost"
    and_hits = (await lexical_search_timed(q, K, STRATEGY, "and")).hits
    or_hits = (await lexical_search_timed(q, K, STRATEGY, "or")).hits
    assert len(and_hits) <= len(or_hits) == K
    assert [h.lexical_rank for h in or_hits] == list(range(1, K + 1))


async def test_hybrid_with_empty_lexical_equals_vector_only() -> None:
    """A stopwords-only question has no lexemes: hybrid returns the vector top-k unchanged."""
    await ingest_corpus(DEFAULT_CORPUS)
    q = "what is it that you do"
    assert (await lexical_search_timed(q, K, STRATEGY)).hits == []
    vec = await vector_search_timed(q, K, STRATEGY)
    hyb = await hybrid_search(q, K, STRATEGY)
    assert [h.chunk_id for h in hyb.hits] == [h.chunk_id for h in vec.hits]
    assert [h.cosine for h in hyb.hits] == pytest.approx([h.score for h in vec.hits])
    assert all(h.lexical_rank is None and h.vector_rank == h.rank for h in hyb.hits)


async def available(topics: set[str]) -> int:
    """Searchable section_min chunks inside these topics."""
    async with AsyncSessionLocal() as session:
        stmt = (select(func.count()).select_from(KbChunk).join(KbDocument, KbDocument.id == KbChunk.document_id)
                .where(KbChunk.strategy == STRATEGY, KbDocument.is_active, ~KbChunk.quarantined,
                       KbDocument.topic.in_(topics)))
        return (await session.execute(stmt)).scalar_one()


async def test_filtered_lexical_and_hybrid_return_k_rows() -> None:
    """With a topic filter and >= k matching chunks, lexical and hybrid (exact and forced HNSW)
    return exactly k rows, all inside the topics."""
    await ingest_corpus(DEFAULT_CORPUS)
    topics = {"policies", "pricing"}
    assert await available(topics) >= 2 * K
    q = "what is the fee for a missed appointment or a late cancellation for a patient visit"
    lex = (await lexical_search_timed(q, K, STRATEGY, "or", topics)).hits
    assert len(lex) == K
    for index in (None, "exact", "hnsw"):
        hyb = await hybrid_search(q, K, STRATEGY, "or", topics, index=index)
        assert len(hyb.hits) == K, index
        assert {h.source_path for h in hyb.hits} <= await paths_in(topics)
        if index == "hnsw":
            assert hyb.access_path == "hnsw"
        elif index == "exact":
            assert hyb.access_path not in ("hnsw", "unknown", None)
    vec = await embeddings.aembed_query(q)
    rows = await store.vector_search(vec, K, STRATEGY, topics)
    assert len(rows) == K


async def paths_in(topics: set[str]) -> set[str]:
    """source_paths of active docs in these topics."""
    async with AsyncSessionLocal() as session:
        rows = await session.execute(select(KbDocument.source_path).where(KbDocument.topic.in_(topics)))
        return set(rows.scalars())


async def test_gin_index_on_forced_plan() -> None:
    """The lexical query can read kb_chunks through the tsv GIN index (forced plan).

    Postgres has no index hints, and on a freshly built 273-row table the planner prefers the
    btrees that cover `strategy` (kb_chunks_strategy, then the unique constraint) plus a recheck.
    So, in the test DB only and inside a transaction that is rolled back, both are removed and
    seqscans are off; a query that could not use GIN would fall back to the disabled seqscan.
    (The eval DB, whose table has been rewritten by past ingests, picks GIN even unforced.)
    """
    await ingest_corpus(DEFAULT_CORPUS)
    for form in ("and", "or"):
        stmt, params = store._lexical_stmt("late cancellation fee", K, STRATEGY, form, None, None)
        async with AsyncSessionLocal() as session:
            await session.execute(text("DROP INDEX kb_chunks_strategy"))
            await session.execute(text(
                "ALTER TABLE kb_chunks DROP CONSTRAINT kb_chunks_document_id_strategy_chunk_index_key"))
            await session.execute(text("SET LOCAL enable_seqscan = off"))
            plan = (await session.execute(text("EXPLAIN (FORMAT JSON) " + stmt.text), params)).scalar_one()
            await session.rollback()
        nodes = store._plan_nodes(plan[0]["Plan"])
        assert store.uses_gin_index(plan[0]["Plan"]), [(n.get("Node Type"), n.get("Index Name")) for n in nodes]
    async with AsyncSessionLocal() as session:  # the rollback restored both btrees
        n = await session.execute(text("SELECT count(*) FROM pg_indexes WHERE tablename = 'kb_chunks' AND "
                                       "indexname IN ('kb_chunks_strategy', "
                                       "'kb_chunks_document_id_strategy_chunk_index_key')"))
        assert n.scalar_one() == 2


async def test_tsv_migration_is_idempotent() -> None:
    """create_tables (create_all + migrations) runs twice; tsv and its GIN index exist once."""
    await create_tables()
    await create_tables()
    async with AsyncSessionLocal() as session:
        col = (await session.execute(text(
            "SELECT generation_expression FROM information_schema.columns "
            "WHERE table_name = 'kb_chunks' AND column_name = 'tsv'"))).scalar_one()
        idx = (await session.execute(text(
            "SELECT count(*) FROM pg_indexes WHERE tablename = 'kb_chunks' AND indexname = :n"),
            {"n": TSV_GIN_INDEX})).scalar_one()
    assert "to_tsvector('english'" in col and "heading_path" in col
    assert idx == 1
