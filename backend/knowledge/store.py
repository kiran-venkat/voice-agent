"""Async database access for the knowledge tables (kb_documents, kb_chunks, kb_ingest_runs)."""
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone

from pgvector.sqlalchemy import Vector
from sqlalchemy import Select, TextClause, bindparam, delete, func, select, text, update
from sqlalchemy.dialects import postgresql

from database.knowledge_models import EMBEDDING_DIM, TSV_CONFIG, TSV_GIN_INDEX, KbChunk, KbDocument, KbIngestRun
from database.session import AsyncSessionLocal
from knowledge import injection
from knowledge.chunking import Chunk
from knowledge.loaders import Document

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DocState:
    """What the database knows about one document, for the ingest diff."""

    id: uuid.UUID
    source_path: str
    content_hash: str
    version: int
    is_active: bool
    supersedes: str | None


@dataclass(frozen=True)
class SearchRow:
    """One vector-search result row."""

    chunk_id: uuid.UUID
    source_path: str
    title: str
    heading_path: str
    version: int
    effective_date: date | None
    score: float
    text: str


async def load_doc_states() -> dict[str, DocState]:
    """Every document row keyed by source_path."""
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(KbDocument))).scalars().all()
    return {
        r.source_path: DocState(r.id, r.source_path, r.content_hash, r.version, r.is_active, r.supersedes)
        for r in rows
    }


async def current_strategies(document_id: uuid.UUID, embedding_model: str) -> set[str]:
    """Strategies for which the doc has chunks, all embedded with this model."""
    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(
                    KbChunk.strategy,
                    func.count().filter(KbChunk.embedding_model != embedding_model),
                )
                .where(KbChunk.document_id == document_id)
                .group_by(KbChunk.strategy)
            )
        ).all()
    return {strategy for strategy, stale in rows if stale == 0}


async def chunks_are_current(document_id: uuid.UUID, strategy: str, embedding_model: str) -> bool:
    """True when the doc has chunks for this strategy and all were embedded with this model."""
    return strategy in await current_strategies(document_id, embedding_model)


@dataclass(frozen=True)
class StrategyChunks:
    """The chunks of one strategy for one document, with their embeddings (same order)."""

    chunks: list[Chunk]
    embeddings: list[list[float]]


async def write_document(
    doc: Document,
    by_strategy: dict[str, StrategyChunks],
    embedding_model: str,
    existing: DocState | None,
) -> int:
    """Upsert the document row and replace its chunks in ONE transaction; returns its version.

    A content change bumps the version and drops the chunks of every strategy (all are stale);
    the caller must then pass every configured strategy, so they are all rebuilt together.
    The same content (a model change, a new strategy, --force) replaces only the strategies
    passed. If anything fails, the transaction rolls back and the old row and chunks stay.
    """
    for strategy, sc in by_strategy.items():
        if len(sc.chunks) != len(sc.embeddings):
            raise ValueError(f"{doc.source_path} [{strategy}]: {len(sc.chunks)} chunks "
                             f"but {len(sc.embeddings)} embeddings")
    content_changed = existing is None or existing.content_hash != doc.content_hash
    fields = {
        "title": doc.title,
        "topic": doc.topic,
        "authority": doc.authority,
        "doc_type": doc.doc_type,
        "content_hash": doc.content_hash,
        "effective_date": doc.effective_date,
        "supersedes": doc.supersedes,
        "ingested_at": datetime.now(timezone.utc),
    }
    async with AsyncSessionLocal() as session, session.begin():
        if existing is None:
            doc_id, version = uuid.uuid4(), 1
            session.add(KbDocument(id=doc_id, source_path=doc.source_path, version=1, **fields))
            await session.flush()
        else:
            doc_id = existing.id
            version = existing.version + 1 if content_changed else existing.version
            await session.execute(
                update(KbDocument).where(KbDocument.id == doc_id).values(version=version, **fields)
            )
            stale = delete(KbChunk).where(KbChunk.document_id == doc_id)
            if not content_changed:
                stale = stale.where(KbChunk.strategy.in_(list(by_strategy)))
            await session.execute(stale)
        session.add_all(
            KbChunk(
                document_id=doc_id,
                strategy=strategy,
                chunk_index=c.chunk_index,
                heading_path=c.heading_path,
                text=c.text,
                token_count=c.token_count,
                embedding=vec,
                embedding_model=embedding_model,
                quarantined=bool(injection.scan(c.text)),
                metadata_=c.metadata,
            )
            for strategy, sc in by_strategy.items()
            for c, vec in zip(sc.chunks, sc.embeddings, strict=True)
        )
        await session.flush()
    for strategy, sc in by_strategy.items():
        for c in sc.chunks:
            pattern = injection.first_match(c.text)
            if pattern:  # never log the chunk text itself
                logger.warning("quarantined %s [%s] chunk %d: injection pattern %s",
                               doc.source_path, strategy, c.chunk_index, pattern)
    return version


async def document_authorities(source_paths: set[str]) -> dict[str, str]:
    """authority (clinic | third_party) per document source_path, for citing retrieved chunks.
    Read after ranking; never used to rank."""
    if not source_paths:
        return {}
    async with AsyncSessionLocal() as session:
        rows = await session.execute(select(KbDocument.source_path, KbDocument.authority)
                                     .where(KbDocument.source_path.in_(sorted(source_paths))))
        return {path: authority for path, authority in rows}


@dataclass(frozen=True)
class QuarantineFlip:
    """A chunk whose quarantined flag the rescan changed."""

    source_path: str
    strategy: str
    chunk_index: int
    quarantined: bool
    pattern: str | None  # the first matching pattern (None when released)


KB_ANALYZE_TABLES = ("kb_documents", "kb_chunks")


async def analyze_tables() -> None:
    """Refresh planner statistics for the knowledge tables after an ingest.

    TRUNCATE and bulk rewrites leave pg_statistic describing the old contents until autovacuum
    gets round to the table (naptime 60 s). With stale per-strategy frequencies the planner may
    read kb_chunks through the `strategy` btree instead of a sequential scan: results are still
    exact, but the access path reported by the evals then depends on autovacuum timing (slice 6
    fix-up, item 4). Ranking and queries are unchanged; only statistics are refreshed.
    """
    async with AsyncSessionLocal() as session, session.begin():
        for table in KB_ANALYZE_TABLES:
            await session.execute(text(f"ANALYZE {table}"))


async def rescan_quarantine() -> tuple[list[QuarantineFlip], list[QuarantineFlip]]:
    """Re-run the injection scan over every stored chunk and fix flags that disagree with it.

    Ingest skips unchanged documents, so without this a change to the pattern list (or a corpus
    ingested before the scan existed) would never be rescanned. No re-embedding: only the flag is
    updated, so chunk ids and rankings of unflagged chunks stay the same.
    Returns (flips, every quarantined chunk after the pass).
    """
    async with AsyncSessionLocal() as session, session.begin():
        rows = (await session.execute(
            select(KbChunk.id, KbDocument.source_path, KbChunk.strategy, KbChunk.chunk_index, KbChunk.text,
                   KbChunk.quarantined).join(KbDocument, KbDocument.id == KbChunk.document_id)
        )).all()
        flips: list[QuarantineFlip] = []
        flagged: list[QuarantineFlip] = []
        to_set: dict[bool, list[uuid.UUID]] = {True: [], False: []}
        for cid, path, strategy, index, chunk_text, current in rows:
            pattern = injection.first_match(chunk_text)
            want = pattern is not None
            if want:
                flagged.append(QuarantineFlip(path, strategy, index, True, pattern))
            if want != current:
                to_set[want].append(cid)
                flips.append(QuarantineFlip(path, strategy, index, want, pattern))
        for value, ids in to_set.items():
            if ids:
                await session.execute(update(KbChunk).where(KbChunk.id.in_(ids)).values(quarantined=value))
    for f in flips:
        if f.quarantined:
            logger.warning("quarantined %s [%s] chunk %d: injection pattern %s (rescan)",
                           f.source_path, f.strategy, f.chunk_index, f.pattern)
        else:
            logger.info("released %s [%s] chunk %d from quarantine (rescan: no pattern matches)",
                        f.source_path, f.strategy, f.chunk_index)
    key = lambda f: (f.source_path, f.strategy, f.chunk_index)  # noqa: E731
    return sorted(flips, key=key), sorted(flagged, key=key)


async def set_active_flags(active_paths: set[str]) -> dict[str, list[str]]:
    """Set is_active = (path in active_paths) for every doc; return what flipped."""
    async with AsyncSessionLocal() as session, session.begin():
        rows = (await session.execute(select(KbDocument.source_path, KbDocument.is_active))).all()
        deactivated = sorted(p for p, active in rows if active and p not in active_paths)
        reactivated = sorted(p for p, active in rows if not active and p in active_paths)
        if deactivated:
            await session.execute(
                update(KbDocument).where(KbDocument.source_path.in_(deactivated)).values(is_active=False)
            )
        if reactivated:
            await session.execute(
                update(KbDocument).where(KbDocument.source_path.in_(reactivated)).values(is_active=True)
            )
    return {"deactivated": deactivated, "reactivated": reactivated}


async def record_ingest_run(
    started_at: datetime, counts: dict[str, int], embedding_model: str
) -> uuid.UUID:
    """Write the kb_ingest_runs audit row."""
    run_id = uuid.uuid4()
    async with AsyncSessionLocal() as session, session.begin():
        session.add(
            KbIngestRun(
                id=run_id,
                started_at=started_at,
                finished_at=datetime.now(timezone.utc),
                added=counts["added"],
                updated=counts["updated"],
                unchanged=counts["unchanged"],
                removed=counts["removed"],
                chunks_written=counts["chunks_written"],
                embedding_model=embedding_model,
            )
        )
    return run_id


def _vector_search_stmt(query_embedding: list[float], k: int, strategy: str,
                       topics: set[str] | None = None) -> Select:
    """The top-k cosine query over active docs and non-quarantined chunks (shared by all modes).

    topics: optional hard filter on kb_documents.topic (None = no filter).
    """
    distance = KbChunk.embedding.cosine_distance(query_embedding)
    return (
        select(
            KbChunk.id,
            KbDocument.source_path,
            KbDocument.title,
            KbChunk.heading_path,
            KbDocument.version,
            KbDocument.effective_date,
            (1 - distance).label("score"),
            KbChunk.text,
        )
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbDocument.is_active, KbChunk.strategy == strategy, ~KbChunk.quarantined)
        .where(*([KbDocument.topic.in_(sorted(topics))] if topics is not None else []))
        .order_by(distance)
        .limit(k)
    )


async def vector_search(query_embedding: list[float], k: int, strategy: str,
                        topics: set[str] | None = None) -> list[SearchRow]:
    """Top-k chunks by cosine similarity among active docs, non-quarantined chunks.

    pgvector applies the WHERE filters after the HNSW scan, so a plain scan can return
    fewer than k rows. `hnsw.iterative_scan = relaxed_order` (pgvector >= 0.8) keeps
    scanning until k rows pass the filters; SET LOCAL scopes it to this transaction.
    """
    stmt = _vector_search_stmt(query_embedding, k, strategy, topics)
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        rows = (await session.execute(stmt)).all()
    return [SearchRow(*row) for row in rows]


HNSW_INDEX_NAME = "kb_chunks_embedding_hnsw"
INDEX_MODES = ("exact", "hnsw")


def _plan_nodes(plan: dict) -> list[dict]:
    """Every node of an EXPLAIN (FORMAT JSON) plan tree, depth first."""
    nodes = [plan]
    for child in plan.get("Plans", []):
        nodes.extend(_plan_nodes(child))
    return nodes


def describe_chunk_access(plan: dict) -> str:
    """How the plan reads kb_chunks: 'hnsw', 'seqscan' or another access path name."""
    for node in _plan_nodes(plan):
        if node.get("Relation Name") != "kb_chunks":
            continue
        if node.get("Index Name") == HNSW_INDEX_NAME:
            return "hnsw"
        if node.get("Node Type") == "Seq Scan":
            return "seqscan"
        return f"{node.get('Node Type')}:{node.get('Index Name', '')}"
    return "unknown"


async def vector_search_index_mode(
    query_embedding: list[float], k: int, strategy: str, index: str,
    topics: set[str] | None = None,
) -> tuple[list[SearchRow], str, float]:
    """The production query run read-only, with the access path checked; for the evals.

    exact: the same settings as `vector_search`; EXPLAIN must show kb_chunks read without the
    HNSW index (a sequential scan when unfiltered; with a topic filter possibly a btree bitmap
    scan), i.e. exact cosine over every candidate row. hnsw: also `SET LOCAL enable_seqscan = off`,
    `enable_bitmapscan = off` and `enable_sort = off`;
    EXPLAIN must show the HNSW index. Raises RuntimeError if the planner did something else.
    Returns (rows, access path, SQL execute time in ms; excludes SET/EXPLAIN).
    """
    if index not in INDEX_MODES:
        raise ValueError(f"index must be one of {INDEX_MODES}")
    stmt = _vector_search_stmt(query_embedding, k, strategy, topics)
    explain_sql = "EXPLAIN (FORMAT JSON) " + str(
        stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        if index == "hnsw":
            # At ~115 rows, seqscan off alone is not enough: the planner reads kb_chunks
            # through the btree on `strategy` (bitmap scan, or index scan + sort), which is
            # still exact. With bitmap scans and explicit sorts off too, the HNSW index (which
            # supplies the ORDER BY itself) is the cheapest path; EXPLAIN below confirms it.
            await session.execute(text("SET LOCAL enable_seqscan = off"))
            await session.execute(text("SET LOCAL enable_bitmapscan = off"))
            await session.execute(text("SET LOCAL enable_sort = off"))
        plan = (await session.execute(text(explain_sql))).scalar_one()[0]["Plan"]
        access = describe_chunk_access(plan)
        # exact = any plan that does not read the approximate HNSW index (results are exact).
        # Unfiltered it is a seqscan; with a topic filter the planner may read kb_chunks through
        # the strategy btree (bitmap heap scan), which is just as exact.
        ok = access == "hnsw" if index == "hnsw" else access not in ("hnsw", "unknown")
        if not ok:
            raise RuntimeError(f"index={index}: planner chose {access} on kb_chunks")
        started = time.perf_counter()
        rows = (await session.execute(stmt)).all()
        execute_ms = (time.perf_counter() - started) * 1000
    return [SearchRow(*row) for row in rows], access, execute_ms


# ---- lexical search (slice 4): Postgres full-text search, NOT BM25 ----------------------------

# The two query forms. User text only ever reaches SQL as the bind parameter :q, through
# plainto_tsquery, which parses it as plain words (no tsquery operators). The OR form rewrites
# plainto_tsquery's own output (lexemes joined by ' & ') to ' | '; nothing is built in Python.
LEXICAL_QUERY_SQL = {
    "and": f"plainto_tsquery('{TSV_CONFIG}', :q)",
    "or": f"replace(plainto_tsquery('{TSV_CONFIG}', :q)::text, ' & ', ' | ')::tsquery",
}
LEXICAL_FORMS = tuple(LEXICAL_QUERY_SQL)


@dataclass(frozen=True)
class LexicalRow:
    """One lexical-search result row: ts_rank_cd score, plus cosine when a query vector is given."""

    chunk_id: uuid.UUID
    source_path: str
    title: str
    heading_path: str
    version: int
    effective_date: date | None
    score: float  # ts_rank_cd (cover density), not comparable with cosine
    text: str
    cosine: float | None


def lexical_query_sql(form: str) -> str:
    """The tsquery SQL expression for a query form ('and' | 'or'); :q is the user text."""
    if form not in LEXICAL_QUERY_SQL:
        raise ValueError(f"lexical form must be one of {LEXICAL_FORMS}")
    return LEXICAL_QUERY_SQL[form]


def _lexical_sql(form: str, with_cosine: bool, with_topics: bool) -> str:
    """Top-k ts_rank_cd query over active docs, non-quarantined chunks of one strategy."""
    tsq = lexical_query_sql(form)
    cosine = "1 - (c.embedding <=> :vec)" if with_cosine else "NULL::float8"
    topic = "AND d.topic = ANY(:topics)" if with_topics else ""
    return f"""
        SELECT c.id, d.source_path, d.title, c.heading_path, d.version, d.effective_date,
               ts_rank_cd(c.tsv, {tsq}) AS score, c.text, {cosine} AS cosine
        FROM kb_chunks c JOIN kb_documents d ON d.id = c.document_id
        WHERE d.is_active AND c.strategy = :strategy AND NOT c.quarantined
          AND c.tsv @@ {tsq} {topic}
        ORDER BY score DESC, c.id
        LIMIT :k"""


def _lexical_stmt(question: str, k: int, strategy: str, form: str,
                  query_embedding: list[float] | None, topics: set[str] | None) -> tuple[TextClause, dict]:
    """The bound lexical statement (sqlalchemy TextClause)."""
    sql = _lexical_sql(form, query_embedding is not None, topics is not None)
    params: dict = {"q": question, "k": k, "strategy": strategy}
    stmt = text(sql)
    if query_embedding is not None:
        stmt = stmt.bindparams(bindparam("vec", type_=Vector(EMBEDDING_DIM)))
        params["vec"] = query_embedding
    if topics is not None:
        params["topics"] = sorted(topics)
    return stmt, params


async def lexical_search(question: str, k: int, strategy: str, form: str = "or",
                         query_embedding: list[float] | None = None,
                         topics: set[str] | None = None) -> tuple[list[LexicalRow], float]:
    """Top-k chunks by ts_rank_cd for the question's lexemes, and the SQL execute time (ms).

    Same filters as vector search (strategy, active doc, not quarantined, optional topic set).
    An empty tsquery (stopwords or punctuation only) matches nothing: returns [] without error.
    With query_embedding, each row also carries its cosine similarity (for hybrid refusal).
    """
    stmt, params = _lexical_stmt(question, k, strategy, form, query_embedding, topics)
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        started = time.perf_counter()
        rows = (await session.execute(stmt, params)).all()
        execute_ms = (time.perf_counter() - started) * 1000
    return [LexicalRow(*row) for row in rows], execute_ms


async def explain_lexical(question: str, strategy: str, form: str, force_index: bool,
                          topics: set[str] | None = None) -> dict:
    """EXPLAIN (FORMAT JSON) of the lexical query; force_index turns seqscans off so the
    planner must use the GIN index if it can. Returns the root plan node."""
    stmt, params = _lexical_stmt(question, 10, strategy, form, None, topics)
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        if force_index:
            await session.execute(text("SET LOCAL enable_seqscan = off"))
        explain = text("EXPLAIN (FORMAT JSON) " + stmt.text)
        plan = (await session.execute(explain, params)).scalar_one()
    return plan[0]["Plan"]


def uses_gin_index(plan: dict) -> bool:
    """True when some plan node reads kb_chunks through the tsv GIN index."""
    return any(n.get("Index Name") == TSV_GIN_INDEX for n in _plan_nodes(plan))
