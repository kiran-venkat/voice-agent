"""Query side: embed a caller question and return the nearest chunks (vector search only).

Slice 1 has no lexical search, reranker or confidence threshold; whatever is nearest
comes back, even for questions the corpus cannot answer.
"""
import time
import uuid
from dataclasses import dataclass, field
from datetime import date

from knowledge import embeddings, store
from knowledge.chunking import SECTION_STRATEGY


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


async def vector_search_timed(question: str, k: int, strategy: str = SECTION_STRATEGY) -> SearchResult:
    """Vector search over active docs, returning hits and embed/query/total timings."""
    t0 = time.perf_counter()
    query_vec = await embeddings.aembed_query(question)
    t1 = time.perf_counter()
    rows = await store.vector_search(query_vec, k, strategy)
    t2 = time.perf_counter()
    hits = [Hit(**vars(r)) for r in rows]
    timings = {"embed": (t1 - t0) * 1000, "vector": (t2 - t1) * 1000, "total": (t2 - t0) * 1000}
    return SearchResult(hits=hits, timings_ms=timings)


async def vector_search(question: str, k: int, strategy: str = SECTION_STRATEGY) -> list[Hit]:
    """Top-k chunks for a question by cosine similarity, active documents only."""
    return (await vector_search_timed(question, k, strategy)).hits
