"""Ingest tests against voice_agent_test, on a temp copy of tests/fixtures/knowledge_corpus."""
from pathlib import Path

import pytest
from sqlalchemy import select

from database.knowledge_models import KbChunk, KbDocument, KbIngestRun
from database.session import AsyncSessionLocal
from knowledge.ingest import ingest_corpus
from knowledge.retrieve import vector_search

pytestmark = pytest.mark.usefixtures("clean_kb")


async def docs_by_path() -> dict[str, KbDocument]:
    """All document rows keyed by source_path."""
    async with AsyncSessionLocal() as session:
        return {d.source_path: d for d in (await session.execute(select(KbDocument))).scalars()}


async def chunk_ids(source_path: str) -> set:
    """Chunk ids currently stored for one document."""
    async with AsyncSessionLocal() as session:
        rows = await session.execute(
            select(KbChunk.id).join(KbDocument).where(KbDocument.source_path == source_path)
        )
        return set(rows.scalars())


async def test_second_run_is_idempotent(fixture_corpus: Path) -> None:
    """The first run adds every file; the second skips all of them and writes 0 chunks."""
    first = await ingest_corpus(fixture_corpus)
    assert (first["added"], first["updated"], first["unchanged"]) == (3, 0, 0)
    assert first["chunks_written"] > 0

    second = await ingest_corpus(fixture_corpus)
    assert (second["added"], second["updated"], second["unchanged"], second["chunks_written"]) == (0, 0, 3, 0)
    async with AsyncSessionLocal() as session:
        runs = (await session.execute(select(KbIngestRun))).scalars().all()
    assert len(runs) == 2


async def test_change_bumps_version_and_replaces_only_that_doc(fixture_corpus: Path) -> None:
    """Editing one file re-chunks only it, bumps its version, and the old text is gone."""
    await ingest_corpus(fixture_corpus)
    before_parking, before_prices = await chunk_ids("parking.md"), await chunk_ids("prices.md")

    path = fixture_corpus / "prices.md"
    path.write_text(path.read_text().replace("$90", "$99"))
    counts = await ingest_corpus(fixture_corpus)

    assert (counts["updated"], counts["unchanged"]) == (1, 2)
    docs = await docs_by_path()
    assert docs["prices.md"].version == 2 and docs["parking.md"].version == 1
    after_prices = await chunk_ids("prices.md")
    assert after_prices and after_prices.isdisjoint(before_prices)
    assert await chunk_ids("parking.md") == before_parking

    texts = [h.text for h in await vector_search("massage therapy session price", 5)]
    assert any("$99" in t for t in texts)
    assert not any("$90" in t for t in texts)


async def test_removed_file_is_deactivated_and_not_searched(fixture_corpus: Path) -> None:
    """Deleting a file sets is_active=false and its chunks stop coming back."""
    await ingest_corpus(fixture_corpus)
    (fixture_corpus / "parking.md").unlink()
    counts = await ingest_corpus(fixture_corpus)

    assert counts["removed"] == 1
    assert (await docs_by_path())["parking.md"].is_active is False
    hits = await vector_search("where can I lock my bicycle", 10)
    assert all(h.source_path != "parking.md" for h in hits)


async def test_supersedes_deactivates_the_old_doc(fixture_corpus: Path) -> None:
    """A doc's `supersedes` target is inactive and never returned, even for its unique content."""
    counts = await ingest_corpus(fixture_corpus)
    assert counts["superseded"] == 1
    docs = await docs_by_path()
    assert docs["old/prices.md"].is_active is False
    assert docs["prices.md"].is_active is True

    hits = await vector_search("hot stone treatment price", 10)
    assert all(h.source_path != "old/prices.md" for h in hits)

    # Removing the superseding doc brings the old one back.
    (fixture_corpus / "prices.md").unlink()
    await ingest_corpus(fixture_corpus)
    assert (await docs_by_path())["old/prices.md"].is_active is True


async def test_embedding_failure_leaves_old_chunks(fixture_corpus: Path) -> None:
    """If embedding raises mid-document, the old row and chunks stay and the next run retries."""
    from knowledge import embeddings

    await ingest_corpus(fixture_corpus)
    before = await chunk_ids("prices.md")
    old_hash = (await docs_by_path())["prices.md"].content_hash

    path = fixture_corpus / "prices.md"
    path.write_text(path.read_text().replace("$90", "$99"))

    async def failing_embed(texts: list[str]) -> list[list[float]]:
        """Embed the first passage, then fail like a crashed model."""
        embeddings.embed_passages(texts[:1])
        raise RuntimeError("embedding model crashed")

    with pytest.raises(RuntimeError, match="crashed"):
        await ingest_corpus(fixture_corpus, embed_fn=failing_embed)

    doc = (await docs_by_path())["prices.md"]
    assert (doc.version, doc.content_hash) == (1, old_hash)
    assert await chunk_ids("prices.md") == before

    retry = await ingest_corpus(fixture_corpus)
    assert retry["updated"] == 1
    assert (await docs_by_path())["prices.md"].version == 2


async def test_database_failure_mid_write_rolls_back(fixture_corpus: Path) -> None:
    """A failing chunk insert rolls back the doc update and the chunk delete together."""
    from knowledge import embeddings

    await ingest_corpus(fixture_corpus)
    before = await chunk_ids("prices.md")

    path = fixture_corpus / "prices.md"
    path.write_text(path.read_text().replace("$90", "$99"))

    async def bad_last_vector(texts: list[str]) -> list[list[float]]:
        """Real vectors, except the last has the wrong dimension so its INSERT fails."""
        vectors = await embeddings.aembed_passages(texts)
        return [*vectors[:-1], [0.1, 0.2, 0.3]]

    with pytest.raises(Exception, match="dimensions"):
        await ingest_corpus(fixture_corpus, embed_fn=bad_last_vector)

    assert (await docs_by_path())["prices.md"].version == 1
    assert await chunk_ids("prices.md") == before


# ---- slice 3: several strategies --------------------------------------------------------------

ALL_STRATEGIES = {"section", "section_min", "fixed", "fixed_titled"}


async def ids_by_strategy(source_path: str) -> dict[str, set]:
    """Chunk ids of one document, grouped by strategy."""
    async with AsyncSessionLocal() as session:
        rows = await session.execute(
            select(KbChunk.strategy, KbChunk.id).join(KbDocument).where(KbDocument.source_path == source_path)
        )
        out: dict[str, set] = {}
        for strategy, chunk_id in rows:
            out.setdefault(strategy, set()).add(chunk_id)
        return out


async def test_all_configured_strategies_ingested_and_idempotent(fixture_corpus: Path) -> None:
    """Default settings build all four strategies for every doc; a second run writes 0 chunks."""
    first = await ingest_corpus(fixture_corpus)
    for path in ("prices.md", "parking.md", "old/prices.md"):
        assert set(await ids_by_strategy(path)) == ALL_STRATEGIES
    second = await ingest_corpus(fixture_corpus)
    assert first["chunks_written"] > 0
    assert (second["unchanged"], second["updated"], second["chunks_written"]) == (3, 0, 0)


async def test_changed_doc_rebuilds_every_strategy(fixture_corpus: Path) -> None:
    """A content change replaces the chunks of ALL strategies (new ids), not only one."""
    await ingest_corpus(fixture_corpus)
    before = await ids_by_strategy("prices.md")
    path = fixture_corpus / "prices.md"
    path.write_text(path.read_text().replace("$90", "$99"))
    counts = await ingest_corpus(fixture_corpus)
    after = await ids_by_strategy("prices.md")
    assert counts["updated"] == 1 and set(after) == ALL_STRATEGIES
    for strategy in ALL_STRATEGIES:
        assert after[strategy].isdisjoint(before[strategy]), strategy
        texts = [h.text for h in await vector_search("massage therapy session price", 5, strategy)]
        assert any("$99" in t for t in texts) and not any("$90" in t for t in texts), strategy


async def test_single_strategy_run_on_changed_doc_still_rebuilds_all(fixture_corpus: Path) -> None:
    """The slice-1 bug: `--strategy fixed` on a changed doc must not leave the others empty."""
    await ingest_corpus(fixture_corpus)
    path = fixture_corpus / "prices.md"
    path.write_text(path.read_text().replace("$90", "$99"))
    await ingest_corpus(fixture_corpus, strategy="fixed")
    assert set(await ids_by_strategy("prices.md")) == ALL_STRATEGIES
    assert (await docs_by_path())["prices.md"].version == 2


async def test_force_one_strategy_rechunks_only_that_one(fixture_corpus: Path) -> None:
    """--strategy NAME --force replaces that strategy's chunks only; version unchanged."""
    await ingest_corpus(fixture_corpus)
    before = await ids_by_strategy("parking.md")
    counts = await ingest_corpus(fixture_corpus, strategy="section_min", force=True)
    after = await ids_by_strategy("parking.md")
    assert counts["updated"] == 3
    assert after["section_min"].isdisjoint(before["section_min"])
    for strategy in ALL_STRATEGIES - {"section_min"}:
        assert after[strategy] == before[strategy], strategy
    assert (await docs_by_path())["parking.md"].version == 1


async def test_newly_configured_strategy_is_filled_without_version_bump(
    fixture_corpus: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adding a strategy to the config builds only it on the next run; versions stay."""
    from config import settings

    monkeypatch.setattr(settings, "chunk_strategies", ["section"])
    await ingest_corpus(fixture_corpus)
    assert set(await ids_by_strategy("prices.md")) == {"section"}
    before = await ids_by_strategy("prices.md")
    monkeypatch.setattr(settings, "chunk_strategies", ["section", "fixed"])
    counts = await ingest_corpus(fixture_corpus)
    after = await ids_by_strategy("prices.md")
    assert counts["updated"] == 3 and set(after) == {"section", "fixed"}
    assert after["section"] == before["section"]
    assert (await docs_by_path())["prices.md"].version == 1


async def test_failure_in_last_strategy_rolls_back_every_strategy(fixture_corpus: Path) -> None:
    """All strategies of a changed doc are written in one transaction: a bad last insert keeps
    the old chunks of every strategy and the old version."""
    from knowledge import embeddings

    await ingest_corpus(fixture_corpus)
    before = await ids_by_strategy("prices.md")
    path = fixture_corpus / "prices.md"
    path.write_text(path.read_text().replace("$90", "$99"))
    calls = {"n": 0}

    async def bad_fourth_strategy(texts: list[str]) -> list[list[float]]:
        """Real vectors for the first three strategies; a wrong dimension in the fourth."""
        calls["n"] += 1
        vectors = await embeddings.aembed_passages(texts)
        return vectors if calls["n"] < 4 else [*vectors[:-1], [0.1, 0.2]]

    with pytest.raises(Exception, match="dimensions"):
        await ingest_corpus(fixture_corpus, embed_fn=bad_fourth_strategy)
    assert calls["n"] == 4
    assert await ids_by_strategy("prices.md") == before
    assert (await docs_by_path())["prices.md"].version == 1
