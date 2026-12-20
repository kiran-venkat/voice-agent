"""Candidate recall@N on DEV, before any reranking (slice 5, step 0).

    cd backend && PYTHONPATH=. .venv/bin/python -m evals.retrieval.candidate_recall \\
        --out evals/retrieval/results/dev_candidate_recall_s5.json

For each candidate source (`vec` = vector top-N; `union` = vector top-N ∪ lexical(OR) top-N,
deduped) and N in {10, 20}: the share of answerable dev questions whose pool holds the answer
(some evidence group for evidence_mode any; every group for all), with a bootstrap CI, the pool
size, and the questions each pool misses. A reranker can only reorder its pool, so this is the
ceiling of rerank hit@k for that pool. Exact vector search; no LLM, no network, no reranker.
Dev only: it never reads the test split.
"""
import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from evals.retrieval import metrics_ir as m
from evals.retrieval.corpus_db import chunks_fingerprint, corpus_fingerprint, load_chunks
from evals.retrieval.labels import group_satisfied, load_questions, questions_digest
from evals.retrieval.run_retrieval import git_commit, git_dirty

logger = logging.getLogger(__name__)

SOURCES = ("vec", "union")
NS = (10, 20)


def pool_covers(evidence: list[list[str]], mode: str, pool_texts_norm: list[str]) -> float:
    """1.0 if the pool can answer: some group (any) / every group (all) satisfied by a pool chunk."""
    groups = m.group_first_ranks([[group_satisfied(g, t) for t in pool_texts_norm] for g in evidence])
    return m.pool_hit(groups, mode)


async def run(args: argparse.Namespace) -> dict:
    """Build every pool for every answerable dev question and score it."""
    from knowledge import embeddings
    from knowledge.retrieve import candidate_pool

    questions = [q for q in load_questions() if q.split == "dev"]
    ans = [q for q in questions if q.answerable]
    chunks = await load_chunks(args.strategy)
    norm = {c.chunk_id: c.text_norm for c in chunks}
    await embeddings.aembed_query("warm up")
    results: dict = {}
    hits: dict[str, dict[str, float]] = {}
    for source in SOURCES:
        for n in NS:
            name = f"{source}@{n}"
            values, sizes, misses = [], [], []
            hits[name] = {}
            for q in ans:
                pool, _, _ = await candidate_pool(q.question, n, source, args.strategy, "or", "exact")
                hit = pool_covers(q.evidence, q.evidence_mode, [norm[h.chunk_id] for h in pool])
                values.append(hit)
                sizes.append(len(pool))
                hits[name][q.id] = hit
                if not hit:
                    misses.append({"id": q.id, "mode": q.evidence_mode, "tags": q.tags})
            results[name] = {"candidate_recall": m.rate_with_ci(values), "pool_size_mean": float(np.mean(sizes)),
                             "pool_size_max": max(sizes), "misses": misses}
    for n in NS:
        v, u = hits[f"vec@{n}"], hits[f"union@{n}"]
        results[f"union@{n}"]["only_union_has_answer"] = sorted(i for i in u if u[i] > v[i])
        results[f"union@{n}"]["only_vec_has_answer"] = sorted(i for i in u if v[i] > u[i])
    corpus_fp, _ = await corpus_fingerprint()
    return {
        "meta": {"started": datetime.now(timezone.utc).isoformat(), "git_commit": git_commit(),
                 "git_dirty": git_dirty(), "split": "dev", "strategy": args.strategy, "index": "exact",
                 "lexical_query": "or", "n_answerable": len(ans), "questions_digest": questions_digest(questions),
                 "corpus_fingerprint": corpus_fp, "chunks_fingerprint": chunks_fingerprint(chunks),
                 "note": "candidate recall = answer in the pool before reranking (every evidence group for "
                         "evidence_mode all); misses are dev question ids"},
        "pools": results,
    }


def main() -> None:
    """Parse args, run, write JSON, log a table."""
    parser = argparse.ArgumentParser(description="Dev candidate recall@N for vec and union pools.")
    parser.add_argument("--out", required=True)
    parser.add_argument("--strategy", default="section_min")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    from database.session import engine

    engine.sync_engine.echo = False

    async def _go() -> dict:
        """Run, then dispose the engine."""
        try:
            return await run(args)
        finally:
            await engine.dispose()

    result = asyncio.run(_go())
    Path(args.out).write_text(json.dumps(result, indent=1) + "\n")
    for name, r in result["pools"].items():
        c = r["candidate_recall"]
        logger.info("%-9s recall=%.3f [%.3f, %.3f] n=%d pool mean=%.1f max=%d misses=%s%s", name, c["value"],
                    *c["ci95"], c["n"], r["pool_size_mean"], r["pool_size_max"], [x["id"] for x in r["misses"]],
                    f" only_union={r['only_union_has_answer']} only_vec={r['only_vec_has_answer']}"
                    if "only_union_has_answer" in r else "")
    sys.exit(0)


if __name__ == "__main__":
    main()
