"""Reciprocal Rank Fusion math on hand-made lists (pure, no database)."""
import uuid

import pytest

from knowledge.retrieve import rrf_fuse


def ids(n: int) -> list[uuid.UUID]:
    """n fresh chunk ids."""
    return [uuid.uuid4() for _ in range(n)]


def test_scores_are_sum_of_reciprocal_ranks() -> None:
    """A chunk in both lists gets 1/(k+rv) + 1/(k+rl); one in a single list gets one term."""
    a, b, c = ids(3)
    fused = rrf_fuse([a, b], [b, c], k_rrf=60)
    by_id = {f.chunk_id: f for f in fused}
    assert by_id[b].rrf_score == pytest.approx(1 / 62 + 1 / 61)
    assert by_id[a].rrf_score == pytest.approx(1 / 61)
    assert by_id[c].rrf_score == pytest.approx(1 / 62)
    assert [f.chunk_id for f in fused] == [b, a, c]
    assert (by_id[b].vector_rank, by_id[b].lexical_rank) == (2, 1)
    assert (by_id[c].vector_rank, by_id[c].lexical_rank) == (None, 2)


def test_empty_lexical_list_keeps_vector_order() -> None:
    """No lexical hits: the fused order is the vector order, truncated to top_n."""
    v = ids(15)
    fused = rrf_fuse(v, [], top_n=10)
    assert [f.chunk_id for f in fused] == v[:10]
    assert all(f.lexical_rank is None for f in fused)


def test_disjoint_lists_interleave_with_vector_first_on_ties() -> None:
    """Disjoint lists: equal ranks tie exactly, and the vector chunk wins each tie."""
    v, lx = ids(3), ids(3)
    fused = rrf_fuse(v, lx, top_n=6)
    assert [f.chunk_id for f in fused] == [v[0], lx[0], v[1], lx[1], v[2], lx[2]]


def test_equal_scores_from_different_ranks_break_on_vector_rank() -> None:
    """(v1, l3) and (v3, l1) have the same score; the better vector rank goes first."""
    a, b, x, y = ids(4)
    fused = rrf_fuse([a, x, b], [b, y, a])
    assert fused[0].rrf_score == fused[1].rrf_score
    assert [f.chunk_id for f in fused[:2]] == [a, b]


def test_small_k_rrf_favours_a_single_top_rank() -> None:
    """Vector rank 1 only vs rank 5 in both lists: k=60 prefers agreement (2/65 > 1/61);
    k=1 prefers the single top rank (1/2 > 2/6)."""
    top, both = uuid.uuid4(), uuid.uuid4()
    v = [top, *ids(3), both]
    lx = [*ids(4), both]
    assert rrf_fuse(v, lx, k_rrf=60)[0].chunk_id == both
    assert rrf_fuse(v, lx, k_rrf=1)[0].chunk_id == top


def test_repeated_ids_are_rejected() -> None:
    """A ranked list must not hold one chunk twice."""
    a = uuid.uuid4()
    with pytest.raises(ValueError):
        rrf_fuse([a, a], [])
