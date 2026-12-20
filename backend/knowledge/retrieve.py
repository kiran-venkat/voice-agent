"""Query side: embed a caller question and return chunks by vector, lexical or hybrid search.

- vector: cosine over pgvector (slice 1).
- lexical: Postgres full-text search, ts_rank_cd over OR'd (or AND'd) lexemes (slice 4). Not BM25.
- hybrid: vector top-20 + lexical top-20 fused by Reciprocal Rank Fusion (k=60) (slice 4).
Any of them can take a hard topic filter (a set of kb_documents.topic values).
There is no reranker or confidence threshold yet; whatever ranks first comes back.
"""
import time
import uuid
from dataclasses import dataclass, field
from datetime import date

from config import settings
from knowledge import embeddings, store


@dataclass(frozen=True)
class Hit:
    """One retrieved chunk with its citation fields."""

    chunk_id: uuid.UUID
    source_path: str
    title: str
    heading_path: str
    version: int
    effective_date: date | None
    score: float  # cosine similarity, 1 = identical direction
    text: str


@dataclass(frozen=True)
class SearchResult:
    """Hits plus per-stage timings in milliseconds."""

    hits: list[Hit]
    timings_ms: dict[str, float] = field(default_factory=dict)


async def vector_search_timed(question: str, k: int, strategy: str | None = None,
                              topics: set[str] | None = None) -> SearchResult:
    """Vector search over active docs (default strategy: settings.retrieval_strategy), with timings."""
    strategy = strategy or settings.retrieval_strategy
    t0 = time.perf_counter()
    query_vec = await embeddings.aembed_query(question)
    t1 = time.perf_counter()
    rows = await store.vector_search(query_vec, k, strategy, topics)
    t2 = time.perf_counter()
    hits = [Hit(**vars(r)) for r in rows]
    timings = {"embed": (t1 - t0) * 1000, "vector": (t2 - t1) * 1000, "total": (t2 - t0) * 1000}
    return SearchResult(hits=hits, timings_ms=timings)


async def vector_search(question: str, k: int, strategy: str | None = None) -> list[Hit]:
    """Top-k chunks for a question by cosine similarity, active documents only."""
    return (await vector_search_timed(question, k, strategy)).hits


@dataclass(frozen=True)
class IndexModeResult:
    """Hits from an exact or HNSW-forced search, with the verified access path and timings."""

    hits: list[Hit]
    access_path: str  # "seqscan" (exact) or "hnsw", as read from EXPLAIN
    timings_ms: dict[str, float] = field(default_factory=dict)


async def vector_search_index_mode(
    question: str, k: int, index: str, strategy: str | None = None, topics: set[str] | None = None
) -> IndexModeResult:
    """Same ranking as vector_search, with the index use forced/verified ('exact' or 'hnsw').

    For the retrieval evals only: the transaction is read-only and EXPLAIN is checked
    before the query runs. Timings: embed, and query = SQL execute time only.
    """
    strategy = strategy or settings.retrieval_strategy
    t0 = time.perf_counter()
    query_vec = await embeddings.aembed_query(question)
    embed_ms = (time.perf_counter() - t0) * 1000
    rows, access, query_ms = await store.vector_search_index_mode(query_vec, k, strategy, index, topics)
    return IndexModeResult(
        hits=[Hit(**vars(r)) for r in rows],
        access_path=access,
        timings_ms={"embed": embed_ms, "query": query_ms},
    )


# ---- lexical and hybrid (slice 4) -------------------------------------------------------------

RRF_K = 60  # fixed, not tuned (plan, slice 4); k_rrf=10 is an information-only sensitivity row
FUSION_DEPTH = 20  # candidates taken from each list; fixed, not tuned


@dataclass(frozen=True)
class FusedRank:
    """One chunk after Reciprocal Rank Fusion: its fused score and the ranks it came from."""

    chunk_id: uuid.UUID
    rrf_score: float
    vector_rank: int | None
    lexical_rank: int | None


def rrf_fuse(vector_ids: list[uuid.UUID], lexical_ids: list[uuid.UUID], k_rrf: int = RRF_K,
             top_n: int = 10) -> list[FusedRank]:
    """Reciprocal Rank Fusion: score = sum over lists of 1 / (k_rrf + rank), ranks 1-based.

    Ties (equal score) go to the better vector rank (a chunk missing from the vector list
    ranks after any that has one), then the better lexical rank. With an empty lexical list
    the order is exactly the vector order.
    """
    if len(set(vector_ids)) != len(vector_ids) or len(set(lexical_ids)) != len(lexical_ids):
        raise ValueError("ranked lists must not repeat a chunk id")
    v_rank = {cid: r for r, cid in enumerate(vector_ids, start=1)}
    l_rank = {cid: r for r, cid in enumerate(lexical_ids, start=1)}
    fused = []
    for cid in [*vector_ids, *(c for c in lexical_ids if c not in v_rank)]:
        vr, lr = v_rank.get(cid), l_rank.get(cid)
        score = (1 / (k_rrf + vr) if vr else 0.0) + (1 / (k_rrf + lr) if lr else 0.0)
        fused.append(FusedRank(cid, score, vr, lr))
    inf = float("inf")
    fused.sort(key=lambda f: (-round(f.rrf_score, 12), f.vector_rank or inf, f.lexical_rank or inf))
    return fused[:top_n]


@dataclass(frozen=True)
class RankedHit:
    """A retrieved chunk with the ranks and scores of every list it appeared in."""

    chunk_id: uuid.UUID
    source_path: str
    title: str
    heading_path: str
    version: int
    effective_date: date | None
    text: str
    rank: int  # final rank in this result (fused rank for hybrid)
    vector_rank: int | None
    lexical_rank: int | None
    cosine: float | None  # cosine similarity with the question (None in lexical-only mode)
    lexical_score: float | None  # ts_rank_cd, when the chunk was in the lexical list
    rrf_score: float | None  # hybrid only


@dataclass(frozen=True)
class RankedResult:
    """Ranked hits, per-stage timings (ms) and the vector access path (exact/hnsw or None)."""

    hits: list[RankedHit]
    timings_ms: dict[str, float] = field(default_factory=dict)
    access_path: str | None = None


async def lexical_search_timed(question: str, k: int, strategy: str | None = None, form: str = "or",
                               topics: set[str] | None = None) -> RankedResult:
    """Lexical-only search (no embedding): top-k by ts_rank_cd."""
    strategy = strategy or settings.retrieval_strategy
    t0 = time.perf_counter()
    rows, query_ms = await store.lexical_search(question, k, strategy, form, None, topics)
    total = (time.perf_counter() - t0) * 1000
    hits = [RankedHit(r.chunk_id, r.source_path, r.title, r.heading_path, r.version, r.effective_date,
                      r.text, i, None, i, None, r.score, None) for i, r in enumerate(rows, start=1)]
    return RankedResult(hits, {"lexical": query_ms, "total": total})


async def hybrid_search(question: str, k: int = 10, strategy: str | None = None, form: str = "or",
                        topics: set[str] | None = None, k_rrf: int = RRF_K, depth: int = FUSION_DEPTH,
                        index: str | None = None) -> RankedResult:
    """Vector top-`depth` + lexical top-`depth`, fused by RRF, top-k.

    index=None runs the production vector query; 'exact' / 'hnsw' run the EXPLAIN-checked eval
    variant. If lexical finds nothing, the result is the vector top-k unchanged. Every hit carries
    its cosine (from whichever list supplied it), so a refusal threshold can use the fused rank-1's
    cosine.
    """
    strategy = strategy or settings.retrieval_strategy
    t0 = time.perf_counter()
    query_vec = await embeddings.aembed_query(question)
    t1 = time.perf_counter()
    if index is None:
        vrows, access = await store.vector_search(query_vec, depth, strategy, topics), None
    else:
        vrows, access, _ = await store.vector_search_index_mode(query_vec, depth, strategy, index, topics)
    t2 = time.perf_counter()
    lrows, _ = await store.lexical_search(question, depth, strategy, form, query_vec, topics)
    t3 = time.perf_counter()
    fused = rrf_fuse([r.chunk_id for r in vrows], [r.chunk_id for r in lrows], k_rrf, k)
    by_id_v = {r.chunk_id: r for r in vrows}
    by_id_l = {r.chunk_id: r for r in lrows}
    hits = []
    for rank, f in enumerate(fused, start=1):
        v, lx = by_id_v.get(f.chunk_id), by_id_l.get(f.chunk_id)
        src = v or lx
        assert src is not None
        cosine = v.score if v is not None else lx.cosine  # type: ignore[union-attr]
        hits.append(RankedHit(src.chunk_id, src.source_path, src.title, src.heading_path, src.version,
                              src.effective_date, src.text, rank, f.vector_rank, f.lexical_rank, cosine,
                              lx.score if lx is not None else None, f.rrf_score))
    t4 = time.perf_counter()
    timings = {"embed": (t1 - t0) * 1000, "vector": (t2 - t1) * 1000, "lexical": (t3 - t2) * 1000,
               "fuse": (t4 - t3) * 1000, "total": (t4 - t0) * 1000}
    return RankedResult(hits, timings, access)
