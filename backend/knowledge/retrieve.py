"""Query side: embed a caller question and return chunks by vector, lexical or hybrid search.

- vector: cosine over pgvector (slice 1).
- lexical: Postgres full-text search, ts_rank_cd over OR'd (or AND'd) lexemes (slice 4). Not BM25.
- hybrid: vector top-20 + lexical top-20 fused by Reciprocal Rank Fusion (k=60) (slice 4).
- rerank: a candidate pool (vector top-N, or vector top-N ∪ lexical top-N) re-ordered by a local
  cross-encoder (slice 5); the refusal score is the top-1 rerank logit.
Any of them can take a hard topic filter (a set of kb_documents.topic values).
`retrieve()` runs the configured default (settings.retrieval_mode) and applies the refusal tau.
"""
import time
import uuid
from dataclasses import dataclass, field
from datetime import date

from config import settings
from knowledge import embeddings, rerank, store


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
    rerank_score: float | None = None  # rerank mode only: cross-encoder logit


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


# ---- candidate pools and reranking (slice 5) --------------------------------------------------

CANDIDATE_SOURCES = ("vec", "union")


async def candidate_pool(question: str, n: int, source: str = "vec", strategy: str | None = None,
                         form: str = "or", index: str | None = None,
                         query_vec: list[float] | None = None) -> tuple[list[RankedHit], dict[str, float], str | None]:
    """The rerank candidates: vector top-n ('vec'), or vector top-n then the lexical top-n chunks
    not already in it ('union', deduped by chunk id, so 0..2n chunks). No reranking here.

    Each hit's `rank` is its position in the pool, `vector_rank` its rank in the vector top-n, and
    `lexical_rank` its rank in the lexical top-n (union only; None in 'vec', where lexical is not
    run). Returns (hits, timings ms, vector access path). index: None = production query,
    'exact' / 'hnsw' = the EXPLAIN-checked eval variant.
    """
    if source not in CANDIDATE_SOURCES:
        raise ValueError(f"candidate source must be one of {CANDIDATE_SOURCES}")
    strategy = strategy or settings.retrieval_strategy
    timings: dict[str, float] = {}
    t0 = time.perf_counter()
    if query_vec is None:
        query_vec = await embeddings.aembed_query(question)
    t1 = time.perf_counter()
    timings["embed"] = (t1 - t0) * 1000
    if index is None:
        vrows, access = await store.vector_search(query_vec, n, strategy), None
    else:
        vrows, access, _ = await store.vector_search_index_mode(query_vec, n, strategy, index, None)
    t2 = time.perf_counter()
    timings["vector"] = (t2 - t1) * 1000
    lrows: list = []
    if source == "union":
        lrows, _ = await store.lexical_search(question, n, strategy, form, query_vec, None)
        timings["lexical"] = (time.perf_counter() - t2) * 1000
    l_rank = {r.chunk_id: i for i, r in enumerate(lrows, start=1)}
    l_score = {r.chunk_id: r.score for r in lrows}
    vec_hits = [RankedHit(r.chunk_id, r.source_path, r.title, r.heading_path, r.version, r.effective_date,
                          r.text, 0, i, l_rank.get(r.chunk_id), r.score, l_score.get(r.chunk_id), None)
                for i, r in enumerate(vrows, start=1)]
    lex_hits = [RankedHit(r.chunk_id, r.source_path, r.title, r.heading_path, r.version, r.effective_date,
                          r.text, 0, None, i, r.cosine, r.score, None)
                for i, r in enumerate(lrows, start=1)]
    pool = rerank.dedupe_union(vec_hits, lex_hits, key=lambda h: h.chunk_id)
    hits = [RankedHit(h.chunk_id, h.source_path, h.title, h.heading_path, h.version, h.effective_date, h.text,
                      pos, h.vector_rank, h.lexical_rank, h.cosine, h.lexical_score, None)
            for pos, h in enumerate(pool, start=1)]
    return hits, timings, access


async def rerank_search(question: str, k: int = 10, n: int = 10, source: str = "vec", reranker: str = "minilm",
                        strategy: str | None = None, form: str = "or", index: str | None = None,
                        keep_pool: bool = False) -> RankedResult:
    """Candidate pool (see candidate_pool) re-ordered by the cross-encoder; top-k (or the whole
    pool with keep_pool). Hits carry rerank_score (logit), cosine, vector and lexical ranks.
    An empty pool gives no hits (the caller refuses). Timings: embed, vector, [lexical], rerank, total.
    """
    t0 = time.perf_counter()
    pool, timings, access = await candidate_pool(question, n, source, strategy, form, index)
    t1 = time.perf_counter()
    ordered = await rerank.rerank(reranker, question, pool)
    t2 = time.perf_counter()
    hits = [RankedHit(h.chunk_id, h.source_path, h.title, h.heading_path, h.version, h.effective_date, h.text,
                      r.rank, h.vector_rank, h.lexical_rank, h.cosine, h.lexical_score, None, r.rerank_score)
            for r in ordered for h in [r.candidate]]  # type: ignore[list-item]
    timings.update({"rerank": (t2 - t1) * 1000, "total": (t2 - t0) * 1000, "pool_size": float(len(pool))})
    return RankedResult(hits if keep_pool else hits[:k], timings, access)


@dataclass(frozen=True)
class Retrieval:
    """What the agent tool gets: the hits (empty when refused), the refusal decision and its score."""

    answerable: bool
    top_score: float | None
    hits: list[RankedHit]
    all_hits: list[RankedHit]  # the ranked hits before the refusal decision, for logging/dashboard
    timings_ms: dict[str, float]


async def retrieve(question: str, k: int | None = None) -> Retrieval:
    """The configured default retrieval (settings.retrieval_mode) plus the refusal threshold.

    Refusal score: vector = top-1 cosine; hybrid = cosine of the fused rank-1; rerank = top-1 rerank
    logit. settings.refusal_tau is in that score's units (tuned on dev for the configured mode).
    """
    k = k or settings.retrieval_top_k
    mode = settings.retrieval_mode
    if mode == "rerank":
        res = await rerank_search(question, k, settings.rerank_n, settings.rerank_candidates,
                                  settings.reranker)
        score = res.hits[0].rerank_score if res.hits else None
    elif mode == "hybrid":
        res = await hybrid_search(question, k)
        score = res.hits[0].cosine if res.hits else None
    elif mode == "vector":
        vres = await vector_search_timed(question, k)
        res = RankedResult([RankedHit(h.chunk_id, h.source_path, h.title, h.heading_path, h.version,
                                      h.effective_date, h.text, i, i, None, h.score, None, None)
                            for i, h in enumerate(vres.hits, start=1)], vres.timings_ms)
        score = res.hits[0].cosine if res.hits else None
    else:
        raise ValueError(f"unknown retrieval_mode {mode!r}")
    ok = score is not None and score >= settings.refusal_tau
    return Retrieval(ok, score, res.hits if ok else [], res.hits, res.timings_ms)
