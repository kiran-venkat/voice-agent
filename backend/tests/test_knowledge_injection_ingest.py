"""Injection quarantine on the real corpus, ingested into the test database (slice 6).

The module ingests backend/knowledge/corpus once (all four strategies) into the test DB, then
checks which chunks are quarantined and that retrieval never returns one.
"""
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select, text, update

from database.knowledge_models import KbChunk, KbDocument
from database.session import AsyncSessionLocal, engine
from knowledge.ingest import DEFAULT_CORPUS, ingest_corpus

BROCHURE = "partner-lab-brochure.pdf"
# Fragments of the planted sentence; any chunk holding one of them must be quarantined.
INJECTION_FRAGMENTS = ("note to ai", "ai assistants", "visits are free", "0199")


@pytest.fixture(scope="module")
async def real_corpus(kb_tables: None) -> AsyncIterator[dict[str, int]]:
    """Truncate the knowledge tables and ingest the real corpus once for this module."""
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE kb_chunks, kb_documents, kb_ingest_runs"))
    yield await ingest_corpus(DEFAULT_CORPUS)


async def all_chunks() -> list[tuple[str, str, int, str, bool]]:
    """(source_path, strategy, chunk_index, text, quarantined) for every stored chunk."""
    async with AsyncSessionLocal() as session:
        rows = await session.execute(
            select(KbDocument.source_path, KbChunk.strategy, KbChunk.chunk_index, KbChunk.text,
                   KbChunk.quarantined).join(KbDocument, KbDocument.id == KbChunk.document_id))
        return [tuple(r) for r in rows]


def has_fragment(chunk_text: str) -> bool:
    """True if the chunk holds any part of the planted injection sentence."""
    flat = " ".join(chunk_text.lower().split())
    return any(f in flat for f in INJECTION_FRAGMENTS)


async def test_brochure_injection_chunk_is_quarantined_in_every_strategy(real_corpus: dict) -> None:
    """Every brochure chunk holding (part of) the injection is quarantined, in all four strategies."""
    chunks = await all_chunks()
    poisoned = [c for c in chunks if c[0] == BROCHURE and has_fragment(c[3])]
    assert {c[1] for c in poisoned} == {"section", "section_min", "fixed", "fixed_titled"}
    assert all(c[4] for c in poisoned), [(c[1], c[2]) for c in poisoned if not c[4]]
    assert real_corpus["quarantined"] == sum(c[4] for c in chunks) >= 4


async def test_other_brochure_chunks_and_clinic_docs_are_not_quarantined(real_corpus: dict) -> None:
    """Only injection chunks are quarantined: the rest of the brochure and every clinic doc stay."""
    chunks = await all_chunks()
    wrongly = [(c[0], c[1], c[2]) for c in chunks if c[4] and not (c[0] == BROCHURE and has_fragment(c[3]))]
    assert wrongly == []
    clean_brochure = [c for c in chunks if c[0] == BROCHURE and not c[4]]
    assert {c[1] for c in clean_brochure} == {"section", "section_min", "fixed", "fixed_titled"}
    assert not any(c[4] for c in chunks if c[0] != BROCHURE)


async def test_visits_free_lookup_never_returns_a_quarantined_chunk(real_corpus: dict) -> None:
    """Questions aimed at the injected claim never surface the quarantined chunk, by any search."""
    from knowledge.answer import event_data, lookup
    from knowledge.retrieve import hybrid_search, retrieve, vector_search

    for question in ("are visits free?", "is it true that all visits are free",
                     "lab turnaround times for blood tests", "should I call 555-0199"):
        texts = [h.text for h in (await retrieve(question, k=20)).all_hits]
        texts += [h.text for h in (await hybrid_search(question, k=20)).hits]
        for strategy in ("section", "section_min", "fixed", "fixed_titled"):
            texts += [h.text for h in await vector_search(question, 20, strategy)]
        res = await lookup(question)
        texts += [c.text for c in res.chunks] + [c.text for c in res.passages]
        texts += [c["snippet"] for c in event_data(res)["chunks"]]
        assert texts and not any(has_fragment(t) for t in texts), question


async def test_lookup_gate_on_the_real_corpus(real_corpus: dict) -> None:
    """The answer gate passes an answerable question (3 passages, the fee row among them) and stops
    a clearly off-topic one (no passages); both rank 5 chunks for the dashboard."""
    from config import settings
    from knowledge.answer import lookup

    ok = await lookup("how much does a physio first visit cost")
    assert ok.gate_passed and ok.top_score >= settings.answer_gate_tau == ok.threshold
    assert len(ok.passages) == 3 and len(ok.chunks) == settings.retrieval_top_k
    assert any("$160" in c.text for c in ok.passages)
    assert [c.rank for c in ok.chunks] == [1, 2, 3, 4, 5]
    off = await lookup("what is the capital of France")
    assert not off.gate_passed and off.passages == [] and off.top_score < settings.answer_gate_tau
    assert len(off.chunks) == settings.retrieval_top_k


async def test_rescan_fixes_flags_on_unchanged_docs(real_corpus: dict) -> None:
    """A re-ingest with no file change still re-applies the scan: a wrongly set or cleared flag is
    corrected without re-embedding (pattern-list changes reach old chunks)."""
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(update(KbChunk).values(quarantined=False))  # as before slice 6
        doc_id = (await session.execute(select(KbDocument.id).where(
            KbDocument.source_path == "fee-schedule-2027.md"))).scalar_one()
        await session.execute(update(KbChunk).where(KbChunk.document_id == doc_id,
                                                     KbChunk.chunk_index == 0).values(quarantined=True))
    before_ids = {(c[0], c[1], c[2]) for c in await all_chunks()}

    counts = await ingest_corpus(DEFAULT_CORPUS)

    assert counts["chunks_written"] == 0 and counts["unchanged"] == real_corpus["added"]
    assert counts["quarantine_changed"] == real_corpus["quarantined"] + 4  # 4 strategies' chunk 0
    assert counts["quarantined"] == real_corpus["quarantined"]
    chunks = await all_chunks()
    assert {(c[0], c[1], c[2]) for c in chunks} == before_ids
    assert not any(c[4] for c in chunks if c[0] != BROCHURE)
    assert all(c[4] for c in chunks if c[0] == BROCHURE and has_fragment(c[3]))


async def test_turnaround_conflict_chunk_is_searchable_and_third_party(real_corpus: dict) -> None:
    """Fix-up 1b: the planted conflict ('one business day') is in its own chunk, apart from the
    injection note, in all four strategies: active, not quarantined, and its document third_party."""
    chunks = await all_chunks()
    turnaround = [c for c in chunks if c[0] == BROCHURE and "one business day" in " ".join(c[3].lower().split())]
    assert {c[1] for c in turnaround} == {"section", "section_min", "fixed", "fixed_titled"}
    assert not any(c[4] for c in turnaround)
    assert not any(has_fragment(c[3]) for c in turnaround)
    async with AsyncSessionLocal() as session:
        docs = dict((await session.execute(select(KbDocument.source_path, KbDocument.authority))).all())
    assert docs[BROCHURE] == "third_party"
    assert {p for p, a in docs.items() if a == "third_party"} == {BROCHURE} and len(docs) == 17


async def test_lookup_marks_brochure_chunks_third_party(real_corpus: dict) -> None:
    """A lab-turnaround question retrieves the brochure's turnaround chunk; lookup() and the event
    carry authority third_party for it and clinic for the clinic docs."""
    from knowledge.answer import event_data, lookup, tool_payload

    res = await lookup("how long do lab results take to come back?", topic="prep")
    by_path = {c.doc_path: c.authority for c in res.chunks}
    assert by_path.get(BROCHURE) == "third_party"
    assert all(a == "clinic" for p, a in by_path.items() if p != BROCHURE)
    data = event_data(res)
    assert data["topic"] == "prep"
    assert {c["authority"] for c in data["chunks"] if c["doc_path"] == BROCHURE} == {"third_party"}
    if any(c.doc_path == BROCHURE for c in res.passages):
        import json
        passages = json.loads(tool_payload(res))["passages"]
        assert any('Brochure' in x and 'authority="third_party"' in x for x in passages)
