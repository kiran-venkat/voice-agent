"""Offline retrieval eval: run every question of a split through vector, lexical (Postgres FTS,
not BM25), hybrid (RRF) or rerank (cross-encoder over a candidate pool) search, optionally
topic-filtered, and score it.

    cd backend
    PYTHONPATH=. .venv/bin/python -m evals.retrieval.run_retrieval --split dev --mode vector \\
        --index exact --strategy fixed --out evals/retrieval/results/dev_vector_exact_fixed_s3.json
    PYTHONPATH=. .venv/bin/python -m evals.retrieval.run_retrieval --split test --mode vector \\
        --index exact --strategy fixed --out evals/retrieval/results/test_vector_exact_fixed_s3.json --final

--strategy picks the chunking strategy that is searched; relevance is computed over that
strategy's chunks. The summary also reports the LLM context cost (tokens of the top-3 and top-5
chunks per question), the strategy's chunk count and the evidence groups it splits.

No LLM and no network: embeddings are local (fastembed), the database is the local
`voice_agent` DB, read in READ ONLY transactions.

Rules that keep the numbers honest:
- The refusal threshold tau is picked on DEV (max balanced accuracy of "refuse if top-1 < tau").
  A test run reads tau from the matching dev results file and refuses to run if that file
  was made with a different config, corpus or dev question set.
- --split test needs --final and a clean tree under backend/ (results/ excluded). It never
  overwrites a results file and appends one line per run to results/test_runs.log.
- --split test also needs >= 20 held-out questions (source external or human). "external" is
  reported as "held-out, different author", never as human-written.
- Multi-fact questions (evidence_mode: all) count as answered only at the rank where the
  last evidence group is first covered; see metrics_ir.

Rerank mode (slice 5): `--mode rerank --candidates vec|union --n 10|20 --reranker minilm|bge`.
The pool is vector top-N (vec) or vector top-N ∪ lexical(OR) top-N (union, deduped); the whole
pool is reranked and the top k kept. The refusal score is the top-1 rerank logit. The summary adds
candidate recall (the answer is in the pool; every evidence group for evidence_mode all). Every
run also reports a second threshold, tau_fr10: the highest dev tau with dev false refusal <= 0.10.
`--baseline FILE` (same split and questions) adds paired-bootstrap RR@10 and AUROC differences.
"""
import argparse
import asyncio
import hashlib
import json
import logging
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from evals.retrieval import metrics_ir as m
from evals.retrieval.corpus_db import chunks_fingerprint, corpus_fingerprint, database_name, load_chunks
from evals.retrieval.labels import (
    HELD_OUT_SOURCES, QUESTIONS_FILE, Question, chunk_is_relevant, group_satisfied, load_questions,
    questions_digest,
)
from knowledge.retrieve import FUSION_DEPTH

logger = logging.getLogger(__name__)

RESULTS_DIR = Path(__file__).parent / "results"
TEST_LOG = RESULTS_DIR / "test_runs.log"
HIT_CUTOFFS = (1, 3, 5, 10)
BACKEND_DIR = Path(__file__).resolve().parents[2]
MIN_HELD_OUT = 20
# Default dev results file a test run takes tau from (slice 3: one per strategy).
DEV_RESULTS_PATTERN = "dev_{mode}_{index}_{strategy}_s3.json"
CONTEXT_CUTOFFS = (3, 5)
SOURCE_LABELS = {
    "generated": "generated (same author as the corpus)",
    "external": "external (held-out, different author)",
    "human": "human (written by the user)",
}


# ---- reproducibility -------------------------------------------------------------------------

def _git(*args: str) -> str:
    """Run a git command in backend/ and return stdout."""
    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=BACKEND_DIR).stdout.strip()


def git_commit() -> str:
    """Short commit hash of the code and labels under test."""
    return _git("rev-parse", "--short", "HEAD")


def git_dirty() -> bool:
    """True if backend/ has uncommitted changes, ignoring retrieval results (outputs, not inputs)."""
    return bool(_git("status", "--porcelain", "--", ".", ":(exclude)evals/retrieval/results"))


def git_dirty_repo() -> bool:
    """True if anything in the whole repository is uncommitted (recorded, not enforced)."""
    return bool(_git("status", "--porcelain", "--", ".."))


def file_sha256(path: Path) -> str:
    """sha256 of a file's bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---- scoring ---------------------------------------------------------------------------------

def _hit_rates(rows: list[dict], k: int) -> dict:
    """recall@c (hit rate) for every cutoff c <= k, plus MRR@10 and full recall, with CIs.

    Hits and RR use each row's answer_rank, so `all` questions need every evidence group.
    """
    out: dict = {}
    for c in HIT_CUTOFFS:
        if c <= k:
            out[f"recall@{c}_hit"] = m.rate_with_ci([m.hit_at_rank(r["answer_rank"], c) for r in rows])
    out["mrr@10"] = m.rate_with_ci([m.rr_at_rank(r["answer_rank"], min(10, k)) for r in rows])
    multi = [r for r in rows if r["evidence_mode"] == "any" and r["relevant_total"] > 1]
    multi_fact = [r for r in rows if r["evidence_mode"] == "all"]
    for c in (5, 10):
        if c <= k:
            out[f"full_recall@{c}_multi_relevant"] = m.rate_with_ci(
                [m.full_recall_at_k(r["relevant_ranks"], r["relevant_total"], c) for r in multi])
            out[f"group_recall@{c}_multi_fact"] = m.rate_with_ci(
                [m.group_recall_at_k(r["group_first_ranks"], c) for r in multi_fact])
    return out


def summarise(rows: list[dict], k: int, tau: float | None, tau_fr10: float | None = None,
              tau_frt: float | None = None) -> dict:
    """Metrics for one subset of question rows: hit rates, MRR, separation, AUROC, refusals."""
    ans = [r for r in rows if r["answerable"]]
    una = [r for r in rows if not r["answerable"]]
    pos = [r["top1_score"] for r in ans]
    neg = [r["top1_score"] for r in una]
    out: dict = {"n_answerable": len(ans), "n_unanswerable": len(una)}
    if ans:
        out.update(_hit_rates(ans, k))
    out["top1_score"] = {
        "answerable_mean": float(np.mean(pos)) if pos else None,
        "answerable_median": m.percentile(pos, 50),
        "unanswerable_mean": float(np.mean(neg)) if neg else None,
        "unanswerable_median": m.percentile(neg, 50),
        "unanswerable_max": max(neg) if neg else None,
    }
    if pos and neg:
        lo, hi = m.bootstrap_two_sample_ci(pos, neg, m.auroc)
        out["auroc_top1"] = {"value": m.auroc(pos, neg), "n_pos": len(pos), "n_neg": len(neg), "ci95": [lo, hi]}
    if tau is not None:
        out["tau"] = tau
        out["correct_refusal"] = m.rate_with_ci([1.0 if s < tau else 0.0 for s in neg])
        out["false_refusal"] = m.rate_with_ci([1.0 if s < tau else 0.0 for s in pos])
    if tau_fr10 is not None:
        out["tau_fr10"] = tau_fr10
        out["correct_refusal_fr10"] = m.rate_with_ci([1.0 if s < tau_fr10 else 0.0 for s in neg])
        out["false_refusal_fr10"] = m.rate_with_ci([1.0 if s < tau_fr10 else 0.0 for s in pos])
    if tau_frt is not None:  # --fr-target: highest dev tau with dev false refusal <= the target
        out["tau_frt"] = tau_frt
        out["correct_refusal_frt"] = m.rate_with_ci([1.0 if s < tau_frt else 0.0 for s in neg])
        out["false_refusal_frt"] = m.rate_with_ci([1.0 if s < tau_frt else 0.0 for s in pos])
    pool = [r for r in ans if r.get("candidate_hit") is not None]
    if pool:
        out["candidate_recall"] = m.rate_with_ci([r["candidate_hit"] for r in pool])
    return out


def _group_by(rows: list[dict], key: Callable[[dict], list[str]]) -> dict[str, list[dict]]:
    """Rows grouped by one or more keys per row."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        for g in key(r):
            groups.setdefault(g, []).append(r)
    return dict(sorted(groups.items()))


def tau_bootstrap(pos: list[float], neg: list[float]) -> list[float]:
    """95% interval of the dev-picked tau when dev questions are resampled (shows its fragility)."""
    rng = np.random.default_rng(m.BOOTSTRAP_SEED)
    taus = []
    p, n = np.asarray(pos), np.asarray(neg)
    for _ in range(m.BOOTSTRAP_RESAMPLES):
        taus.append(m.pick_threshold(list(p[rng.integers(0, p.size, p.size)]),
                                     list(n[rng.integers(0, n.size, n.size)])).tau)
    lo, hi = np.percentile(taus, [2.5, 97.5])
    return [float(lo), float(hi)]


def context_tokens(rows: list[dict]) -> dict:
    """Tokens of the top-3 / top-5 chunks per question (what the LLM would read): mean with a
    bootstrap CI, p95, over every question of the run (answerable or not)."""
    out = {}
    for c in CONTEXT_CUTOFFS:
        values = [float(r["context_tokens"][f"top{c}"]) for r in rows]
        out[f"top{c}"] = {**m.rate_with_ci(values), "p95": m.percentile(values, 95)}
    return out


def build_summary(rows: list[dict], k: int, tau: float | None, tau_fr10: float | None = None,
                  tau_frt: float | None = None) -> dict:
    """Overall and per-subset summaries."""
    t = (tau, tau_fr10, tau_frt)
    return {
        "overall": summarise(rows, k, *t),
        "context_tokens": context_tokens(rows),
        "by_category": {g: summarise(rs, k, *t) for g, rs in _group_by(rows, lambda r: [r["category"]]).items()},
        "by_source": {g: summarise(rs, k, *t) for g, rs in _group_by(rows, lambda r: [r["source"]]).items()},
        "by_tag": {g: summarise(rs, k, *t) for g, rs in _group_by(rows, lambda r: r["tags"]).items()},
        "by_unanswerable_kind": {
            g: summarise(rs, k, *t)
            for g, rs in _group_by([r for r in rows if not r["answerable"]],
                                   lambda r: [r["unanswerable_kind"]]).items()
        },
    }


# ---- running ---------------------------------------------------------------------------------

def relevant_ids(q: Question, chunks: list) -> set[str]:
    """Ids of searchable chunks that satisfy any evidence group of the question."""
    return {str(c.chunk_id) for c in chunks if c.searchable and chunk_is_relevant(q.evidence, c.text_norm)}


def gold_topics(q: Question, chunks: list) -> set[str]:
    """Topics of the documents holding the question's relevant chunks (computed, not labelled)."""
    return {c.topic for c in chunks if c.searchable and chunk_is_relevant(q.evidence, c.text_norm)}


def filter_drops_answer(q: Question, chunks: list, topics: set[str] | None) -> bool:
    """True when the topic filter leaves no way to answer: `any` - no relevant chunk inside the
    topics; `all` - some evidence group has no satisfying chunk inside the topics."""
    if topics is None or not q.answerable:
        return False
    inside = [c for c in chunks if c.searchable and c.topic in topics]
    covered = [any(group_satisfied(g, c.text_norm) for c in inside) for g in q.evidence]
    return not any(covered) if q.evidence_mode == "any" else not all(covered)


def filter_topics_for(q: Question, chunks: list, topic_filter: str) -> set[str] | None:
    """The topic set to filter on for this question (None = no filter)."""
    from knowledge.topics import predict_topics

    if topic_filter == "predicted":
        return predict_topics(q.question)
    if topic_filter == "gold":
        return gold_topics(q, chunks) if q.answerable else None  # upper bound only
    return None


async def search_once(question: str, args: argparse.Namespace, topics: set[str] | None) -> object:
    """One retrieval in the configured mode; returns a knowledge.retrieve.RankedResult.

    Rerank mode returns the WHOLE reranked pool (run_questions keeps the top k and uses the pool
    for candidate recall); topic filters do not apply to it.
    """
    from knowledge.retrieve import RankedHit, RankedResult, hybrid_search, lexical_search_timed, \
        rerank_search, vector_search_index_mode

    if args.mode == "rerank":
        return await rerank_search(question, args.k, args.n, args.candidates, args.reranker, args.strategy,
                                   args.lexical_query, args.index, keep_pool=True)

    if args.mode == "vector":
        r = await vector_search_index_mode(question, args.k, args.index, args.strategy, topics)
        hits = [RankedHit(h.chunk_id, h.source_path, h.title, h.heading_path, h.version, h.effective_date,
                          h.text, i, i, None, h.score, None, None) for i, h in enumerate(r.hits, start=1)]
        return RankedResult(hits, r.timings_ms, r.access_path)
    if args.mode == "lexical":
        return await lexical_search_timed(question, args.k, args.strategy, args.lexical_query, topics)
    return await hybrid_search(question, args.k, args.strategy, args.lexical_query, topics,
                               args.k_rrf, index=args.index)


def refusal_score(hits: list, mode: str) -> float:
    """Score the refusal threshold uses: top-1 cosine (vector), cosine of the fused rank-1
    (hybrid), ts_rank_cd of the top-1 (lexical, not comparable with cosine), top-1 rerank logit
    (rerank). No hits: 0 (cosine/ts_rank_cd), knowledge.rerank.EMPTY_SCORE (rerank)."""
    if mode == "rerank":
        from knowledge.rerank import EMPTY_SCORE

        return float(hits[0].rerank_score) if hits else EMPTY_SCORE
    if not hits:
        return 0.0
    return float(hits[0].lexical_score if mode == "lexical" else hits[0].cosine)


async def run_questions(questions: list[Question], chunks: list, args: argparse.Namespace) -> list[dict]:
    """Retrieve for every question (from this strategy's chunks) and build its result row."""
    from knowledge.topics import predict_topics

    norm = {str(c.chunk_id): c.text_norm for c in chunks}
    tokens = {str(c.chunk_id): c.token_count for c in chunks}
    rows = []
    for q in questions:
        topics = filter_topics_for(q, chunks, args.topic_filter)
        result = await search_once(q.question, args, topics)
        unknown = [h.chunk_id for h in result.hits if str(h.chunk_id) not in norm]
        if unknown:
            raise RuntimeError(f"{q.id}: search returned chunks outside strategy {args.strategy!r}: {unknown}")
        pool_info: dict = {}
        if args.mode == "rerank":
            from knowledge.rerank import pair_token_counts

            pool = result.hits
            pool_groups = m.group_first_ranks(
                [[group_satisfied(g, norm[str(h.chunk_id)]) for h in pool] for g in q.evidence])
            pair_tokens = pair_token_counts(args.reranker, q.question, [h.text for h in pool])
            pool_info = {
                "pool_size": len(pool),
                "candidate_hit": m.pool_hit(pool_groups, q.evidence_mode) if q.answerable else None,
                "max_pair_tokens": max(pair_tokens, default=0),
                "pairs_over_512": sum(t > 512 for t in pair_tokens),
            }
            result = type(result)(pool[:args.k], result.timings_ms, result.access_path)
        rel = relevant_ids(q, chunks) if q.answerable else set()
        group_ranks = m.group_first_ranks(
            [[group_satisfied(g, norm[str(h.chunk_id)]) for h in result.hits] for g in q.evidence])
        top = [{"rank": h.rank, "chunk_id": str(h.chunk_id), "source_path": h.source_path,
                "heading_path": h.heading_path,
                "score": round(refusal_score([h], args.mode), 6),
                "cosine": None if h.cosine is None else round(h.cosine, 6),
                "vector_rank": h.vector_rank, "lexical_rank": h.lexical_rank,
                "lexical_score": None if h.lexical_score is None else round(h.lexical_score, 6),
                "rrf_score": None if h.rrf_score is None else round(h.rrf_score, 6),
                "rerank_score": None if h.rerank_score is None else round(h.rerank_score, 6),
                "tokens": tokens[str(h.chunk_id)]}
               for h in result.hits]
        order_key = [h.rrf_score if args.mode == "hybrid" else refusal_score([h], args.mode)
                     for h in result.hits]
        relevant_ranks = [t["rank"] for t in top if t["chunk_id"] in rel]
        predicted = predict_topics(q.question)
        gold = gold_topics(q, chunks) if q.answerable else None
        rows.append({
            "id": q.id, "question": q.question, "source": q.source, "split": q.split,
            "category": q.category, "answerable": q.answerable,
            "unanswerable_kind": q.unanswerable_kind, "tags": q.tags,
            "evidence_mode": q.evidence_mode,
            "top": top,
            "relevant_ranks": relevant_ranks,
            "relevant_total": len(rel),
            "group_first_ranks": group_ranks,
            "answer_rank": m.answer_rank(relevant_ranks, group_ranks, q.evidence_mode) if q.answerable else None,
            "context_tokens": {f"top{c}": sum(t["tokens"] for t in top[:c]) for c in CONTEXT_CUTOFFS},
            "top1_score": refusal_score(result.hits, args.mode),
            "scores_sorted": all(a >= b for a, b in zip(order_key, order_key[1:])),
            "access_path": result.access_path or "n/a",
            "predicted_topics": sorted(predicted) if predicted is not None else None,
            "gold_topics": sorted(gold) if gold is not None else None,
            "filter_topics": sorted(topics) if topics is not None else None,
            "filter_drops_answer": filter_drops_answer(q, chunks, topics),
            "predicted_drops_answer": filter_drops_answer(q, chunks, predicted),
            "timings_ms": {key: round(v, 3) for key, v in result.timings_ms.items() if key != "pool_size"},
            **pool_info,
        })
    return rows


def topic_stats(rows: list[dict]) -> dict:
    """How the keyword topic predictor does against computed gold topics (answerable only).

    coverage: share with a prediction (not None). Among covered: keeps_answer = the predicted
    filter still allows the answer (no evidence group lost); exact = predicted == gold;
    superset = predicted contains every gold topic. Unanswerable coverage is reported too
    (a prediction there narrows the search for a question with no answer).
    """
    ans = [r for r in rows if r["answerable"]]
    una = [r for r in rows if not r["answerable"]]
    covered = [r for r in ans if r["predicted_topics"] is not None]

    def rate(xs: list[float]) -> dict:
        """Rate with CI."""
        return m.rate_with_ci(xs)

    return {
        "n_answerable": len(ans),
        "coverage_answerable": rate([1.0 if r["predicted_topics"] is not None else 0.0 for r in ans]),
        "coverage_unanswerable": rate([1.0 if r["predicted_topics"] is not None else 0.0 for r in una]),
        "keeps_answer_when_covered": rate([0.0 if r["predicted_drops_answer"] else 1.0 for r in covered]),
        "exact_when_covered": rate([1.0 if set(r["predicted_topics"]) == set(r["gold_topics"]) else 0.0
                                    for r in covered]),
        "superset_when_covered": rate([1.0 if set(r["gold_topics"]) <= set(r["predicted_topics"]) else 0.0
                                       for r in covered]),
        "mean_predicted_size": float(np.mean([len(r["predicted_topics"]) for r in covered])) if covered else None,
        "mean_gold_size": float(np.mean([len(r["gold_topics"]) for r in ans])) if ans else None,
        "drops_answer_ids": [r["id"] for r in covered if r["predicted_drops_answer"]],
    }


def load_dev_tau(path: Path, meta: dict, dev_digest: str) -> tuple[float, float | None]:
    """(tau, tau_fr10) from a dev results file, after checking it matches this run's config and dev
    set. tau_fr10 is None for files made before slice 5."""
    if not path.exists():
        raise SystemExit(f"Refusing to run: dev results {path} not found (run the dev split first).")
    dev = json.loads(path.read_text())
    dm = dev["meta"]
    # pre-slice-4 / pre-slice-5 files lack these keys
    defaults = {"lexical_query": None, "topic_filter": "none", "k_rrf": None, "candidates": None,
                "rerank_n": None, "reranker": None}
    for key in ("mode", "index", "k", "strategy", "embedding_model", "corpus_fingerprint", "chunks_fingerprint",
                "lexical_query", "topic_filter", "k_rrf", "candidates", "rerank_n", "reranker"):
        if dm.get(key, defaults.get(key)) != meta[key]:
            raise SystemExit(f"Refusing to run: {path} has {key}={dm.get(key)!r}, this run has {meta[key]!r}.")
    if dm.get("split") != "dev" or dm.get("questions_digest") != dev_digest:
        raise SystemExit(f"Refusing to run: {path} was not made on the current dev question set.")
    fr10 = dev["threshold"].get("tau_fr10")
    return float(dev["threshold"]["tau"]), (float(fr10) if fr10 is not None else None)


def headline(summary: dict) -> str:
    """One-line headline for logs."""
    o = summary["overall"]

    def v(key: str) -> str:
        """Format one rate."""
        x = o.get(key)
        return f"{x['value']:.3f}" if x and x.get("value") is not None else "-"

    au = o.get("auroc_top1", {}).get("value")
    ctx = summary.get("context_tokens", {})
    tok = " ".join(f"ctx_top{c}={ctx[f'top{c}']['value']:.0f}" for c in CONTEXT_CUTOFFS if f"top{c}" in ctx)
    return (f"hit@1={v('recall@1_hit')} hit@3={v('recall@3_hit')} hit@5={v('recall@5_hit')} "
            f"hit@10={v('recall@10_hit')} MRR@10={v('mrr@10')} AUROC={au:.3f} tau={o.get('tau', float('nan')):.4f} "
            f"correct_refusal={v('correct_refusal')} false_refusal={v('false_refusal')} {tok} "
            f"n_ans={o['n_answerable']} n_unans={o['n_unanswerable']}")


def _check_guards(args: argparse.Namespace, questions: list[Question]) -> None:
    """Refuse test runs that would not be reproducible or that break the run rules."""
    if args.split == "test" and not args.final:
        raise SystemExit("Refusing to run: --split test requires --final (test is run once per final config).")
    if args.final and args.split != "test":
        raise SystemExit("--final is only for --split test.")
    if args.topic_filter == "gold" and args.split != "dev":
        raise SystemExit("Refusing to run: --topic-filter gold is a dev-only upper bound.")
    if args.mode == "lexical" and args.index != "exact":
        raise SystemExit("--index applies to vector search; lexical mode takes --index exact only.")
    if args.mode == "rerank" and args.topic_filter != "none":
        raise SystemExit("--topic-filter is not supported with --mode rerank.")
    if args.mode == "rerank" and args.k > args.n:
        raise SystemExit("--k must be <= --n in rerank mode (the pool has at least n chunks only for vec).")
    if args.split == "test":
        if git_dirty():
            raise SystemExit("Refusing to run: uncommitted changes under backend/ (commit first).")
        if Path(args.out).exists():
            raise SystemExit(f"Refusing to run: {args.out} exists; test results are never overwritten.")
        held_out = [q for q in questions if q.source in HELD_OUT_SOURCES and q.split == "test"]
        if len(held_out) < MIN_HELD_OUT:
            raise SystemExit(f"Refusing to run: {len(held_out)} held-out test questions (source in "
                             f"{sorted(HELD_OUT_SOURCES)}); need >= {MIN_HELD_OUT}.")


async def run(args: argparse.Namespace) -> dict:
    """Run one configuration and write the results file."""
    from knowledge import embeddings

    all_questions = load_questions()
    _check_guards(args, all_questions)
    questions = [q for q in all_questions if q.split == args.split]
    dev_digest = questions_digest([q for q in all_questions if q.split == "dev"])

    corpus_fp, n_docs = await corpus_fingerprint()
    if not corpus_fp:
        raise SystemExit(f"Refusing to run: no active documents in database {database_name()}.")
    chunks = await load_chunks(args.strategy)
    searchable = [c for c in chunks if c.searchable]
    models = {c.embedding_model for c in searchable}
    if models != {embeddings.model_name()}:
        raise SystemExit(f"Refusing to run: chunk embedding models {models} != configured {embeddings.model_name()}.")

    meta = {
        "started": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_commit(), "git_dirty": git_dirty(), "git_dirty_repo": git_dirty_repo(),
        "split": args.split, "final": args.final, "mode": args.mode, "index": args.index, "k": args.k,
        "lexical_query": (args.lexical_query if args.mode in ("lexical", "hybrid")
                          or (args.mode == "rerank" and args.candidates == "union") else None),
        "topic_filter": args.topic_filter,
        "topic_filter_note": {"none": "no filter", "predicted": "keyword map (knowledge.topics), no filter "
                              "when it has no confident prediction",
                              "gold": "UPPER BOUND ONLY: topics of the docs holding the relevant chunks; "
                                      "unanswerable questions are not filtered"}[args.topic_filter],
        "k_rrf": args.k_rrf if args.mode == "hybrid" else None,
        "candidates": args.candidates if args.mode == "rerank" else None,
        "rerank_n": args.n if args.mode == "rerank" else None,  # NOT "n": that key holds question counts
        "reranker": args.reranker if args.mode == "rerank" else None,
        "fusion_depth": FUSION_DEPTH if args.mode == "hybrid" else None,
        "strategy": args.strategy, "embedding_model": embeddings.model_name(),
        "database": database_name(),
        "corpus_fingerprint": corpus_fp, "active_documents": n_docs,
        "chunks_fingerprint": chunks_fingerprint(chunks), "searchable_chunks": len(searchable),
        "searchable_chunk_tokens": {"mean": float(np.mean([c.token_count for c in searchable])),
                                    "max": max(c.token_count for c in searchable)},
        "questions_file_sha256": file_sha256(QUESTIONS_FILE),
        "questions_digest": questions_digest(questions),
        "n": {
            "questions": len(questions),
            "answerable": sum(q.answerable for q in questions),
            "unanswerable": sum(not q.answerable for q in questions),
            "by_source": {s: sum(q.source == s for q in questions) for s in SOURCE_LABELS},
            "multi_fact": sum(q.evidence_mode == "all" for q in questions),
        },
        "metric_notes": {
            "recall@k_hit": "recall@k (hit rate): share of answerable questions answered within the top k: "
                            ">=1 relevant chunk (evidence_mode any) or every evidence group covered (all)",
            "mrr@10": "1 / answer rank; for evidence_mode all, the rank where the last group is first covered",
            "full_recall": "relevant found in top k / relevant total, over `any` questions with >1 relevant chunk",
            "group_recall": "evidence groups covered in top k / groups, over `all` (multi-fact) questions",
            "sources": SOURCE_LABELS,
            "refusal": {"vector": "refuse if top-1 cosine < tau",
                        "hybrid": "refuse if cosine of the fused rank-1 chunk < tau (RRF scores are not calibrated)",
                        "lexical": "refuse if ts_rank_cd of the top-1 < tau (0 if no match); NOT comparable "
                                   "with cosine AUROC",
                        "rerank": "refuse if the top-1 cross-encoder logit < tau (raw logit, no sigmoid; a tau "
                                  "belongs to one model)"}[args.mode]
                       + "; tau picked on dev by max balanced accuracy; tau_fr10 = highest dev tau with dev "
                         "false refusal <= 0.10",
            "candidate_recall": "rerank only: share of answerable questions whose candidate pool (before "
                                "reranking) holds the answer (every evidence group for evidence_mode all)",
            "lexical": "Postgres full-text search (to_tsvector('english', heading_path || ' ' || text), "
                       "ts_rank_cd); not BM25",
            "ci95": f"percentile bootstrap, {m.BOOTSTRAP_RESAMPLES} resamples, seed {m.BOOTSTRAP_SEED}",
            "latency": "vector: embed = query embedding (warm model), query = SQL execute only (excludes "
                       "connection checkout, SET LOCAL and the EXPLAIN check); lexical/hybrid: per stage incl. "
                       "connection checkout (hybrid vector stage includes the EXPLAIN check). End-to-end "
                       "latency is measured separately by evals.retrieval.latency",
            "context_tokens": "sum of the model-tokenizer token counts ([CLS]/[SEP] included) of the "
                              "top-3 / top-5 chunks per question, over all questions of the split",
            "split_groups": "evidence groups of this split's answerable questions that some active "
                            "clinic document contains whole but no chunk of that document does "
                            "(validate.split_groups); counts only",
        },
    }
    from evals.retrieval.validate import BROCHURE_PATH, load_doc_texts, split_groups

    answerable_qs = [q for q in questions if q.answerable]
    doc_texts = load_doc_texts({c.source_path for c in searchable if c.source_path != BROCHURE_PATH})
    meta["split_groups"] = {"split": len(split_groups(answerable_qs, chunks, doc_texts)),
                            "groups": sum(len(q.evidence) for q in answerable_qs)}

    # Warm-up (not recorded): loads the model(s) and opens a pooled connection.
    t0 = time.perf_counter()
    await embeddings.aembed_query("warm up")
    if args.mode == "rerank":
        from knowledge import rerank as rr

        meta["reranker_model_id"] = rr.model_id(args.reranker)
        rr.get_model(args.reranker)
        meta["reranker_load_seconds"] = rr.load_seconds.get(args.reranker)
        t1 = time.perf_counter()
        rr.score(args.reranker, "warm up", ["first call"])
        meta["reranker_first_call_ms"] = round((time.perf_counter() - t1) * 1000, 3)
    await search_once("warm up", args, None)
    meta["warmup_seconds"] = round(time.perf_counter() - t0, 3)
    meta["model_load_seconds"] = embeddings.load_seconds

    rows = await run_questions(questions, chunks, args)

    pos = [r["top1_score"] for r in rows if r["answerable"]]
    neg = [r["top1_score"] for r in rows if not r["answerable"]]
    if args.split == "dev":
        pick = m.pick_threshold(pos, neg)
        fr10 = m.threshold_for_max_false_refusal(pos, neg, 0.10)
        threshold = {"tau": pick.tau, "picked_on": "dev (this run)", "dev_balanced_accuracy": pick.balanced_accuracy,
                     "tau_bootstrap_ci95": tau_bootstrap(pos, neg),
                     "tau_fr10": fr10.tau,
                     **({"fr_target": args.fr_target,
                         "tau_frt": m.threshold_for_max_false_refusal(pos, neg, args.fr_target).tau}
                        if args.fr_target is not None else {}),
                     "note": "refusal rates below are in-sample on dev; quote test numbers only"}
    else:
        dev_path = Path(args.dev_results or RESULTS_DIR / DEV_RESULTS_PATTERN.format(
            mode=args.mode, index=args.index, strategy=args.strategy))
        tau, tau_fr10 = load_dev_tau(dev_path, meta, dev_digest)
        threshold = {"tau": tau, "tau_fr10": tau_fr10, "picked_on": str(dev_path)}
    tau = threshold["tau"]
    for r in rows:
        r["refused"] = r["top1_score"] < tau

    stages = sorted({key for r in rows for key in r["timings_ms"]})
    latency = {}
    for stage in stages:
        vals = [r["timings_ms"][stage] for r in rows if stage in r["timings_ms"]]
        latency[stage] = {"p50": m.percentile(vals, 50), "p95": m.percentile(vals, 95), "n": len(vals)}
    summary = build_summary(rows, args.k, tau, threshold.get("tau_fr10"), threshold.get("tau_frt"))
    summary["topic_predictor"] = topic_stats(rows)
    filtered = [r for r in rows if r["filter_topics"] is not None]
    summary["topic_filter_applied"] = {
        "filter": args.topic_filter, "questions_filtered": len(filtered),
        "answerable_filtered": sum(r["answerable"] for r in filtered),
        "answer_excluded_by_filter": [r["id"] for r in filtered if r["filter_drops_answer"]],
    }
    output = {
        "meta": meta,
        "threshold": threshold,
        "summary": summary,
        "latency_ms": latency,
        "checks": {
            "access_paths": sorted({r["access_path"] for r in rows}),
            "questions_with_unsorted_scores": [r["id"] for r in rows if not r["scores_sorted"]],
            "questions_with_fewer_than_k_hits": [r["id"] for r in rows if len(r["top"]) < args.k],
            "rerank_pairs_over_512_tokens": (sum(r["pairs_over_512"] for r in rows)
                                             if args.mode == "rerank" else None),
            "rerank_max_pair_tokens": (max(r["max_pair_tokens"] for r in rows) if args.mode == "rerank" else None),
            "brochure_top1": [r["id"] for r in rows if r["top"] and r["top"][0]["source_path"].endswith(
                "partner-lab-brochure.pdf")],
        },
        "questions": rows,
    }
    if args.baseline:
        output["paired_vs_baseline"] = paired_vs_baseline(rows, Path(args.baseline), meta)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, indent=1, default=str) + "\n")
    if args.split == "test":
        line = (f"{meta['started']}\tcommit={meta['git_commit']}\tdirty={meta['git_dirty']}\tsplit=test"
                f"\tmode={args.mode}\tlexical={meta['lexical_query']}\ttopic_filter={args.topic_filter}\tk_rrf={meta['k_rrf']}"
                f"\tcandidates={meta['candidates']}\tn={meta['rerank_n']}\treranker={meta['reranker']}"
                f"\tindex={args.index}\tk={args.k}\tstrategy={args.strategy}"
                f"\tcorpus={corpus_fp[:12]}\tout={out.name}\t{headline(output['summary'])}\n")
        with TEST_LOG.open("a") as f:
            f.write(line)
    return output


def paired_vs_baseline(rows: list[dict], path: Path, meta: dict) -> dict:
    """Paired-bootstrap RR@10 and AUROC differences (this run - baseline) on the same questions.

    Only aggregates are returned (allowed on test); the baseline must be the same split and question
    set. RR: answerable questions; AUROC: refusal scores of both runs (each run's own score scale).
    """
    base = json.loads(path.read_text())
    bm = base["meta"]
    if bm["split"] != meta["split"] or bm["questions_digest"] != meta["questions_digest"]:
        raise SystemExit(f"Refusing: baseline {path} is not the same split/question set.")
    k = min(10, meta["k"], bm["k"])
    by_id = {r["id"]: r for r in base["questions"]}
    ans = [r for r in rows if r["answerable"]]
    una = [r for r in rows if not r["answerable"]]
    rr = m.paired_bootstrap_diff([m.rr_at_rank(by_id[r["id"]]["answer_rank"], k) for r in ans],
                                 [m.rr_at_rank(r["answer_rank"], k) for r in ans])
    au = m.paired_bootstrap_auroc_diff([by_id[r["id"]]["top1_score"] for r in ans],
                                       [by_id[r["id"]]["top1_score"] for r in una],
                                       [r["top1_score"] for r in ans], [r["top1_score"] for r in una])
    return {
        "baseline": path.name,
        "rr@10_diff": {"mean": rr.mean_diff, "ci95": list(rr.ci95), "n": rr.n, "better": rr.better,
                       "worse": rr.worse, "same": rr.same, "excludes_zero": rr.excludes_zero},
        "auroc_diff": {"baseline": au.auroc_a, "this": au.auroc_b, "diff": au.diff, "ci95": list(au.ci95),
                       "n_pos": au.n_pos, "n_neg": au.n_neg, "excludes_zero": au.excludes_zero},
        "note": "this run minus baseline; paired bootstrap, questions resampled with their pairs "
                "(AUROC: answerable and unanswerable resampled separately)",
    }


def log_report(output: dict) -> None:
    """Log a readable headline table."""
    s = output["summary"]

    def fmt(x: dict | None) -> str:
        """value [lo, hi] (n)."""
        if not x or x.get("value") is None:
            return "-"
        return f"{x['value']:.3f} [{x['ci95'][0]:.3f}, {x['ci95'][1]:.3f}] (n={x['n']})"

    meta = output["meta"]
    logger.info("split=%s mode=%s lexical=%s topic_filter=%s k_rrf=%s index=%s k=%d commit=%s dirty=%s access=%s",
                meta["split"], meta["mode"], meta["lexical_query"], meta["topic_filter"], meta["k_rrf"],
                meta["index"], meta["k"], meta["git_commit"], meta["git_dirty"], output["checks"]["access_paths"])
    for name, sub in [("overall", s["overall"]),
                      *[(f"source={SOURCE_LABELS.get(k, k)}", v) for k, v in s["by_source"].items()]]:
        logger.info("\n[%s]", name)
        for key in ("recall@1_hit", "recall@3_hit", "recall@5_hit", "recall@10_hit", "mrr@10",
                    "correct_refusal", "false_refusal"):
            if key in sub:
                logger.info("  %-16s %s", key, fmt(sub[key]))
        au = sub.get("auroc_top1")
        if au:
            logger.info("  %-16s %.3f [%.3f, %.3f] (pos=%d, neg=%d)", "auroc_top1", au["value"], *au["ci95"],
                        au["n_pos"], au["n_neg"])
    logger.info("\n[by tag] (small n: read as direction only)")
    for tag, sub in s["by_tag"].items():
        logger.info("  %-16s n_ans=%-3d hit@1=%s MRR@10=%s", tag, sub["n_answerable"],
                    fmt(sub.get("recall@1_hit")), fmt(sub.get("mrr@10")))
    logger.info("\ntau=%.4f (%s)", output["threshold"]["tau"], output["threshold"]["picked_on"])
    o = s["overall"]
    if "tau_fr10" in o:
        logger.info("tau_fr10=%.4f correct_refusal=%s false_refusal=%s", o["tau_fr10"],
                    fmt(o.get("correct_refusal_fr10")), fmt(o.get("false_refusal_fr10")))
    if "tau_frt" in o:
        logger.info("tau_frt=%.4f (fr target %.2f) correct_refusal=%s false_refusal=%s", o["tau_frt"],
                    output["threshold"]["fr_target"], fmt(o.get("correct_refusal_frt")),
                    fmt(o.get("false_refusal_frt")))
        for kind, sub in s["by_unanswerable_kind"].items():
            logger.info("  refusal@frt %-15s n=%d correct=%s", kind, sub["n_unanswerable"],
                        fmt(sub.get("correct_refusal_frt")))
    if "candidate_recall" in o:
        logger.info("candidate recall (pool): %s", fmt(o["candidate_recall"]))
    for kind, sub in s["by_unanswerable_kind"].items():
        logger.info("  refusal %-15s n=%d correct=%s correct@fr10=%s", kind, sub["n_unanswerable"],
                    fmt(sub.get("correct_refusal")), fmt(sub.get("correct_refusal_fr10")))
    if "paired_vs_baseline" in output:
        p = output["paired_vs_baseline"]
        logger.info("vs %s: RR@10 %+.3f [%+.3f, %+.3f] (%d better, %d worse) | AUROC %.3f -> %.3f, %+.3f "
                    "[%+.3f, %+.3f]", p["baseline"], p["rr@10_diff"]["mean"], *p["rr@10_diff"]["ci95"],
                    p["rr@10_diff"]["better"], p["rr@10_diff"]["worse"], p["auroc_diff"]["baseline"],
                    p["auroc_diff"]["this"], p["auroc_diff"]["diff"], *p["auroc_diff"]["ci95"])
    logger.info("latency ms: %s", " | ".join(f"{k} p50={v['p50']:.2f} p95={v['p95']:.2f}"
                                             for k, v in output["latency_ms"].items()))
    logger.info("topic predictor: %s", {k: (v["value"] if isinstance(v, dict) else v)
                                        for k, v in s["topic_predictor"].items()})
    logger.info("topic filter applied: %s", s["topic_filter_applied"])
    logger.info("checks: %s", {k: v for k, v in output["checks"].items() if k != "access_paths"})
    ctx = s["context_tokens"]
    logger.info("strategy=%s searchable_chunks=%d split_groups=%s | context tokens top-3 mean=%.0f p95=%.0f, "
                "top-5 mean=%.0f p95=%.0f", meta["strategy"], meta["searchable_chunks"], meta["split_groups"],
                ctx["top3"]["value"], ctx["top3"]["p95"], ctx["top5"]["value"], ctx["top5"]["p95"])


def main() -> None:
    """Parse args and run."""
    parser = argparse.ArgumentParser(description="Offline retrieval eval (no LLM).")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--mode", choices=["vector", "lexical", "hybrid", "rerank"], default="vector")
    parser.add_argument("--candidates", choices=["vec", "union"], default="vec",
                        help="rerank: vector top-N, or vector top-N ∪ lexical(OR) top-N")
    parser.add_argument("--n", type=int, choices=[10, 20], default=20, help="rerank: candidates per source")
    parser.add_argument("--reranker", choices=["minilm", "bge"], default="minilm")
    parser.add_argument("--baseline", help="results file of the same split to pair against (RR@10, AUROC)")
    parser.add_argument("--lexical-query", choices=["and", "or"], default="or",
                        help="lexical/hybrid: AND or OR of the question's lexemes")
    parser.add_argument("--topic-filter", choices=["none", "predicted", "gold"], default="none",
                        help="gold = dev-only UPPER BOUND (topics of the relevant chunks' docs)")
    parser.add_argument("--k-rrf", type=int, default=60, help="hybrid only; 60 is fixed, other values are "
                                                              "information only")
    parser.add_argument("--index", choices=["exact", "hnsw"], default="exact")
    parser.add_argument("--k", type=int, default=10)
    from knowledge.chunking import STRATEGIES

    parser.add_argument("--strategy", default="section", choices=sorted(STRATEGIES))
    parser.add_argument("--out", required=True)
    parser.add_argument("--dev-results", help="dev results file to take tau from (test only); "
                                              "default results/dev_<mode>_<index>_<strategy>_s3.json")
    parser.add_argument("--final", action="store_true", help="required for --split test")
    parser.add_argument("--fr-target", type=float, default=None,
                        help="dev only: also report tau_frt, the highest dev tau whose dev false refusal is "
                             "<= this target (e.g. 0.05 for the slice 6 answer gate), with its rates")
    args = parser.parse_args()
    if args.fr_target is not None and (args.split != "dev" or not 0 <= args.fr_target < 1):
        parser.error("--fr-target needs --split dev and a value in [0, 1)")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from database.session import engine

    engine.sync_engine.echo = False

    async def _go() -> dict:
        """Run, then dispose the engine."""
        try:
            return await run(args)
        finally:
            await engine.dispose()

    log_report(asyncio.run(_go()))
    sys.exit(0)


if __name__ == "__main__":
    main()
