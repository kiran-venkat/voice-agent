"""Warm end-to-end retrieval latency on the dev questions: vector, lexical, hybrid (+ topic filter).

    cd backend && PYTHONPATH=. .venv/bin/python -m evals.retrieval.latency \\
        --out evals/retrieval/results/latency_dev_s4.json [--passes 3]

Times the production functions exactly as the agent would call them (knowledge.retrieve, no
EXPLAIN check, connection checkout included), embedding included. The model is loaded and the
connection pool warmed once before timing. Every dev question is run once per pass per mode;
p50/p95 are over all timed calls. Dev only; no LLM, no network.
"""
import argparse
import asyncio
import json
import logging
import platform
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

from evals.retrieval import metrics_ir as m
from evals.retrieval.labels import load_questions
from evals.retrieval.run_retrieval import git_commit, git_dirty

logger = logging.getLogger(__name__)

BUDGET_P95_MS = 250.0  # plan, hard problem 4: whole retrieval step


def modes(strategy: str, k: int) -> dict[str, Callable[[str], Awaitable[object]]]:
    """The configurations timed, keyed by name."""
    from knowledge.retrieve import hybrid_search, lexical_search_timed, vector_search_timed
    from knowledge.topics import predict_topics

    async def hybrid_predicted(q: str) -> object:
        """Hybrid with the keyword topic filter (prediction time included)."""
        return await hybrid_search(q, k, strategy, "or", predict_topics(q))

    return {
        "vector": lambda q: vector_search_timed(q, k, strategy),
        "lexical_or": lambda q: lexical_search_timed(q, k, strategy, "or"),
        "hybrid_or": lambda q: hybrid_search(q, k, strategy, "or"),
        "hybrid_or_predicted": hybrid_predicted,
    }


async def run(args: argparse.Namespace) -> dict:
    """Warm up, then time every mode over the dev questions."""
    from knowledge import embeddings

    questions = [q.question for q in load_questions() if q.split == "dev"]
    configs = modes(args.strategy, args.k)
    t0 = time.perf_counter()
    await embeddings.aembed_query("warm up")
    for fn in configs.values():  # warm the pool and every query shape once
        await fn("warm up question about fees")
    warmup = time.perf_counter() - t0
    out: dict = {}
    for name, fn in configs.items():
        times = []
        for _ in range(args.passes):
            for q in questions:
                start = time.perf_counter()
                await fn(q)
                times.append((time.perf_counter() - start) * 1000)
        out[name] = {"p50": m.percentile(times, 50), "p95": m.percentile(times, 95), "max": max(times),
                     "n": len(times), "within_budget_p95": m.percentile(times, 95) <= BUDGET_P95_MS}
    return {
        "meta": {"started": datetime.now(timezone.utc).isoformat(), "git_commit": git_commit(),
                 "git_dirty": git_dirty(), "split": "dev", "questions": len(questions), "passes": args.passes,
                 "strategy": args.strategy, "k": args.k, "warmup_seconds": round(warmup, 3),
                 "machine": f"{platform.machine()} {platform.system()} {platform.release()}",
                 "budget_p95_ms": BUDGET_P95_MS,
                 "note": "warm, sequential, end-to-end per call: embed + SQL (+ fuse); connection "
                         "checkout included; no reranker"},
        "latency_ms": out,
    }


def main() -> None:
    """Parse args, run, write JSON, log a table."""
    parser = argparse.ArgumentParser(description="Warm retrieval latency on dev questions.")
    parser.add_argument("--out", required=True)
    parser.add_argument("--passes", type=int, default=3)
    parser.add_argument("--k", type=int, default=10)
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
    for name, v in result["latency_ms"].items():
        logger.info("%-22s p50=%6.2f ms  p95=%6.2f ms  max=%6.2f ms  n=%d  p95<=250: %s",
                    name, v["p50"], v["p95"], v["max"], v["n"], v["within_budget_p95"])
    sys.exit(0)


if __name__ == "__main__":
    main()
