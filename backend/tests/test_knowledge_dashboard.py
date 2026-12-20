"""RAG slice 8: knowledge_lookups persistence and the dashboard endpoints.

API tests use httpx.AsyncClient against the app (ASGI, no server) on the test database.
"""
import asyncio
import logging
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import text

from config import settings
from database.knowledge_models import KbChunk, KbDocument
from database.session import AsyncSessionLocal, engine
from main import app
from scripts.seed_lookups import FIXTURE, check_database, load_fixture
from services import knowledge_log
from services.knowledge_log import list_lookups, record_lookup, redact_numbers

SECRET_QUESTION = "how much is physio, my cell is 415 555 0199"


@pytest.fixture
async def clean_lookups(kb_tables: None) -> None:
    """Empty knowledge_lookups (test database only) before a test."""
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE knowledge_lookups"))


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    """An httpx client wired straight to the FastAPI app."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def lookup(question: str, answerable: bool = True, **extra: object) -> dict:
    """A contract-shaped `data` dict."""
    return {
        "lookup_id": str(uuid.uuid4()), "question": question, "answerable": answerable,
        "top_score": 0.7, "threshold": 0.55, "mode": "vector", "latency_ms": 12.3,
        "chunks": [{"chunk_id": str(uuid.uuid4()), "rank": 1, "score": 0.7,
                    "doc_path": "fees.md", "doc_title": "Fees", "heading_path": "Fees > Physio",
                    "snippet": "Physio $160", "used": answerable}],
        **extra,
    }


# ── lookups endpoint ──────────────────────────────────────────────────────────

@pytest.mark.usefixtures("clean_lookups")
async def test_lookups_endpoint_returns_rows_oldest_first(client: httpx.AsyncClient) -> None:
    """Three lookups for a room come back in insertion order, shaped like the event data."""
    sent = [lookup("first"), lookup("second", answerable=False), lookup("third", topic="pricing")]
    for data in sent:
        await record_lookup("room-a", data)
        await asyncio.sleep(0.01)
    await record_lookup("room-b", lookup("other room"))

    r = await client.get("/api/calls/room-a/lookups")
    assert r.status_code == 200
    rows = r.json()
    assert [row["question"] for row in rows] == ["first", "second", "third"]
    assert [row["lookup_id"] for row in rows] == [d["lookup_id"] for d in sent]
    first = rows[0]
    assert first["answerable"] is True and first["latency_ms"] == 12.3
    assert first["timings_ms"] == {"total": 12.3}
    assert first["threshold"] == 0.55 and first["mode"] == "vector"
    assert first["chunks"] == sent[0]["chunks"]
    assert rows[1]["answerable"] is False and rows[2]["topic"] == "pricing"


@pytest.mark.usefixtures("clean_lookups")
async def test_lookups_endpoint_unknown_room_is_empty(client: httpx.AsyncClient) -> None:
    """A room with no lookups returns [] (not 404)."""
    r = await client.get("/api/calls/no-such-room/lookups")
    assert r.status_code == 200 and r.json() == []


# ── record_lookup ─────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("clean_lookups")
async def test_record_lookup_redacts_and_is_idempotent() -> None:
    """Phone-like runs are stored as [number]; re-sending the same lookup_id stores one row."""
    data = lookup(SECRET_QUESTION)
    await record_lookup("room-r", data)
    await record_lookup("room-r", data)
    rows = await list_lookups("room-r")
    assert len(rows) == 1
    assert rows[0]["question"] == "how much is physio, my cell is [number]"


def test_redact_numbers_rule() -> None:
    """7+ digits with spaces/dashes become [number]; shorter numbers and prices stay."""
    assert redact_numbers("call 555-0142 now") == "call [number] now"
    assert redact_numbers("+1 415 555 0199") == "+[number]"
    assert redact_numbers("is it $160 for 60 minutes in 2027") == "is it $160 for 60 minutes in 2027"


class _BrokenSession:
    """Stands in for AsyncSessionLocal: every DB call fails like a lost connection."""

    async def __aenter__(self) -> "_BrokenSession":
        """Enter the context."""
        return self

    async def __aexit__(self, *exc: object) -> None:
        """Leave the context."""

    async def execute(self, stmt: object) -> None:
        """Fail with an error whose message embeds the parameters, as SQLAlchemy's do."""
        raise ConnectionError(f"connection refused while running {SECRET_QUESTION}")


async def test_record_lookup_swallows_db_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A DB failure is logged as a warning and not raised; the question is not logged."""
    monkeypatch.setattr(knowledge_log, "AsyncSessionLocal", _BrokenSession)
    with caplog.at_level(logging.WARNING, logger="services.knowledge_log"):
        await record_lookup("room-x", lookup(SECRET_QUESTION))  # must not raise
    assert any("record_lookup failed" in r.getMessage() for r in caplog.records)
    assert "physio" not in caplog.text and "0199" not in caplog.text


@pytest.mark.usefixtures("clean_lookups")
async def test_record_lookup_swallows_constraint_violation() -> None:
    """A real DB error (NOT NULL violation from a None room) is swallowed too."""
    await record_lookup(None, lookup("q"))  # type: ignore[arg-type]
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM knowledge_lookups"))).scalar() == 0


# ── docs endpoint ─────────────────────────────────────────────────────────────

def _chunk(doc: KbDocument, index: int, strategy: str, quarantined: bool = False) -> KbChunk:
    """A minimal chunk row (dummy embedding; search is not exercised here)."""
    return KbChunk(
        document_id=doc.id, strategy=strategy, chunk_index=index, heading_path="H",
        text=f"chunk {index}", token_count=3, embedding=[1.0] + [0.0] * 383,
        embedding_model="test", quarantined=quarantined,
    )


@pytest.mark.usefixtures("clean_kb")
async def test_docs_endpoint_counts_quarantined_chunks(client: httpx.AsyncClient) -> None:
    """Per doc: chunk and quarantined counts for the served strategy only, plus the indexes."""
    served, other = settings.retrieval_strategy, "fixed"
    assert served != other
    fees = KbDocument(id=uuid.uuid4(), source_path="fee-schedule-2027.md", title="Fees 2027",
                      topic="pricing", doc_type="md", content_hash="a", version=2)
    old = KbDocument(id=uuid.uuid4(), source_path="archive/fees-2026.md", title="Fees 2026",
                     topic="pricing", doc_type="md", content_hash="b", is_active=False)
    empty = KbDocument(id=uuid.uuid4(), source_path="empty.md", title="Empty", topic="general",
                       doc_type="md", content_hash="c")
    async with AsyncSessionLocal() as db:
        db.add_all([fees, old, empty])
        await db.flush()
        db.add_all([
            _chunk(fees, 0, served), _chunk(fees, 1, served, quarantined=True),
            _chunk(fees, 2, served), _chunk(fees, 3, served, quarantined=True),
            _chunk(fees, 0, other, quarantined=True),  # other strategy: not counted
            _chunk(old, 0, served),
        ])
        await db.commit()

    r = await client.get("/api/knowledge/docs")
    assert r.status_code == 200
    body = r.json()
    assert body["strategy"] == served
    docs = {d["path"]: d for d in body["documents"]}
    assert [d["path"] for d in body["documents"]][-1] == "archive/fees-2026.md"  # inactive last
    assert docs["fee-schedule-2027.md"] == {
        "path": "fee-schedule-2027.md", "title": "Fees 2027", "topic": "pricing", "version": 2,
        "effective_date": None, "active": True, "chunk_count": 4, "quarantined_count": 2,
        "quarantined_chunk_indexes": [1, 3],
    }
    assert docs["archive/fees-2026.md"]["active"] is False
    assert docs["archive/fees-2026.md"]["quarantined_count"] == 0
    assert docs["empty.md"]["chunk_count"] == 0
    assert docs["empty.md"]["quarantined_chunk_indexes"] == []


# ── seed script ───────────────────────────────────────────────────────────────

def test_seed_refuses_other_databases() -> None:
    """Only voice_agent or a *test* database may be seeded."""
    base = "postgresql+asyncpg://u:p@localhost:5432/"
    assert check_database(base + "voice_agent") == "voice_agent"
    assert check_database(base + "voice_agent_test_s8") == "voice_agent_test_s8"
    for name in ("voice_agent_prod", "postgres", "voice_agentx"):
        with pytest.raises(SystemExit):
            check_database(base + name)


def test_fixture_matches_the_contract() -> None:
    """The shared fixture has the planned lookups with every contract field (slice 6 fix-up adds
    per-chunk authority, topic, and a lookup citing a third-party passage)."""
    lookups = load_fixture(FIXTURE)
    assert [d["answerable"] for d in lookups] == [True, False, True, True]
    assert lookups[2]["topic"] == "pricing"
    keys = {"lookup_id", "question", "answerable", "top_score", "threshold", "mode",
            "latency_ms", "chunks", "topic"}
    chunk_keys = {"chunk_id", "rank", "score", "doc_path", "doc_title", "heading_path",
                  "snippet", "used", "authority"}
    assert [c["authority"] for c in lookups[3]["chunks"]] == ["third_party", "clinic", "clinic"]
    for d in lookups:
        assert keys <= d.keys()
        assert redact_numbers(d["question"]) == d["question"]
        for c in d["chunks"]:
            assert chunk_keys <= c.keys() and len(c["snippet"]) <= 300
        used = [c["used"] for c in d["chunks"]]
        assert any(used) == d["answerable"]  # used only when it passed the gate
        assert sum(used) <= 3
