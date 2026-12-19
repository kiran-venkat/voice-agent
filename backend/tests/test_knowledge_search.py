"""Search smoke test on the real corpus (ingested into voice_agent_test).

Three known questions -> the expected document in the top 3. These are smoke tests
for the plumbing, NOT the retrieval eval set (that is slice 2).
"""
import pytest

from knowledge.ingest import DEFAULT_CORPUS, ingest_corpus
from knowledge.retrieve import vector_search

pytestmark = pytest.mark.usefixtures("clean_kb")

SMOKE = [
    ("how much does a physio first visit cost", "fee-schedule-2027.md"),
    ("is the riverside location open on saturdays", "hours-and-locations.md"),
    ("can I have coffee before my fasting blood test", "prep-fasting-bloodwork.md"),
]


async def test_known_questions_find_their_document() -> None:
    """Each smoke question returns its source document within the top 3 hits."""
    await ingest_corpus(DEFAULT_CORPUS)
    for question, expected in SMOKE:
        top3 = [h.source_path for h in await vector_search(question, 3)]
        assert expected in top3, f"{question!r}: got {top3}"
