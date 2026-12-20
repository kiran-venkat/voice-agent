"""Information-retrieval metrics for the retrieval evals. Pure functions, unit-tested.

Conventions:
- `ranks` is the list of 1-based ranks (within the retrieved top k) of a question's relevant
  chunks; an empty list means none was retrieved.
- recall@k here is the HIT RATE: the share of answerable questions with at least one relevant
  chunk in the top k. "Full" recall (relevant found / relevant total) is reported separately.
- Refusal rule: refuse when the top-1 score is below tau (score < tau refuses).
- Multi-fact questions (evidence_mode `all`): `group_ranks` holds, per evidence group, the
  first rank at which some retrieved chunk satisfies that group (None if none does). The
  question is answered at the rank where the LAST group is first covered (`answer_rank`);
  hit@k and RR are then computed from that single rank.
"""
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

BOOTSTRAP_RESAMPLES = 1000
BOOTSTRAP_SEED = 20261219


def hit_at_k(ranks: Sequence[int], k: int) -> float:
    """1.0 if any relevant chunk is ranked within the top k, else 0.0."""
    return 1.0 if any(r <= k for r in ranks) else 0.0


def full_recall_at_k(ranks: Sequence[int], relevant_total: int, k: int) -> float:
    """Relevant chunks found in the top k divided by all relevant chunks in the corpus."""
    if relevant_total <= 0:
        raise ValueError("relevant_total must be positive")
    return sum(1 for r in ranks if r <= k) / relevant_total


def reciprocal_rank(ranks: Sequence[int], k: int = 10) -> float:
    """1 / rank of the first relevant chunk if it is within the top k, else 0."""
    within = [r for r in ranks if r <= k]
    return 1.0 / min(within) if within else 0.0


def group_first_ranks(group_hits: Sequence[Sequence[bool]]) -> list[int | None]:
    """Per evidence group, the first 1-based rank whose chunk satisfies it (None if never).

    `group_hits[g][i]` is True when the chunk at rank i+1 satisfies group g.
    """
    return [next((i for i, hit in enumerate(row, start=1) if hit), None) for row in group_hits]


def answer_rank(ranks: Sequence[int], group_ranks: Sequence[int | None], mode: str) -> int | None:
    """Rank at which the question counts as answered: first relevant chunk (`any`) or the
    rank at which the last required group is first covered (`all`); None if never."""
    if mode == "any":
        return min(ranks) if ranks else None
    if mode == "all":
        if not group_ranks or any(r is None for r in group_ranks):
            return None
        return max(r for r in group_ranks if r is not None)
    raise ValueError(f"unknown evidence mode {mode!r}")


def hit_at_rank(rank: int | None, k: int) -> float:
    """1.0 if the question is answered within the top k (rank from answer_rank), else 0.0."""
    return 1.0 if rank is not None and rank <= k else 0.0


def rr_at_rank(rank: int | None, k: int = 10) -> float:
    """1 / answer rank if within the top k, else 0."""
    return 1.0 / rank if rank is not None and rank <= k else 0.0


def group_recall_at_k(group_ranks: Sequence[int | None], k: int) -> float:
    """Evidence groups covered within the top k divided by all groups (full recall for `all`)."""
    if not group_ranks:
        raise ValueError("group_ranks must be non-empty")
    return sum(1 for r in group_ranks if r is not None and r <= k) / len(group_ranks)


def auroc(positive: Sequence[float], negative: Sequence[float]) -> float:
    """Probability that a random positive outscores a random negative (ties count half).

    Here positives are answerable questions' top-1 scores, negatives unanswerable ones.
    """
    if len(positive) == 0 or len(negative) == 0:
        raise ValueError("AUROC needs at least one positive and one negative")
    pos = np.asarray(positive, dtype=float)[:, None]
    neg = np.asarray(negative, dtype=float)[None, :]
    return float(((pos > neg).sum() + 0.5 * (pos == neg).sum()) / (pos.size * neg.size))


@dataclass(frozen=True)
class RefusalRates:
    """Refusal outcome of one threshold on one set of questions."""

    tau: float
    correct_refusal: float | None  # unanswerable refused / unanswerable (None if no unanswerable)
    false_refusal: float | None  # answerable refused / answerable (None if no answerable)
    balanced_accuracy: float | None


def refusal_rates(answerable_top1: Sequence[float], unanswerable_top1: Sequence[float],
                  tau: float) -> RefusalRates:
    """Correct- and false-refusal rates for 'refuse if top-1 < tau'."""
    cr = (sum(1 for s in unanswerable_top1 if s < tau) / len(unanswerable_top1)
          if unanswerable_top1 else None)
    fr = (sum(1 for s in answerable_top1 if s < tau) / len(answerable_top1)
          if answerable_top1 else None)
    ba = (cr + (1 - fr)) / 2 if cr is not None and fr is not None else None
    return RefusalRates(tau=tau, correct_refusal=cr, false_refusal=fr, balanced_accuracy=ba)


def pick_threshold(answerable_top1: Sequence[float], unanswerable_top1: Sequence[float]) -> RefusalRates:
    """The tau that maximises balanced accuracy on these (dev) questions.

    Candidates are midpoints between adjacent distinct scores plus one below the minimum
    and one above the maximum. Ties go to the lower false-refusal rate, then the lower tau.
    """
    if not answerable_top1 or not unanswerable_top1:
        raise ValueError("threshold picking needs answerable and unanswerable questions")
    scores = sorted(set(answerable_top1) | set(unanswerable_top1))
    candidates = ([scores[0] - 1e-6]
                  + [(a + b) / 2 for a, b in zip(scores, scores[1:])]
                  + [scores[-1] + 1e-6])
    best: RefusalRates | None = None
    for tau in candidates:
        r = refusal_rates(answerable_top1, unanswerable_top1, tau)
        if best is None or (r.balanced_accuracy, -r.false_refusal) > (best.balanced_accuracy, -best.false_refusal):
            best = r
    assert best is not None
    return best


def bootstrap_ci(values: Sequence[float], stat: Callable[[np.ndarray], float] = np.mean,
                 resamples: int = BOOTSTRAP_RESAMPLES, seed: int = BOOTSTRAP_SEED) -> tuple[float, float]:
    """Percentile 95% CI of `stat` over questions resampled with replacement."""
    arr = np.asarray(values, dtype=float)
    if arr.size == 0:
        raise ValueError("bootstrap needs at least one value")
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, arr.size, size=(resamples, arr.size))
    stats = np.array([stat(arr[row]) for row in idx])
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return float(lo), float(hi)


def bootstrap_two_sample_ci(positive: Sequence[float], negative: Sequence[float],
                            stat: Callable[[np.ndarray, np.ndarray], float],
                            resamples: int = BOOTSTRAP_RESAMPLES,
                            seed: int = BOOTSTRAP_SEED) -> tuple[float, float]:
    """Percentile 95% CI of a two-group statistic, resampling each group separately."""
    pos = np.asarray(positive, dtype=float)
    neg = np.asarray(negative, dtype=float)
    if pos.size == 0 or neg.size == 0:
        raise ValueError("bootstrap needs both groups")
    rng = np.random.default_rng(seed)
    stats = []
    for _ in range(resamples):
        p = pos[rng.integers(0, pos.size, pos.size)]
        n = neg[rng.integers(0, neg.size, neg.size)]
        stats.append(stat(p, n))
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return float(lo), float(hi)


def rate_with_ci(values: Sequence[float]) -> dict:
    """Mean of per-question values with n and a bootstrap 95% CI (None when n = 0)."""
    if not values:
        return {"value": None, "n": 0, "ci95": None}
    lo, hi = bootstrap_ci(values)
    return {"value": float(np.mean(values)), "n": len(values), "ci95": [lo, hi]}


def percentile(values: Sequence[float], q: float) -> float | None:
    """The q-th percentile (linear interpolation), or None for no values."""
    return float(np.percentile(values, q)) if values else None


@dataclass(frozen=True)
class PairedDiff:
    """Mean per-question difference (b - a) with a paired bootstrap CI and win/loss counts."""

    mean_diff: float
    ci95: tuple[float, float]
    n: int
    better: int  # questions where b > a
    worse: int  # questions where b < a
    same: int

    @property
    def excludes_zero(self) -> bool:
        """True when the 95% CI lies entirely above or below 0."""
        return self.ci95[0] > 0 or self.ci95[1] < 0


def paired_bootstrap_diff(a: Sequence[float], b: Sequence[float], resamples: int = BOOTSTRAP_RESAMPLES,
                          seed: int = BOOTSTRAP_SEED) -> PairedDiff:
    """Paired bootstrap of mean(b - a): questions are resampled together, so each keeps its pair."""
    x, y = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if x.shape != y.shape or x.size == 0:
        raise ValueError("paired bootstrap needs two equal-length, non-empty lists")
    d = y - x
    lo, hi = bootstrap_ci(list(d), np.mean, resamples, seed)
    return PairedDiff(float(d.mean()), (lo, hi), int(d.size), int((d > 0).sum()), int((d < 0).sum()),
                      int((d == 0).sum()))


# ---- slice 5: candidate recall, constrained threshold, paired AUROC ----------------------------

def pool_hit(group_ranks: Sequence[int | None], mode: str) -> float:
    """1.0 if a candidate pool can answer the question: some evidence group is covered (`any`), or
    every group is covered (`all`). `group_ranks` are first ranks within the pool (None = absent)."""
    if mode == "any":
        return 1.0 if any(r is not None for r in group_ranks) else 0.0
    if mode == "all":
        return 1.0 if group_ranks and all(r is not None for r in group_ranks) else 0.0
    raise ValueError(f"unknown evidence mode {mode!r}")


def threshold_for_max_false_refusal(answerable_top1: Sequence[float], unanswerable_top1: Sequence[float],
                                    max_false_refusal: float = 0.10) -> RefusalRates:
    """The highest tau whose false-refusal rate is <= max_false_refusal (so the most unanswerable
    questions are refused within that limit). Same candidate taus as pick_threshold."""
    if not answerable_top1 or not unanswerable_top1:
        raise ValueError("threshold picking needs answerable and unanswerable questions")
    scores = sorted(set(answerable_top1) | set(unanswerable_top1))
    candidates = ([scores[0] - 1e-6]
                  + [(a + b) / 2 for a, b in zip(scores, scores[1:])]
                  + [scores[-1] + 1e-6])
    ok = [refusal_rates(answerable_top1, unanswerable_top1, t) for t in candidates]
    ok = [r for r in ok if r.false_refusal is not None and r.false_refusal <= max_false_refusal + 1e-12]
    return max(ok, key=lambda r: r.tau)  # the lowest candidate always refuses nothing, so ok is non-empty


@dataclass(frozen=True)
class PairedAurocDiff:
    """AUROC(b) - AUROC(a) on the same questions, with a paired bootstrap 95% CI."""

    auroc_a: float
    auroc_b: float
    diff: float
    ci95: tuple[float, float]
    n_pos: int
    n_neg: int

    @property
    def excludes_zero(self) -> bool:
        """True when the 95% CI lies entirely above or below 0."""
        return self.ci95[0] > 0 or self.ci95[1] < 0


def paired_bootstrap_auroc_diff(pos_a: Sequence[float], neg_a: Sequence[float], pos_b: Sequence[float],
                                neg_b: Sequence[float], resamples: int = BOOTSTRAP_RESAMPLES,
                                seed: int = BOOTSTRAP_SEED) -> PairedAurocDiff:
    """Paired bootstrap of AUROC(b) - AUROC(a).

    pos_a[i] and pos_b[i] are the two runs' refusal scores for the same answerable question i (neg
    likewise for unanswerable ones). Each resample draws answerable and unanswerable questions with
    replacement (separately, as the single-run AUROC CI does, so every resample has both classes),
    keeps each question's pair, and recomputes both AUROCs on it.
    """
    pa, na, pb, nb = (np.asarray(x, dtype=float) for x in (pos_a, neg_a, pos_b, neg_b))
    if pa.shape != pb.shape or na.shape != nb.shape or pa.size == 0 or na.size == 0:
        raise ValueError("paired AUROC needs equal-length, non-empty positive and negative lists")
    rng = np.random.default_rng(seed)
    diffs = []
    for _ in range(resamples):
        ip = rng.integers(0, pa.size, pa.size)
        ineg = rng.integers(0, na.size, na.size)
        diffs.append(auroc(pb[ip], nb[ineg]) - auroc(pa[ip], na[ineg]))
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    a, b = auroc(pa, na), auroc(pb, nb)
    return PairedAurocDiff(a, b, b - a, (float(lo), float(hi)), int(pa.size), int(na.size))
