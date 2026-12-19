"""Ingest the clinic corpus into pgvector. Idempotent: run it as often as you like.

    cd backend && PYTHONPATH=. .venv/bin/python -m knowledge.ingest [--corpus DIR] [--strategy section] [--force]

Per file (keyed by its path relative to the corpus root):
- same sha256 and chunks current for this strategy/model -> skipped (unchanged);
- new or changed -> load, chunk, embed, then replace its chunks in one transaction;
  a content change bumps the version;
- file no longer present -> is_active=false (its chunks stay but are never searched);
- a doc whose frontmatter `supersedes:` names another path -> that path is set inactive.

One corpus root per database: a file missing from the corpus you pass is treated as
removed, so ingesting a different folder deactivates the documents of the previous one.
"""
import argparse
import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

from config import settings
from knowledge import embeddings, store
from knowledge.chunking import SECTION_STRATEGY, chunk_document
from knowledge.loaders import list_corpus_files, load_document, relative_source_path, sha256_bytes

logger = logging.getLogger(__name__)

DEFAULT_CORPUS = Path(__file__).resolve().parent / "corpus"
EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]


def corpus_root(override: str | None = None) -> Path:
    """Corpus directory: CLI flag, then KNOWLEDGE_CORPUS_DIR, then backend/knowledge/corpus."""
    raw = override or settings.knowledge_corpus_dir
    return Path(raw).expanduser().resolve() if raw else DEFAULT_CORPUS


async def ingest_corpus(
    root: Path,
    strategy: str = SECTION_STRATEGY,
    force: bool = False,
    embed_fn: EmbedFn | None = None,
) -> dict[str, int]:
    """Bring the knowledge tables in line with the files under `root`; return the counts."""
    if not root.is_dir():
        raise FileNotFoundError(f"Corpus directory not found: {root}")
    embed = embed_fn or embeddings.aembed_passages
    model = embeddings.model_name()
    started_at = datetime.now(timezone.utc)
    counts = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0, "superseded": 0, "chunks_written": 0}

    states = await store.load_doc_states()
    present: set[str] = set()
    for path in list_corpus_files(root):
        source_path = relative_source_path(path, root)
        present.add(source_path)
        existing = states.get(source_path)
        file_hash = sha256_bytes(await asyncio.to_thread(path.read_bytes))
        if (
            existing
            and not force
            and existing.content_hash == file_hash
            and await store.chunks_are_current(existing.id, strategy, model)
        ):
            counts["unchanged"] += 1
            continue

        doc = await asyncio.to_thread(load_document, path, root)
        chunks = await asyncio.to_thread(
            chunk_document, doc, embeddings.count_tokens, settings.chunk_max_tokens, strategy
        )
        vectors = await embed([c.text for c in chunks])
        version = await store.write_document(doc, chunks, vectors, strategy, model, existing)
        counts["added" if existing is None else "updated"] += 1
        counts["chunks_written"] += len(chunks)
        logger.info("%s %s v%d (%d chunks)", "added" if existing is None else "updated",
                    source_path, version, len(chunks))

    # Activity pass: present, and not superseded by another present doc.
    states = await store.load_doc_states()
    superseded = {s.supersedes for p, s in states.items() if p in present and s.supersedes}
    for target in sorted(superseded - set(states)):
        logger.warning("supersedes target %s is not in the knowledge base", target)
    flips = await store.set_active_flags(present - superseded)
    counts["removed"] = sum(1 for p in flips["deactivated"] if p not in present)
    counts["superseded"] = sum(1 for p in flips["deactivated"] if p in superseded)
    for p in flips["deactivated"]:
        logger.info("deactivated %s (%s)", p, "superseded" if p in superseded else "file removed")
    for p in flips["reactivated"]:
        logger.info("reactivated %s", p)

    run_id = await store.record_ingest_run(started_at, counts, model)
    logger.info(
        "ingest run %s: added=%d updated=%d unchanged=%d removed=%d superseded=%d chunks_written=%d",
        run_id, counts["added"], counts["updated"], counts["unchanged"], counts["removed"],
        counts["superseded"], counts["chunks_written"],
    )
    return counts


async def _main(args: argparse.Namespace) -> None:
    """CLI body: make sure tables exist, then ingest."""
    from database.session import create_tables, engine

    engine.sync_engine.echo = False  # SQL echo would dump every 384-d vector
    await create_tables()
    try:
        await ingest_corpus(corpus_root(args.corpus), strategy=args.strategy, force=args.force)
    finally:
        await engine.dispose()


def main() -> None:
    """Parse CLI args and run the ingest."""
    parser = argparse.ArgumentParser(description="Ingest the clinic knowledge corpus.")
    parser.add_argument("--corpus", help="corpus directory (default: backend/knowledge/corpus)")
    parser.add_argument("--strategy", default=SECTION_STRATEGY, choices=[SECTION_STRATEGY])
    parser.add_argument("--force", action="store_true", help="re-chunk and re-embed every file")
    args = parser.parse_args()
    logging.basicConfig(level=settings.log_level, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(_main(args))


if __name__ == "__main__":
    main()
