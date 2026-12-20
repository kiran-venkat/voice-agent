"""Persist and read `knowledge_lookup` events (RAG slice 8).

`record_lookup()` takes the same `data` dict the agent publishes on the data channel
(docs/plans/rag.md, "Contract: knowledge_lookup event") and stores it in
`knowledge_lookups`. It is called from inside a live call, so it never raises: a DB
failure is logged (without the question text) and swallowed.
"""
import logging
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from database.knowledge_models import KnowledgeLookup
from database.session import AsyncSessionLocal

logger = logging.getLogger(__name__)

# Contract rule: any run of 7+ digits, allowing spaces and dashes, becomes "[number]".
# The agent redacts before publishing; this is a second layer before anything is stored.
_PHONE_RUN = re.compile(r"\d(?:[ \-]*\d){6,}")


def redact_numbers(text: str) -> str:
    """Replace every run of 7 or more digits (spaces and dashes allowed) with "[number]"."""
    return _PHONE_RUN.sub("[number]", text)


def _lookup_id(raw: Any) -> uuid.UUID:
    """Use the event's lookup_id when it is a valid UUID, else make a new one."""
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return uuid.uuid4()


def _row_values(room_name: str, data: dict) -> dict:
    """Map the contract's `data` dict onto knowledge_lookups columns."""
    latency = data.get("latency_ms")
    return {
        "id": _lookup_id(data.get("lookup_id")),
        "room_name": room_name,
        "question": redact_numbers(str(data.get("question", ""))),
        "topic": data.get("topic"),
        "answerable": bool(data.get("answerable", False)),
        "top_score": data.get("top_score"),
        "threshold": data.get("threshold"),
        "mode": data.get("mode"),
        "results": list(data.get("chunks") or []),
        "timings_ms": {"total": latency} if latency is not None else {},
    }


async def record_lookup(room_name: str, data: dict) -> None:
    """Store one knowledge_lookup event; log and swallow any error (never logs the question)."""
    try:
        values = _row_values(room_name, data)
        stmt = insert(KnowledgeLookup).values(**values).on_conflict_do_nothing(
            index_elements=["id"]
        )  # a re-sent event (same lookup_id) is stored once
        async with AsyncSessionLocal() as db:
            await db.execute(stmt)
            await db.commit()
    except Exception as exc:  # noqa: BLE001 — monitoring must never break the call
        # Only the exception type: SQLAlchemy messages embed the bound parameters,
        # which include the caller's question.
        logger.warning(
            "record_lookup failed for room=%s: %s", room_name, type(exc).__name__
        )


def _as_event_data(row: KnowledgeLookup) -> dict:
    """Shape a stored row like the event's `data`, plus room_name and created_at."""
    return {
        "lookup_id": str(row.id),
        "room_name": row.room_name,
        "question": row.question,
        "topic": row.topic,
        "answerable": row.answerable,
        "top_score": row.top_score,
        "threshold": row.threshold,
        "mode": row.mode,
        "latency_ms": (row.timings_ms or {}).get("total"),
        "timings_ms": row.timings_ms or {},
        "chunks": row.results or [],
        "created_at": row.created_at.isoformat(),
    }


async def list_lookups(room_name: str) -> list[dict]:
    """Return a room's lookups, oldest first; [] when the room has none."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(KnowledgeLookup)
            .where(KnowledgeLookup.room_name == room_name)
            .order_by(KnowledgeLookup.created_at, KnowledgeLookup.id)
        )
        return [_as_event_data(r) for r in result.scalars().all()]
