"""Query side: embed a caller question and return the nearest chunks (vector search only).

Slice 1 has no lexical search, reranker or confidence threshold; whatever is nearest
comes back, even for questions the corpus cannot answer.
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


async def vector_search_timed(question: str, k: int, strategy: str | None = None) -> SearchResult:
    """Vector search over active docs (default strategy: settings.retrieval_strategy), with timings."""
    strategy = strategy or settings.retrieval_strategy
    t0 = time.perf_counter()
    query_vec = await embeddings.aembed_query(question)
    t1 = time.perf_counter()
    rows = await store.vector_search(query_vec, k, strategy)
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
    question: str, k: int, index: str, strategy: str | None = None
) -> IndexModeResult:
    """Same ranking as vector_search, with the index use forced/verified ('exact' or 'hnsw').

    For the retrieval evals only: the transaction is read-only and EXPLAIN is checked
    before the query runs. Timings: embed, and query = SQL execute time only.
    """
    strategy = strategy or settings.retrieval_strategy
    t0 = time.perf_counter()
    query_vec = await embeddings.aembed_query(question)
    embed_ms = (time.perf_counter() - t0) * 1000
    rows, access, query_ms = await store.vector_search_index_mode(query_vec, k, strategy, index)
    return IndexModeResult(
        hits=[Hit(**vars(r)) for r in rows],
        access_path=access,
        timings_ms={"embed": embed_ms, "query": query_ms},
    )
