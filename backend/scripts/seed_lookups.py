"""
Seed the fixture knowledge lookups for one room (RAG slice 8 manual check).

The lookups come from the same fixture the /monitor?fixture=knowledge page replays
(frontend/app/monitor/knowledge-fixture.json): passed gate with citations, below gate,
a price question, and (slice 6 fix-up) a lab question citing a third-party passage. Each run gets fresh lookup_ids, so several rooms can be seeded.

Usage (from backend/):
  python scripts/seed_lookups.py --room main-room-demo \
      --database-url postgresql+asyncpg://voice_agent:voice_agent_dev@localhost:5432/voice_agent

Refuses any database other than `voice_agent` or one whose name contains "test". Creates
only the knowledge_lookups table if it is missing; it never touches kb_* tables.
"""
import argparse
import asyncio
import json
import logging
import os
import sys
import uuid
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

BACKEND = Path(__file__).resolve().parents[1]
FIXTURE = BACKEND.parent / "frontend" / "app" / "monitor" / "knowledge-fixture.json"
ALLOWED_EXACT = {"voice_agent"}


def check_database(url: str) -> str:
    """Return the database name, or exit if it is not voice_agent or a test database."""
    name = urlparse(url).path.lstrip("/")
    if name not in ALLOWED_EXACT and "test" not in name:
        raise SystemExit(f"Refusing to seed: database '{name}' is not voice_agent or a test DB.")
    return name


def load_fixture(path: Path = FIXTURE) -> list[dict]:
    """Return the `data` dicts of the fixture's knowledge_lookup events, in order."""
    events = json.loads(path.read_text())
    return [e["data"] for e in events if e.get("type") == "knowledge_lookup"]


async def seed(room_name: str) -> int:
    """Create knowledge_lookups if needed and insert the fixture lookups for room_name."""
    from database.knowledge_models import KnowledgeLookup
    from database.session import engine
    from services.knowledge_log import list_lookups, record_lookup

    async with engine.begin() as conn:  # only this table: no create_all, no kb_* migrations
        await conn.run_sync(lambda c: KnowledgeLookup.__table__.create(c, checkfirst=True))
    before = len(await list_lookups(room_name))
    for data in load_fixture():
        await record_lookup(room_name, {**data, "lookup_id": str(uuid.uuid4())})
        await asyncio.sleep(0.01)  # distinct created_at, so the order is the fixture's
    after = len(await list_lookups(room_name))
    await engine.dispose()
    return after - before


def main() -> None:
    """Parse args, point the app at the chosen database, and seed."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--room", required=True, help="room_name to attach the lookups to")
    parser.add_argument("--database-url", required=True, help="postgresql+asyncpg://… URL")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    name = check_database(args.database_url)
    os.environ["DATABASE_URL"] = args.database_url  # before any app import reads settings
    os.environ.setdefault("APP_ENV", "test")  # no SQL echo
    sys.path.insert(0, str(BACKEND))
    inserted = asyncio.run(seed(args.room))
    logger.info("Seeded %d lookups for room %s in %s", inserted, args.room, name)
    if inserted != len(load_fixture()):
        raise SystemExit("Some lookups were not stored; see the warnings above.")


if __name__ == "__main__":
    main()
