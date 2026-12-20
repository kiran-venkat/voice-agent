"""Read-only access to the ingested corpus for the retrieval evals: chunk texts and fingerprints.

The evals read the `voice_agent` database, where slice 1 ingested the corpus (the test DB is
truncated by the pytest ingest tests). Everything here runs in READ ONLY transactions.
"""
import hashlib
import uuid
from dataclasses import dataclass
from urllib.parse import urlparse

from sqlalchemy import select, text

from config import settings
from database.knowledge_models import KbChunk, KbDocument
from database.session import AsyncSessionLocal
from evals.retrieval.labels import normalise

BROCHURE_PATH = "partner-lab-brochure.pdf"  # third-party material (hard problem 7)


@dataclass(frozen=True)
class ChunkRow:
    """One chunk with the flags the validator and the relevance computation need."""

    chunk_id: uuid.UUID
    source_path: str
    chunk_index: int
    heading_path: str
    text: str
    text_norm: str
    doc_active: bool
    quarantined: bool
    embedding_model: str
    token_count: int = 0
    topic: str = ""  # kb_documents.topic of the chunk's document

    @property
    def searchable(self) -> bool:
        """True when retrieval can return this chunk (active doc, not quarantined)."""
        return self.doc_active and not self.quarantined


def database_name() -> str:
    """Name of the database the evals read."""
    return urlparse(settings.database_url).path.lstrip("/")


async def load_chunks(strategy: str) -> list[ChunkRow]:
    """Every chunk of a strategy, active or not, in (source_path, chunk_index) order."""
    stmt = (
        select(KbChunk.id, KbDocument.source_path, KbChunk.chunk_index, KbChunk.heading_path,
               KbChunk.text, KbDocument.is_active, KbChunk.quarantined, KbChunk.embedding_model,
               KbChunk.token_count, KbDocument.topic)
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbChunk.strategy == strategy)
        .order_by(KbDocument.source_path, KbChunk.chunk_index)
    )
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        rows = (await session.execute(stmt)).all()
    return [
        ChunkRow(r[0], r[1], r[2], r[3], r[4], normalise(r[4]), r[5], r[6], r[7], r[8], r[9]) for r in rows
    ]


async def corpus_fingerprint() -> tuple[str, int]:
    """sha256 of the sorted active (source_path, content_hash) pairs, and the active doc count."""
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(text("SET TRANSACTION READ ONLY"))
        rows = (await session.execute(
            select(KbDocument.source_path, KbDocument.content_hash).where(KbDocument.is_active)
        )).all()
    if not rows:
        return "", 0
    pairs = sorted((p, h) for p, h in rows)
    return hashlib.sha256(repr(pairs).encode()).hexdigest(), len(pairs)


def chunks_fingerprint(chunks: list[ChunkRow]) -> str:
    """sha256 of the searchable chunks' (source_path, chunk_index, text): catches re-chunking
    that leaves file hashes unchanged (e.g. a chunker change ingested with --force)."""
    items = sorted((c.source_path, c.chunk_index, hashlib.sha256(c.text.encode()).hexdigest())
                   for c in chunks if c.searchable)
    return hashlib.sha256(repr(items).encode()).hexdigest()
