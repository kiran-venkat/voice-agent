"""Ingest the clinic corpus into pgvector. Idempotent: run it as often as you like.

    cd backend && PYTHONPATH=. .venv/bin/python -m knowledge.ingest [--corpus DIR] [--strategy NAME] [--force]

The strategies kept current are settings.chunk_strategies (default: all four in
knowledge.chunking.STRATEGIES). `--strategy NAME` limits the run to one of them, e.g. with
--force after changing that chunker.

Per file (keyed by its path relative to the corpus root):
- same sha256 and chunks current for every strategy of this run -> skipped (unchanged);
- new or changed content -> load, chunk with EVERY configured strategy (plus --strategy),
  embed, and replace all of the doc's chunks in one transaction; the version is bumped;
- same content but a strategy missing, made with another embedding model, or forced ->
  only those strategies are rebuilt, in one transaction; the version is kept;
- file no longer present -> is_active=false (its chunks stay but are never searched);
- a doc whose frontmatter `supersedes:` names another path -> that path is set inactive;
- every chunk is scanned for prompt injection (knowledge.injection); a hit is stored
  quarantined=True (kept, never retrieved). The scan re-runs over all stored chunks each run.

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
from knowledge.chunking import STRATEGIES, chunk_document
from knowledge.loaders import Document, list_corpus_files, load_document, relative_source_path, sha256_bytes
from knowledge.store import StrategyChunks

logger = logging.getLogger(__name__)

DEFAULT_CORPUS = Path(__file__).resolve().parent / "corpus"
EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]


def corpus_root(override: str | None = None) -> Path:
    """Corpus directory: CLI flag, then KNOWLEDGE_CORPUS_DIR, then backend/knowledge/corpus."""
    raw = override or settings.knowledge_corpus_dir
    return Path(raw).expanduser().resolve() if raw else DEFAULT_CORPUS


def configured_strategies() -> list[str]:
    """settings.chunk_strategies, checked against the registry (order kept, duplicates dropped)."""
    names = list(dict.fromkeys(settings.chunk_strategies))
    unknown = [n for n in names if n not in STRATEGIES]
    if unknown or not names:
        raise ValueError(f"chunk_strategies {settings.chunk_strategies} must be a non-empty subset "
                         f"of {sorted(STRATEGIES)}")
    return names


async def _chunk_and_embed(doc: Document, strategies: list[str], embed: EmbedFn) -> dict[str, StrategyChunks]:
    """Chunk the document with each strategy and embed every chunk."""
    out: dict[str, StrategyChunks] = {}
    for strategy in strategies:
        chunks = await asyncio.to_thread(
            chunk_document, doc, embeddings.count_tokens, settings.chunk_max_tokens, strategy,
            embeddings.token_spans,
        )
        out[strategy] = StrategyChunks(chunks, await embed([c.text for c in chunks]))
    return out


async def ingest_corpus(
    root: Path,
    strategy: str | None = None,
    force: bool = False,
    embed_fn: EmbedFn | None = None,
) -> dict[str, int]:
    """Bring the knowledge tables in line with the files under `root`; return the counts.

    strategy=None keeps every configured strategy current; a name limits the run to it (a
    content change still rebuilds every configured strategy, so none is left without chunks).
    """
    if not root.is_dir():
        raise FileNotFoundError(f"Corpus directory not found: {root}")
    configured = configured_strategies()
    if strategy is not None and strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy {strategy!r} (known: {sorted(STRATEGIES)})")
    requested = [strategy] if strategy else configured
    on_change = list(dict.fromkeys([*configured, *requested]))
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
        if existing is None or existing.content_hash != file_hash:
            todo = on_change
        elif force:
            todo = requested
        else:
            current = await store.current_strategies(existing.id, model)
            todo = [s for s in requested if s not in current]
        if not todo:
            counts["unchanged"] += 1
            continue

        doc = await asyncio.to_thread(load_document, path, root)
        by_strategy = await _chunk_and_embed(doc, todo, embed)
        version = await store.write_document(doc, by_strategy, model, existing)
        written = sum(len(sc.chunks) for sc in by_strategy.values())
        counts["added" if existing is None else "updated"] += 1
        counts["chunks_written"] += written
        logger.info("%s %s v%d (%s)", "added" if existing is None else "updated", source_path, version,
                    ", ".join(f"{s}: {len(sc.chunks)}" for s, sc in by_strategy.items()))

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

    # Injection scan over every stored chunk (new chunks were flagged at write time; this catches
    # unchanged docs after a pattern change). Logs doc, strategy, chunk index and pattern only.
    flips, flagged = await store.rescan_quarantine()
    counts["quarantine_changed"] = len(flips)
    counts["quarantined"] = len(flagged)
    logger.info("injection scan: %d chunk(s) quarantined, %d flag(s) changed this run", len(flagged), len(flips))

    # Statistics must describe what was just written, not what autovacuum last saw (item 4).
    await store.analyze_tables()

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
    parser.add_argument("--strategy", choices=sorted(STRATEGIES),
                        help="only this strategy (default: every one in settings.chunk_strategies)")
    parser.add_argument("--force", action="store_true",
                        help="re-chunk and re-embed every file for the strategies of this run")
    args = parser.parse_args()
    logging.basicConfig(level=settings.log_level, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(_main(args))


if __name__ == "__main__":
    main()
