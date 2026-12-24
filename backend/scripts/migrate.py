"""
One-off schema setup for a hosted database (Neon), run from a laptop. Idempotent.

Creates the pgvector extension, every table (app, knowledge base, demo grants) and the
knowledge migrations. With --ingest it also loads the clinic knowledge corpus (local
embeddings via fastembed; needs the full backend/requirements.txt venv, no API calls).

Usage (from backend/; paste Neon's connection string as is, sslmode is handled):
  DATABASE_URL='postgresql://...neon.tech/neondb?sslmode=require' \\
      PYTHONPATH=. .venv/bin/python scripts/migrate.py [--ingest]

The API itself skips create_tables when APP_ENV=production, so run this after every
schema change.
"""
import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

# config.Settings requires these, but migrations never use LiveKit. Real values win.
for _name in ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"):
    os.environ.setdefault(_name, "unused-by-migrate")
os.environ.setdefault("APP_ENV", "production")  # no SQL echo

logger = logging.getLogger("migrate")


async def _run(ingest: bool) -> None:
    """Create everything, optionally ingest the corpus, and report what exists."""
    from sqlalchemy import text

    from database.session import create_tables, engine

    try:
        await create_tables()
        async with engine.connect() as conn:
            version = await conn.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
            tables = (await conn.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"
            ))).scalars().all()
        logger.info("pgvector %s; tables: %s", version, ", ".join(tables))
        if ingest:
            from knowledge.ingest import corpus_root, ingest_corpus

            engine.sync_engine.echo = False
            counts = await ingest_corpus(corpus_root(None))
            logger.info("knowledge ingest: %s", counts)
    finally:
        await engine.dispose()


def main() -> None:
    """Parse args and run."""
    parser = argparse.ArgumentParser(description="Create the schema (and optionally load the KB).")
    parser.add_argument("--ingest", action="store_true", help="also ingest knowledge/corpus")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(_run(args.ingest))


if __name__ == "__main__":
    main()
