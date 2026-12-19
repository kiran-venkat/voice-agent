"""Offline retrieval eval: run every question of a split through vector search and score it.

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


def summarise(rows: list[dict], k: int, tau: float | None) -> dict:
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


def build_summary(rows: list[dict], k: int, tau: float | None) -> dict:
    """Overall and per-subset summaries."""
    return {
        "overall": summarise(rows, k, tau),
        "context_tokens": context_tokens(rows),
        "by_category": {g: summarise(rs, k, tau) for g, rs in _group_by(rows, lambda r: [r["category"]]).items()},
        "by_source": {g: summarise(rs, k, tau) for g, rs in _group_by(rows, lambda r: [r["source"]]).items()},
        "by_tag": {g: summarise(rs, k, tau) for g, rs in _group_by(rows, lambda r: r["tags"]).items()},
        "by_unanswerable_kind": {
            g: summarise(rs, k, tau)
            for g, rs in _group_by([r for r in rows if not r["answerable"]],
                                   lambda r: [r["unanswerable_kind"]]).items()
        },
    }


# ---- running ---------------------------------------------------------------------------------

def relevant_ids(q: Question, chunks: list) -> set[str]:
    """Ids of searchable chunks that satisfy any evidence group of the question."""
    return {str(c.chunk_id) for c in chunks if c.searchable and chunk_is_relevant(q.evidence, c.text_norm)}


async def run_questions(questions: list[Question], chunks: list, k: int, index: str,
                        strategy: str) -> list[dict]:
    """Retrieve for every question (from this strategy's chunks) and build its result row."""
    from knowledge.retrieve import vector_search_index_mode

    norm = {str(c.chunk_id): c.text_norm for c in chunks}
    tokens = {str(c.chunk_id): c.token_count for c in chunks}
    rows = []
    for q in questions:
        result = await vector_search_index_mode(q.question, k, index, strategy)
        unknown = [h.chunk_id for h in result.hits if str(h.chunk_id) not in norm]
        if unknown:
            raise RuntimeError(f"{q.id}: search returned chunks outside strategy {strategy!r}: {unknown}")
        rel = relevant_ids(q, chunks) if q.answerable else set()
        group_ranks = m.group_first_ranks(
            [[group_satisfied(g, norm[str(h.chunk_id)]) for h in result.hits] for g in q.evidence])
        top = [{"rank": i, "chunk_id": str(h.chunk_id), "source_path": h.source_path,
                "heading_path": h.heading_path, "score": round(h.score, 6),
                "tokens": tokens[str(h.chunk_id)]}
               for i, h in enumerate(result.hits, start=1)]
        scores = [h.score for h in result.hits]
        relevant_ranks = [t["rank"] for t in top if t["chunk_id"] in rel]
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
            "top1_score": scores[0] if scores else 0.0,
            "scores_sorted": all(a >= b for a, b in zip(scores, scores[1:])),
            "access_path": result.access_path,
            "timings_ms": {key: round(v, 3) for key, v in result.timings_ms.items()},
        })
    return rows


def load_dev_tau(path: Path, meta: dict, dev_digest: str) -> float:
    """tau from a dev results file, after checking it matches this run's config and dev set."""
    if not path.exists():
        raise SystemExit(f"Refusing to run: dev results {path} not found (run the dev split first).")
    dev = json.loads(path.read_text())
    dm = dev["meta"]
    for key in ("mode", "index", "k", "strategy", "embedding_model", "corpus_fingerprint", "chunks_fingerprint"):
        if dm.get(key) != meta[key]:
            raise SystemExit(f"Refusing to run: {path} has {key}={dm.get(key)!r}, this run has {meta[key]!r}.")
    if dm.get("split") != "dev" or dm.get("questions_digest") != dev_digest:
        raise SystemExit(f"Refusing to run: {path} was not made on the current dev question set.")
    return float(dev["threshold"]["tau"])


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
            "refusal": "refuse if top-1 cosine < tau; tau picked on dev by max balanced accuracy",
            "ci95": f"percentile bootstrap, {m.BOOTSTRAP_RESAMPLES} resamples, seed {m.BOOTSTRAP_SEED}",
            "latency": "embed = query embedding (warm model); query = SQL execute only (excludes "
                       "connection checkout, SET LOCAL and the EXPLAIN check)",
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

    # Warm-up (not recorded): loads the model and opens a pooled connection.
    from knowledge.retrieve import vector_search_index_mode
    t0 = time.perf_counter()
    await vector_search_index_mode("warm up", args.k, args.index, args.strategy)
    meta["warmup_seconds"] = round(time.perf_counter() - t0, 3)
    meta["model_load_seconds"] = embeddings.load_seconds

    rows = await run_questions(questions, chunks, args.k, args.index, args.strategy)

    pos = [r["top1_score"] for r in rows if r["answerable"]]
    neg = [r["top1_score"] for r in rows if not r["answerable"]]
    if args.split == "dev":
        pick = m.pick_threshold(pos, neg)
        threshold = {"tau": pick.tau, "picked_on": "dev (this run)", "dev_balanced_accuracy": pick.balanced_accuracy,
                     "tau_bootstrap_ci95": tau_bootstrap(pos, neg),
                     "note": "refusal rates below are in-sample on dev; quote test numbers only"}
    else:
        dev_path = Path(args.dev_results or RESULTS_DIR / DEV_RESULTS_PATTERN.format(
            mode=args.mode, index=args.index, strategy=args.strategy))
        tau = load_dev_tau(dev_path, meta, dev_digest)
        threshold = {"tau": tau, "picked_on": str(dev_path)}
    tau = threshold["tau"]
    for r in rows:
        r["refused"] = r["top1_score"] < tau

    embed_ms = [r["timings_ms"]["embed"] for r in rows]
    query_ms = [r["timings_ms"]["query"] for r in rows]
    output = {
        "meta": meta,
        "threshold": threshold,
        "summary": build_summary(rows, args.k, tau),
        "latency_ms": {
            "embed": {"p50": m.percentile(embed_ms, 50), "p95": m.percentile(embed_ms, 95), "n": len(embed_ms)},
            "query": {"p50": m.percentile(query_ms, 50), "p95": m.percentile(query_ms, 95), "n": len(query_ms)},
        },
        "checks": {
            "access_paths": sorted({r["access_path"] for r in rows}),
            "questions_with_unsorted_scores": [r["id"] for r in rows if not r["scores_sorted"]],
            "questions_with_fewer_than_k_hits": [r["id"] for r in rows if len(r["top"]) < args.k],
        },
        "questions": rows,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(output, indent=1, default=str) + "\n")
    if args.split == "test":
        line = (f"{meta['started']}\tcommit={meta['git_commit']}\tdirty={meta['git_dirty']}\tsplit=test"
                f"\tmode={args.mode}\tindex={args.index}\tk={args.k}\tstrategy={args.strategy}"
                f"\tcorpus={corpus_fp[:12]}\tout={out.name}\t{headline(output['summary'])}\n")
        with TEST_LOG.open("a") as f:
            f.write(line)
    return output


def log_report(output: dict) -> None:
    """Log a readable headline table."""
    s = output["summary"]

    def fmt(x: dict | None) -> str:
        """value [lo, hi] (n)."""
        if not x or x.get("value") is None:
            return "-"
        return f"{x['value']:.3f} [{x['ci95'][0]:.3f}, {x['ci95'][1]:.3f}] (n={x['n']})"

    meta = output["meta"]
    logger.info("split=%s index=%s k=%d commit=%s dirty=%s access=%s", meta["split"], meta["index"],
                meta["k"], meta["git_commit"], meta["git_dirty"], output["checks"]["access_paths"])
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
    logger.info("\ntau=%.4f (%s)", output["threshold"]["tau"], output["threshold"]["picked_on"])
    lat = output["latency_ms"]
    logger.info("latency ms: embed p50=%.2f p95=%.2f | query p50=%.2f p95=%.2f",
                lat["embed"]["p50"], lat["embed"]["p95"], lat["query"]["p50"], lat["query"]["p95"])
    logger.info("checks: %s", {k: v for k, v in output["checks"].items() if k != "access_paths"})
    ctx = s["context_tokens"]
    logger.info("strategy=%s searchable_chunks=%d split_groups=%s | context tokens top-3 mean=%.0f p95=%.0f, "
                "top-5 mean=%.0f p95=%.0f", meta["strategy"], meta["searchable_chunks"], meta["split_groups"],
                ctx["top3"]["value"], ctx["top3"]["p95"], ctx["top5"]["value"], ctx["top5"]["p95"])


def main() -> None:
    """Parse args and run."""
    parser = argparse.ArgumentParser(description="Offline retrieval eval (no LLM).")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--mode", choices=["vector"], default="vector")
    parser.add_argument("--index", choices=["exact", "hnsw"], default="exact")
    parser.add_argument("--k", type=int, default=10)
    from knowledge.chunking import STRATEGIES

    parser.add_argument("--strategy", default="section", choices=sorted(STRATEGIES))
    parser.add_argument("--out", required=True)
    parser.add_argument("--dev-results", help="dev results file to take tau from (test only); "
                                              "default results/dev_<mode>_<index>_<strategy>_s3.json")
    parser.add_argument("--final", action="store_true", help="required for --split test")
    args = parser.parse_args()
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
