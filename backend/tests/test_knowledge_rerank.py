"""Reranker wrapper (slice 5): ordering, union dedupe, empty input, and the real models when cached.

The pure tests use hand-made candidates and scores. The model tests run only if the model is
already in the fastembed cache (no network in tests); otherwise they are skipped with a reason.
The candidate-pool test ingests the real corpus into the test database.
"""
import uuid
from dataclasses import dataclass

import pytest

from knowledge import rerank


@dataclass(frozen=True)
class Cand:
    """A minimal rerank candidate."""

    text: str
    vector_rank: int | None
    lexical_rank: int | None
    cid: uuid.UUID = uuid.UUID(int=0)


def cands(n: int) -> list[Cand]:
    """n candidates with vector ranks 1..n."""
    return [Cand(f"passage {i}", i, None, uuid.uuid4()) for i in range(1, n + 1)]


def test_every_candidate_returned_exactly_once_in_score_order() -> None:
    """Output is a permutation of the input, ranks 1..n, sorted by score descending."""
    cs = cands(6)
    scores = [0.1, 3.0, -2.0, 7.5, 3.0, -9.0]
    out = rerank.order_by_scores(cs, scores)
    assert sorted(id(r.candidate) for r in out) == sorted(id(c) for c in cs)
    assert [r.rank for r in out] == [1, 2, 3, 4, 5, 6]
    assert [r.rerank_score for r in out] == sorted(scores, reverse=True)
    assert [r.vector_rank for r in out] == [4, 2, 5, 1, 3, 6]  # keeps original ranks


def test_ties_go_to_better_vector_then_lexical_rank() -> None:
    """Equal scores: better vector rank first; a lexical-only candidate ranks after; then lexical rank."""
    a = Cand("a", 3, None)
    b = Cand("b", 1, 5)
    c = Cand("c", None, 2)
    d = Cand("d", None, 1)
    out = rerank.order_by_scores([a, b, c, d], [1.0, 1.0, 1.0, 1.0])
    assert [r.candidate.text for r in out] == ["b", "a", "d", "c"]


def test_nan_scores_sort_last() -> None:
    """A NaN score never outranks a real one."""
    cs = cands(3)
    out = rerank.order_by_scores(cs, [float("nan"), -5.0, 2.0])
    assert [r.candidate for r in out] == [cs[2], cs[1], cs[0]]


def test_mismatched_lengths_raise() -> None:
    """One score per candidate."""
    with pytest.raises(ValueError):
        rerank.order_by_scores(cands(2), [1.0])


async def test_empty_candidates_return_empty_and_refuse() -> None:
    """No candidates: [] without loading a model; the refusal decision is 'refuse' for any tau."""
    out = await rerank.rerank("minilm", "anything", [])
    assert out == []
    assert rerank.top_score(out) == rerank.EMPTY_SCORE
    assert rerank.answerable(out, -1e6) is False
    assert rerank.score("minilm", "anything", []) == []


def test_answerable_uses_top1_against_tau() -> None:
    """score >= tau answers, < tau refuses."""
    out = rerank.order_by_scores(cands(2), [0.5, -1.0])
    assert rerank.answerable(out, 0.5) is True
    assert rerank.answerable(out, 0.51) is False


def test_union_dedupes_and_keeps_order() -> None:
    """Primary order first, then unseen secondary items in their order; duplicates dropped."""
    ids = [uuid.uuid4() for _ in range(5)]
    vec = [Cand("v", i, None, ids[i - 1]) for i in (1, 2, 3)]  # ids 0,1,2
    lex = [Cand("l", None, 1, ids[2]), Cand("l", None, 2, ids[3]), Cand("l", None, 3, ids[0]),
           Cand("l", None, 4, ids[4])]
    pool = rerank.dedupe_union(vec, lex, key=lambda c: c.cid)
    assert [c.cid for c in pool] == [ids[0], ids[1], ids[2], ids[3], ids[4]]
    assert len({c.cid for c in pool}) == len(pool)
    assert pool[:3] == vec
    with pytest.raises(ValueError):
        rerank.dedupe_union([vec[0], vec[0]], [], key=lambda c: c.cid)


def test_unknown_reranker_key() -> None:
    """Only the two planned models are accepted."""
    with pytest.raises(ValueError):
        rerank.model_id("cohere")


@pytest.mark.parametrize("name", ["minilm", "bge"])
async def test_real_model_orders_relevant_first(name: str) -> None:
    """The cached model ranks the physio fee passage first and returns every passage once."""
    if not rerank.is_cached(name):
        pytest.skip(f"{rerank.model_id(name)} not in the fastembed cache (tests do not download)")
    cs = [Cand("Maple Grove Family Clinic > Parking: Free parking is behind the building.", 1, None),
          Cand("Fee Schedule 2027 > Physiotherapy: Service: Physiotherapy initial assessment; "
               "New patient: $160; Returning patient: $140.", 2, None),
          Cand("Vaccinations > Flu shots: Seasonal flu shots cost $25.", 3, None)]
    out = await rerank.rerank(name, "how much is a first physio visit", cs)
    assert len(out) == 3 and {id(r.candidate) for r in out} == {id(c) for c in cs}
    assert out[0].candidate is cs[1]
    assert out[0].rerank_score > out[1].rerank_score >= out[2].rerank_score
    assert all(t < rerank.MAX_PAIR_TOKENS for t in rerank.pair_token_counts(name, "q", [c.text for c in cs]))


@pytest.mark.usefixtures("clean_kb")
async def test_candidate_pool_union_is_deduped_superset_of_vec() -> None:
    """union pool = vec pool + lexical-only chunks, no repeats; ranks recorded from each list."""
    from knowledge.ingest import DEFAULT_CORPUS, ingest_corpus
    from knowledge.retrieve import candidate_pool

    await ingest_corpus(DEFAULT_CORPUS, strategy="section_min")
    q = "how much is the late cancellation fee"
    vec, t_vec, _ = await candidate_pool(q, 10, "vec", "section_min")
    uni, t_uni, _ = await candidate_pool(q, 10, "union", "section_min")
    assert len(vec) == 10 and "lexical" not in t_vec and "lexical" in t_uni
    ids = [h.chunk_id for h in uni]
    assert len(ids) == len(set(ids)) and 10 <= len(ids) <= 20
    assert ids[:10] == [h.chunk_id for h in vec]
    assert [h.rank for h in uni] == list(range(1, len(uni) + 1))
    assert all(h.vector_rank is None and h.lexical_rank is not None for h in uni[10:])
    assert all(h.lexical_rank is None for h in vec)
    assert any(h.lexical_rank is not None for h in uni[:10])  # some chunk is in both lists
