"""Local embeddings with fastembed (ONNX, CPU). No network calls after the first model download.

The model is loaded once per process (lazy module-level singleton). The functions here
are sync and CPU-bound; async callers use the `a*` wrappers, which run them in
`asyncio.to_thread` so the event loop is not blocked.

BGE query handling: fastembed's `query_embed()` for BAAI/bge-small-en-v1.5 does NOT add
the BGE retrieval instruction. It is the same as `embed()` (checked in fastembed 0.10.0:
`OnnxTextEmbedding` does not override `TextEmbeddingBase.query_embed`). So we prepend
the instruction to queries ourselves, as BAAI recommends for short-query → passage
retrieval, and embed passages without it. Vectors come back L2-normalised (CLS pooling,
then `normalize`), so cosine distance and inner product rank the same.
"""
import asyncio
import logging
import threading
import time
from pathlib import Path

from fastembed import TextEmbedding
from tokenizers import Tokenizer

from config import settings

logger = logging.getLogger(__name__)

BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

_model: TextEmbedding | None = None
_counter: Tokenizer | None = None
_lock = threading.Lock()
load_seconds: float | None = None  # cold load time of the last model load, for reporting


def model_name() -> str:
    """The configured embedding model name (stored on every chunk)."""
    return settings.embedding_model


def get_model() -> TextEmbedding:
    """Return the process-wide embedding model, loading it on first use."""
    global _model, load_seconds
    if _model is None:
        with _lock:
            if _model is None:
                started = time.perf_counter()
                cache_dir = str(Path(settings.embedding_cache_dir).expanduser())
                _model = TextEmbedding(model_name=settings.embedding_model, cache_dir=cache_dir)
                load_seconds = time.perf_counter() - started
                logger.info("Loaded embedding model %s in %.2fs", settings.embedding_model, load_seconds)
    return _model


def _token_counter() -> Tokenizer:
    """A copy of the model's tokenizer with truncation and padding off, for counting."""
    global _counter
    if _counter is None:
        model = get_model()  # outside the lock: get_model takes the same lock
        with _lock:
            if _counter is None:
                source = model.model.tokenizer
                if source is None:
                    raise RuntimeError("fastembed model has no tokenizer loaded")
                counter = Tokenizer.from_str(source.to_str())
                counter.no_truncation()
                counter.no_padding()
                _counter = counter
    return _counter


def count_tokens(text: str) -> int:
    """Tokens the embedding model sees for this text, including [CLS] and [SEP]."""
    return len(_token_counter().encode(text).ids)


def token_spans(text: str) -> list[tuple[int, int]]:
    """Char (start, end) of every token the model sees in this text, [CLS]/[SEP] excluded."""
    encoding = _token_counter().encode(text, add_special_tokens=False)
    return [tuple(span) for span in encoding.offsets]


def query_text(question: str) -> str:
    """The exact string embedded for a query (BGE English models get the instruction)."""
    name = settings.embedding_model.lower()
    if "bge" in name and "-en" in name:
        return BGE_QUERY_INSTRUCTION + question
    return question


def embed_passages(texts: list[str]) -> list[list[float]]:
    """Embed document chunks (no instruction); returns normalised vectors."""
    if not texts:
        return []
    return [vec.tolist() for vec in get_model().passage_embed(texts)]


def embed_query(question: str) -> list[float]:
    """Embed one caller question with the query instruction; returns a normalised vector."""
    return next(iter(get_model().embed([query_text(question)]))).tolist()


async def aembed_passages(texts: list[str]) -> list[list[float]]:
    """Async wrapper: embed passages in a worker thread."""
    return await asyncio.to_thread(embed_passages, texts)


async def aembed_query(question: str) -> list[float]:
    """Async wrapper: embed a query in a worker thread."""
    return await asyncio.to_thread(embed_query, question)
