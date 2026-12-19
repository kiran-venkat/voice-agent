"""Async database access for the knowledge tables (kb_documents, kb_chunks, kb_ingest_runs)."""
import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import delete, func, select, text, update

from database.knowledge_models import KbChunk, KbDocument, KbIngestRun
from database.session import AsyncSessionLocal
from knowledge.chunking import Chunk
from knowledge.loaders import Document

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DocState:
    """What the database knows about one document, for the ingest diff."""

    id: uuid.UUID
    source_path: str
    content_hash: str
    version: int
    is_active: bool
    supersedes: str | None


@dataclass(frozen=True)
class SearchRow:
    """One vector-search result row."""

    chunk_id: uuid.UUID
    source_path: str
    title: str
    heading_path: str
    version: int
    effective_date: date | None
    score: float
    text: str


async def load_doc_states() -> dict[str, DocState]:
    """Every document row keyed by source_path."""
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(KbDocument))).scalars().all()
    return {
        r.source_path: DocState(r.id, r.source_path, r.content_hash, r.version, r.is_active, r.supersedes)
        for r in rows
    }


async def chunks_are_current(document_id: uuid.UUID, strategy: str, embedding_model: str) -> bool:
    """True when the doc has chunks for this strategy and all were embedded with this model."""
    async with AsyncSessionLocal() as session:
        total, stale = (
            await session.execute(
                select(
                    func.count(),
                    func.count().filter(KbChunk.embedding_model != embedding_model),
                ).where(KbChunk.document_id == document_id, KbChunk.strategy == strategy)
            )
        ).one()
    return total > 0 and stale == 0


async def write_document(
    doc: Document,
    chunks: list[Chunk],
    embeddings: list[list[float]],
    strategy: str,
    embedding_model: str,
    existing: DocState | None,
) -> int:
    """Upsert the document row and replace its chunks in ONE transaction; returns its version.

    A content change bumps the version and drops chunks of every strategy (all are stale).
    The same content (e.g. a model change) only replaces this strategy's chunks.
    If anything fails, the transaction rolls back and the old row and chunks stay.
    """
    if len(chunks) != len(embeddings):
        raise ValueError(f"{doc.source_path}: {len(chunks)} chunks but {len(embeddings)} embeddings")
    content_changed = existing is None or existing.content_hash != doc.content_hash
    fields = {
        "title": doc.title,
        "topic": doc.topic,
        "doc_type": doc.doc_type,
        "content_hash": doc.content_hash,
        "effective_date": doc.effective_date,
        "supersedes": doc.supersedes,
        "ingested_at": datetime.now(timezone.utc),
    }
    async with AsyncSessionLocal() as session, session.begin():
        if existing is None:
            doc_id, version = uuid.uuid4(), 1
            session.add(KbDocument(id=doc_id, source_path=doc.source_path, version=1, **fields))
            await session.flush()
        else:
            doc_id = existing.id
            version = existing.version + 1 if content_changed else existing.version
            await session.execute(
                update(KbDocument).where(KbDocument.id == doc_id).values(version=version, **fields)
            )
            stale = delete(KbChunk).where(KbChunk.document_id == doc_id)
            if not content_changed:
                stale = stale.where(KbChunk.strategy == strategy)
            await session.execute(stale)
        session.add_all(
            KbChunk(
                document_id=doc_id,
                strategy=strategy,
                chunk_index=c.chunk_index,
                heading_path=c.heading_path,
                text=c.text,
                token_count=c.token_count,
                embedding=vec,
                embedding_model=embedding_model,
                metadata_=c.metadata,
            )
            for c, vec in zip(chunks, embeddings, strict=True)
        )
        await session.flush()
    return version


async def set_active_flags(active_paths: set[str]) -> dict[str, list[str]]:
    """Set is_active = (path in active_paths) for every doc; return what flipped."""
    async with AsyncSessionLocal() as session, session.begin():
        rows = (await session.execute(select(KbDocument.source_path, KbDocument.is_active))).all()
        deactivated = sorted(p for p, active in rows if active and p not in active_paths)
        reactivated = sorted(p for p, active in rows if not active and p in active_paths)
        if deactivated:
            await session.execute(
                update(KbDocument).where(KbDocument.source_path.in_(deactivated)).values(is_active=False)
            )
        if reactivated:
            await session.execute(
                update(KbDocument).where(KbDocument.source_path.in_(reactivated)).values(is_active=True)
            )
    return {"deactivated": deactivated, "reactivated": reactivated}


async def record_ingest_run(
    started_at: datetime, counts: dict[str, int], embedding_model: str
) -> uuid.UUID:
    """Write the kb_ingest_runs audit row."""
    run_id = uuid.uuid4()
    async with AsyncSessionLocal() as session, session.begin():
        session.add(
            KbIngestRun(
                id=run_id,
                started_at=started_at,
                finished_at=datetime.now(timezone.utc),
                added=counts["added"],
                updated=counts["updated"],
                unchanged=counts["unchanged"],
                removed=counts["removed"],
                chunks_written=counts["chunks_written"],
                embedding_model=embedding_model,
            )
        )
    return run_id


async def vector_search(query_embedding: list[float], k: int, strategy: str) -> list[SearchRow]:
    """Top-k chunks by cosine similarity among active docs, non-quarantined chunks.

    pgvector applies the WHERE filters after the HNSW scan, so a plain scan can return
    fewer than k rows. `hnsw.iterative_scan = relaxed_order` (pgvector >= 0.8) keeps
    scanning until k rows pass the filters; SET LOCAL scopes it to this transaction.
    """
    distance = KbChunk.embedding.cosine_distance(query_embedding)
    stmt = (
        select(
            KbChunk.id,
            KbDocument.source_path,
            KbDocument.title,
            KbChunk.heading_path,
            KbDocument.version,
            KbDocument.effective_date,
            (1 - distance).label("score"),
            KbChunk.text,
        )
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbDocument.is_active, KbChunk.strategy == strategy, ~KbChunk.quarantined)
        .order_by(distance)
        .limit(k)
    )
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        rows = (await session.execute(stmt)).all()
    return [SearchRow(*row) for row in rows]
