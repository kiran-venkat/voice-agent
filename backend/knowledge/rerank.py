"""Local cross-encoder reranking (fastembed TextCrossEncoder, ONNX, CPU). No network after download.

Two models are supported (plan, slice 5):
- `minilm` = Xenova/ms-marco-MiniLM-L-6-v2 (~90 MB ONNX)
- `bge`    = BAAI/bge-reranker-base (~1.1 GB ONNX)

Scores are the model's raw output logit (fastembed returns column 0 of the ONNX output, no
sigmoid), for both models. They are not probabilities and are not comparable across models:
a refusal threshold tau belongs to one model. Ranking and AUROC do not change under a monotone
transform, so nothing here applies a sigmoid.

The reranker input for a chunk is exactly the text that was embedded at ingest (`kb_chunks.text`,
which already starts with the "<title> > <heading path>: " header), so the cross-encoder sees what
the embedding model saw.

Models load once per process (module-level cache, thread-safe), so the agent can prewarm them in
`prewarm_fnc` (slice 6). `score` is sync and CPU-bound; async callers use `ascore`, which runs it
in `asyncio.to_thread`.
"""
import asyncio
import logging
import math
import threading
import time
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TypeVar

from fastembed.rerank.cross_encoder import TextCrossEncoder
from tokenizers import Tokenizer

from config import settings

logger = logging.getLogger(__name__)

RERANKERS: dict[str, str] = {
    "minilm": "Xenova/ms-marco-MiniLM-L-6-v2",
    "bge": "BAAI/bge-reranker-base",
}
MAX_PAIR_TOKENS = 512  # both models truncate the (question, passage) pair here
# Refusal score when there is nothing to rerank: below any logit, so "refuse if score < tau" refuses.
EMPTY_SCORE = -1e9

_models: dict[str, TextCrossEncoder] = {}
_counters: dict[str, Tokenizer] = {}
_lock = threading.Lock()
load_seconds: dict[str, float] = {}  # cold load time per model key, for reporting


def model_id(name: str) -> str:
    """The fastembed model id for a reranker key ('minilm' | 'bge'); raises on an unknown key."""
    if name not in RERANKERS:
        raise ValueError(f"unknown reranker {name!r} (known: {sorted(RERANKERS)})")
    return RERANKERS[name]


def get_model(name: str) -> TextCrossEncoder:
    """The process-wide cross-encoder for this key, loaded (and downloaded) on first use."""
    mid = model_id(name)
    if name not in _models:
        with _lock:
            if name not in _models:
                started = time.perf_counter()
                cache_dir = str(Path(settings.embedding_cache_dir).expanduser())
                _models[name] = TextCrossEncoder(model_name=mid, cache_dir=cache_dir)
                load_seconds[name] = time.perf_counter() - started
                logger.info("Loaded reranker %s in %.2fs", mid, load_seconds[name])
    return _models[name]


def is_cached(name: str) -> bool:
    """True if the model's files are already in the fastembed cache (so loading needs no network)."""
    cache = Path(settings.embedding_cache_dir).expanduser()
    folder = cache / ("models--" + model_id(name).replace("/", "--")) / "snapshots"
    return any(folder.glob("*/onnx/model.onnx")) if folder.is_dir() else False


def score(name: str, question: str, texts: Sequence[str]) -> list[float]:
    """Cross-encoder logits for (question, text) pairs, in input order. [] for no texts."""
    if not texts:
        return []
    return [float(s) for s in get_model(name).rerank(question, list(texts))]


async def ascore(name: str, question: str, texts: Sequence[str]) -> list[float]:
    """Async wrapper: score in a worker thread."""
    return await asyncio.to_thread(score, name, question, texts)


def pair_token_counts(name: str, question: str, texts: Sequence[str]) -> list[int]:
    """Tokens of each (question, text) pair as the model would see them without truncation."""
    if name not in _counters:
        source = get_model(name).model.tokenizer  # type: ignore[attr-defined]
        if source is None:
            raise RuntimeError("fastembed reranker has no tokenizer loaded")
        counter = Tokenizer.from_str(source.to_str())
        counter.no_truncation()
        counter.no_padding()
        with _lock:
            _counters.setdefault(name, counter)
    counter = _counters[name]
    return [len(counter.encode(question, t).ids) for t in texts]


class Candidate(Protocol):
    """What reranking needs from a retrieved chunk (knowledge.retrieve.RankedHit satisfies it)."""

    text: str
    vector_rank: int | None
    lexical_rank: int | None


C = TypeVar("C", bound=Candidate)


@dataclass(frozen=True)
class Reranked:
    """A candidate after reranking: new 1-based rank, cross-encoder score, and the original ranks."""

    candidate: Candidate
    rank: int
    rerank_score: float
    vector_rank: int | None
    lexical_rank: int | None


def order_by_scores(candidates: Sequence[C], scores: Sequence[float]) -> list[Reranked]:
    """Every candidate exactly once, by score descending.

    Ties (equal score) go to the better vector rank, then the better lexical rank, then input
    order. NaN scores are treated as the lowest score.
    """
    if len(candidates) != len(scores):
        raise ValueError("one score per candidate is required")
    inf = math.inf

    def key(i: int) -> tuple:
        """Sort key for candidate i."""
        s = scores[i]
        s = -inf if math.isnan(s) else s
        c = candidates[i]
        return (-s, c.vector_rank or inf, c.lexical_rank or inf, i)

    order = sorted(range(len(candidates)), key=key)
    return [Reranked(candidates[i], rank, float(scores[i]), candidates[i].vector_rank,
                     candidates[i].lexical_rank)
            for rank, i in enumerate(order, start=1)]


async def rerank(name: str, question: str, candidates: Sequence[C]) -> list[Reranked]:
    """Score every candidate's text against the question and return them re-ordered. [] for none."""
    if not candidates:
        return []
    scores = await ascore(name, question, [c.text for c in candidates])
    return order_by_scores(candidates, scores)


def top_score(reranked: Sequence[Reranked]) -> float:
    """The refusal score: top-1 rerank score, or EMPTY_SCORE when nothing was retrieved."""
    return reranked[0].rerank_score if reranked else EMPTY_SCORE


def answerable(reranked: Sequence[Reranked], tau: float) -> bool:
    """Answer only if there is a candidate and its top-1 score is >= tau (empty → refuse)."""
    return bool(reranked) and top_score(reranked) >= tau


T = TypeVar("T")


def dedupe_union(primary: Sequence[T], secondary: Sequence[T], key: Callable[[T], Hashable]) -> list[T]:
    """primary in order, then the items of secondary whose key is not already present, in order."""
    seen = {key(x) for x in primary}
    if len(seen) != len(primary):
        raise ValueError("primary list repeats a key")
    out = list(primary)
    for x in secondary:
        k = key(x)
        if k not in seen:
            seen.add(k)
            out.append(x)
    return out


__all__ = ["RERANKERS", "EMPTY_SCORE", "Reranked", "model_id", "get_model", "is_cached", "score", "ascore",
           "pair_token_counts", "order_by_scores", "rerank", "top_score", "answerable",
           "dedupe_union"]
