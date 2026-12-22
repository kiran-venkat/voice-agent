"""Unit tests for metrics_ir and the label helpers, on hand-computed examples (no DB)."""
import math

import numpy as np
import pytest

from evals.retrieval import labels, metrics_ir as m


def test_hit_at_k() -> None:
    """Hit if any relevant rank is <= k."""
    assert m.hit_at_k([3, 7], 1) == 0.0
    assert m.hit_at_k([3, 7], 3) == 1.0
    assert m.hit_at_k([], 10) == 0.0


def test_hit_rate_over_questions() -> None:
    """Four questions with first ranks 1, 2, 5 and none -> hit@1 1/4, @3 2/4, @5 3/4."""
    qs = [[1], [2, 9], [5], []]
    assert np.mean([m.hit_at_k(r, 1) for r in qs]) == 0.25
    assert np.mean([m.hit_at_k(r, 3) for r in qs]) == 0.5
    assert np.mean([m.hit_at_k(r, 5) for r in qs]) == 0.75


def test_full_recall() -> None:
    """Two of three relevant chunks in the top 5 -> 2/3; at k=2 only one -> 1/3."""
    assert m.full_recall_at_k([2, 4, 11], 3, 5) == pytest.approx(2 / 3)
    assert m.full_recall_at_k([2, 4, 11], 3, 2) == pytest.approx(1 / 3)
    assert m.full_recall_at_k([], 2, 10) == 0.0
    with pytest.raises(ValueError):
        m.full_recall_at_k([1], 0, 10)


def test_reciprocal_rank_and_mrr() -> None:
    """RR uses the first relevant rank within k: ranks 1, 4, 12(@10 -> 0) -> MRR (1 + 0.25 + 0)/3."""
    assert m.reciprocal_rank([4, 2]) == 0.5
    assert m.reciprocal_rank([12], k=10) == 0.0
    mrr = np.mean([m.reciprocal_rank(r) for r in ([1], [4], [12])])
    assert mrr == pytest.approx(1.25 / 3)


def test_auroc_hand_computed() -> None:
    """pos [0.9, 0.7, 0.5], neg [0.6, 0.5]: pairs won 1+1+1+1+0+0.5(tie) = 4.5 of 6 -> 0.75."""
    assert m.auroc([0.9, 0.7, 0.5], [0.6, 0.5]) == pytest.approx(0.75)
    assert m.auroc([0.9], [0.1]) == 1.0
    assert m.auroc([0.1], [0.9]) == 0.0
    with pytest.raises(ValueError):
        m.auroc([], [0.1])


def test_refusal_rates() -> None:
    """tau 0.65: answerable [0.9, 0.7, 0.6] -> 1 of 3 refused; unanswerable [0.62, 0.7] -> 1 of 2."""
    r = m.refusal_rates([0.9, 0.7, 0.6], [0.62, 0.7], 0.65)
    assert r.false_refusal == pytest.approx(1 / 3)
    assert r.correct_refusal == 0.5
    assert r.balanced_accuracy == pytest.approx((0.5 + 2 / 3) / 2)
    assert m.refusal_rates([0.9], [], 0.5).correct_refusal is None


def test_refusal_is_strictly_below_tau() -> None:
    """A score equal to tau is answered, not refused."""
    assert m.refusal_rates([0.7], [0.7], 0.7).false_refusal == 0.0


def test_pick_threshold_separable() -> None:
    """Perfectly separated scores -> BA 1.0 with tau between 0.6 (max neg) and 0.8 (min pos)."""
    r = m.pick_threshold([0.8, 0.9], [0.5, 0.6])
    assert r.balanced_accuracy == 1.0
    assert r.tau == pytest.approx(0.7)
    assert r.correct_refusal == 1.0 and r.false_refusal == 0.0


def test_pick_threshold_overlapping() -> None:
    """pos [0.6, 0.8, 0.9], neg [0.5, 0.7]. Best BA: tau 0.65 -> CR 1/2, FR 1/3 -> 0.583;
    tau 0.75 -> CR 1, FR 1/3 -> 0.833 (best); tau 0.55 -> CR 1/2, FR 0 -> 0.75."""
    r = m.pick_threshold([0.6, 0.8, 0.9], [0.5, 0.7])
    assert r.tau == pytest.approx(0.75)
    assert r.balanced_accuracy == pytest.approx((1 + 2 / 3) / 2)


def test_pick_threshold_tie_prefers_lower_false_refusal() -> None:
    """pos [0.6, 0.9], neg [0.7]: tau 0.65 (FR 1/2, CR 0 -> .25), tau 0.8 (FR 1/2, CR 1 -> .75),
    tau 0.599 (FR 0, CR 0 -> .5). Unique best is 0.8."""
    r = m.pick_threshold([0.6, 0.9], [0.7])
    assert r.tau == pytest.approx(0.8)
    # Equal BA candidates: pos [0.5], neg [0.5] -> every tau gives BA 0.5; lowest FR wins (tau below 0.5).
    tie = m.pick_threshold([0.5], [0.5])
    assert tie.false_refusal == 0.0 and tie.tau < 0.5


def test_bootstrap_ci_constant_and_deterministic() -> None:
    """A constant sample has a zero-width CI; the same seed gives the same CI."""
    assert m.bootstrap_ci([1.0, 1.0, 1.0]) == (1.0, 1.0)
    vals = [1, 0, 1, 1, 0, 1, 0, 1, 1, 1]
    a, b = m.bootstrap_ci(vals), m.bootstrap_ci(vals)
    assert a == b
    assert a[0] <= 0.7 <= a[1]


def test_rate_with_ci_empty() -> None:
    """No questions -> value None, n 0."""
    assert m.rate_with_ci([]) == {"value": None, "n": 0, "ci95": None}


def test_two_sample_ci_contains_point() -> None:
    """The AUROC CI contains the point estimate for a mixed sample."""
    pos, neg = [0.9, 0.8, 0.75, 0.6], [0.7, 0.62, 0.5]
    lo, hi = m.bootstrap_two_sample_ci(pos, neg, m.auroc)
    assert lo <= m.auroc(pos, neg) <= hi


def test_evidence_matching_normalises_case_and_whitespace() -> None:
    """All strings of a group must appear in one chunk, case- and whitespace-insensitive."""
    chunk = labels.normalise("Fee Schedule 2027 > Physiotherapy: Service: Physiotherapy  initial\nassessment; New patient: $160.")
    assert labels.group_satisfied(["physiotherapy initial assessment", "$160"], chunk)
    assert not labels.group_satisfied(["physiotherapy initial assessment", "$140"], chunk)
    assert labels.chunk_is_relevant([["nothing here"], ["New patient: $160"]], chunk)


def test_overlap_measure() -> None:
    """Content tokens after stopwords and stemming: 'fees' matches 'fee'; fillers ignored."""
    assert labels.content_tokens("um, how much are the fees?") == {"fee"}
    assert labels.overlap("um what are the fees for physio", "Fee schedule: physiotherapy $160") == 0.5
    assert labels.overlap("um uh", "anything") == 0.0
    assert math.isclose(labels.overlap("cancellation fees", "late cancellation fee"), 1.0)


def test_schema_errors_catch_bad_labels() -> None:
    """Evidence on an unanswerable question, a missing kind and a human dev question are errors."""
    raw = [
        {"id": "q001", "question": "x", "source": "human", "split": "dev", "category": "pricing",
         "answerable": False, "evidence": [["a"]]},
        {"id": "q001", "question": "y", "source": "generated", "split": "test", "category": "nope",
         "answerable": True},
    ]
    errs = "\n".join(labels.schema_errors(raw))
    assert "human questions must be in the test split" in errs
    assert "must have no evidence" in errs
    assert "unanswerable_kind" in errs
    assert "duplicate id" in errs
    assert "category 'nope'" in errs
    assert "needs evidence groups" in errs


# ---- multi-fact (evidence_mode: all) ------------------------------------------------------

def test_group_first_ranks() -> None:
    """Per group, the first rank whose chunk satisfies it; None if no retrieved chunk does."""
    hits = [[False, False, False, True, False, True],   # group A: ranks 4 and 6 -> 4
            [False, False, False, False, False, True],  # group B: rank 6
            [False] * 6]                                 # group C: never
    assert m.group_first_ranks(hits) == [4, 6, None]


def test_q023_pattern_all_mode() -> None:
    """q023: price fact at rank 4, discount fact at rank 6 -> miss at k=5, hit at k=10, RR 1/6."""
    group_ranks = [4, 6]
    rank = m.answer_rank(ranks=[4, 6], group_ranks=group_ranks, mode="all")
    assert rank == 6
    assert m.hit_at_rank(rank, 5) == 0.0
    assert m.hit_at_rank(rank, 10) == 1.0
    assert m.rr_at_rank(rank, 10) == pytest.approx(1 / 6)
    assert m.group_recall_at_k(group_ranks, 5) == 0.5
    assert m.group_recall_at_k(group_ranks, 10) == 1.0


def test_q023_pattern_any_mode_is_lenient() -> None:
    """The same ranks under `any` count as a hit at k=5 with RR 1/4 (the old, lenient grading)."""
    rank = m.answer_rank(ranks=[4, 6], group_ranks=[4, 6], mode="any")
    assert rank == 4
    assert m.hit_at_rank(rank, 5) == 1.0
    assert m.rr_at_rank(rank, 10) == 0.25


def test_all_mode_missing_group_never_hits() -> None:
    """One group never covered -> no answer rank, hit 0 at every k, RR 0, group recall 2/3."""
    group_ranks = [1, 2, None]
    rank = m.answer_rank([1, 2], group_ranks, "all")
    assert rank is None
    assert m.hit_at_rank(rank, 10) == 0.0
    assert m.rr_at_rank(rank) == 0.0
    assert m.group_recall_at_k(group_ranks, 10) == pytest.approx(2 / 3)


def test_all_mode_one_chunk_covers_every_group() -> None:
    """A single chunk at rank 2 covering both groups -> answered at rank 2, RR 0.5."""
    rank = m.answer_rank([2], [2, 2], "all")
    assert rank == 2 and m.rr_at_rank(rank) == 0.5 and m.hit_at_rank(rank, 1) == 0.0


def test_all_mode_beyond_k_for_rr() -> None:
    """Last group first covered at rank 12 -> RR@10 is 0 and hit@10 is 0."""
    assert m.rr_at_rank(m.answer_rank([3, 12], [3, 12], "all"), 10) == 0.0
    assert m.hit_at_rank(12, 10) == 0.0


def test_answer_rank_rejects_unknown_mode() -> None:
    """Only `any` and `all` are valid."""
    with pytest.raises(ValueError):
        m.answer_rank([1], [1], "some")


def test_schema_evidence_mode_rules() -> None:
    """multi_doc needs mode all; mode all needs >= 2 groups; external must be test."""
    base = {"id": "q901", "question": "x", "source": "generated", "split": "dev",
            "category": "pricing", "answerable": True}
    assert labels.schema_errors([{**base, "evidence": [["a"], ["b"]], "tags": ["multi_doc"],
                                  "evidence_mode": "all"}]) == []
    errs = labels.schema_errors([{**base, "evidence": [["a"], ["b"]], "tags": ["multi_doc"]}])
    assert any("evidence_mode: all" in e for e in errs)
    errs = labels.schema_errors([{**base, "evidence": [["a"]], "evidence_mode": "all"}])
    assert any("at least two evidence groups" in e for e in errs)
    errs = labels.schema_errors([{**base, "evidence": [["a"]], "evidence_mode": "some"}])
    assert any("evidence_mode 'some'" in e for e in errs)
    errs = labels.schema_errors([{**base, "source": "external", "evidence": [["a"]]}])
    assert any("external questions must be in the test split" in e for e in errs)


def test_paired_bootstrap_diff_counts_and_ci() -> None:
    """Mean of b - a, better/worse/same counts, deterministic CI; identical runs give [0, 0]."""
    a = [1.0, 0.5, 0.0, 1.0, 0.25]
    b = [1.0, 1.0, 0.0, 0.5, 1.0]
    p = m.paired_bootstrap_diff(a, b)
    assert p.mean_diff == pytest.approx((0 + 0.5 + 0 - 0.5 + 0.75) / 5)
    assert (p.n, p.better, p.worse, p.same) == (5, 2, 1, 2)
    assert p.ci95[0] <= p.mean_diff <= p.ci95[1]
    assert m.paired_bootstrap_diff(a, b) == p
    same = m.paired_bootstrap_diff(a, a)
    assert same.ci95 == (0.0, 0.0) and not same.excludes_zero
    up = m.paired_bootstrap_diff([0.0] * 10, [1.0] * 10)
    assert up.excludes_zero
    with pytest.raises(ValueError):
        m.paired_bootstrap_diff([1.0], [1.0, 0.0])


# ---- slice 5 ---------------------------------------------------------------------------------

def test_pool_hit_any_and_all() -> None:
    """any: one covered group is enough; all: every group must be covered."""
    assert m.pool_hit([None, 4], "any") == 1.0
    assert m.pool_hit([None, None], "any") == 0.0
    assert m.pool_hit([2, None], "all") == 0.0
    assert m.pool_hit([2, 9], "all") == 1.0
    with pytest.raises(ValueError):
        m.pool_hit([1], "some")


def test_candidate_recall_on_hand_made_pools() -> None:
    """Three questions over hand-made pools: recall = 2/3 (the multi-fact one misses a group)."""
    from evals.retrieval.candidate_recall import pool_covers

    pool = [labels.normalise(t) for t in ["Physio initial assessment: $160.", "Parking is free.",
                                          "Lab hours: 7 am to 3 pm."]]
    q1 = pool_covers([["physio initial assessment", "$160"]], "any", pool)  # in pool
    q2 = pool_covers([["lab hours", "7 am"], ["self-pay discount"]], "all", pool)  # second group absent
    q3 = pool_covers([["self-pay discount"], ["parking is free"]], "any", pool)  # alternative group
    assert (q1, q2, q3) == (1.0, 0.0, 1.0)
    assert np.mean([q1, q2, q3]) == pytest.approx(2 / 3)
    assert pool_covers([["physio"]], "any", []) == 0.0


def test_threshold_for_max_false_refusal() -> None:
    """Highest tau with false refusal <= 0.10: with 10 answerable, one may be refused."""
    pos = [0.1, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.92, 0.95, 0.99]
    neg = [0.05, 0.2, 0.55, 0.65]
    r = m.threshold_for_max_false_refusal(pos, neg, 0.10)
    assert r.false_refusal == pytest.approx(0.1)
    assert r.tau == pytest.approx(0.35)  # midpoint 0.2..0.5: refuses 0.1 (ans) and 0.05, 0.2 (unans)
    assert r.correct_refusal == pytest.approx(0.5)
    r0 = m.threshold_for_max_false_refusal(pos, neg, 0.0)
    assert r0.false_refusal == 0.0 and r0.tau == pytest.approx(0.075)


def test_paired_auroc_diff_toy() -> None:
    """Identical runs: diff 0 and CI [0, 0]; a perfect run vs a random-ish one: positive diff."""
    pos_a, neg_a = [0.6, 0.4, 0.7, 0.5], [0.55, 0.45, 0.3]
    same = m.paired_bootstrap_auroc_diff(pos_a, neg_a, pos_a, neg_a, resamples=200)
    assert same.diff == 0.0 and same.ci95 == (0.0, 0.0) and not same.excludes_zero
    pos_b, neg_b = [5.0, 4.0, 6.0, 4.5], [-1.0, -2.0, 0.0]  # another scale: AUROC is rank-based
    d = m.paired_bootstrap_auroc_diff(pos_a, neg_a, pos_b, neg_b, resamples=500)
    assert d.auroc_b == 1.0
    assert d.auroc_a == pytest.approx(m.auroc(pos_a, neg_a))
    assert d.diff == pytest.approx(1.0 - d.auroc_a)
    assert d.ci95[0] >= 0.0 and d.ci95[1] <= 1.0
    with pytest.raises(ValueError):
        m.paired_bootstrap_auroc_diff(pos_a, neg_a, pos_b[:2], neg_b)


def test_threshold_for_fr_target_005() -> None:
    """--fr-target 0.05 (slice 6 gate): with 20 answerable, exactly one may be refused."""
    pos = [0.30] + [0.60 + 0.01 * i for i in range(19)]
    neg = [0.10, 0.40, 0.65]
    r = m.threshold_for_max_false_refusal(pos, neg, 0.05)
    assert r.false_refusal == pytest.approx(0.05)
    assert r.tau == pytest.approx(0.50)  # midpoint 0.40..0.60: refuses 0.30 (ans) and 0.10, 0.40 (unans)
    assert r.correct_refusal == pytest.approx(2 / 3)
