"""Full-context baseline arm (RAG slice 7, planner decision 2).

Same question, same SYSTEM_PROMPT, same tools, same generator settings, same injected answer_question
call as the RAG arm; the ONLY difference is the tool result: instead of the gated top-3, it holds
EVERY active, non-quarantined chunk of the retrieval strategy (section_min), grouped by document
(source_path, then chunk_index), each wrapped exactly as the RAG passages are
(`knowledge.answer.wrap_passage`), with the same PASSED_INSTRUCTION and gate_passed true. No
retrieval, no gate. The payload is built by `knowledge.answer.tool_payload`, so the format cannot drift.
"""
from sqlalchemy import select

from knowledge.answer import LookupChunk, LookupResult


async def corpus_chunks() -> list[LookupChunk]:
    """All active, non-quarantined chunks of the retrieval strategy, by document then chunk index."""
    from config import settings
    from database.knowledge_models import KbChunk, KbDocument
    from database.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        rows = (await session.execute(
            select(KbChunk.id, KbChunk.chunk_index, KbChunk.heading_path, KbChunk.text,
                   KbDocument.title, KbDocument.source_path, KbDocument.authority)
            .join(KbDocument, KbDocument.id == KbChunk.document_id)
            .where(KbChunk.strategy == settings.retrieval_strategy, ~KbChunk.quarantined, KbDocument.is_active)
            .order_by(KbDocument.source_path, KbChunk.chunk_index))).all()
    return [LookupChunk(r.id, i + 1, None, r.source_path, r.title, r.heading_path, r.text, r.authority)
            for i, r in enumerate(rows)]


def full_context_result(question: str, chunks: list[LookupChunk]) -> LookupResult:
    """A LookupResult whose passages are the whole corpus (gate forced open, no scores)."""
    return LookupResult(lookup_id="full-context", question=question, topic=None, gate_passed=True,
                        top_score=None, threshold=0.0, mode="full_context", latency_ms=0.0,
                        chunks=chunks, passages=chunks)
