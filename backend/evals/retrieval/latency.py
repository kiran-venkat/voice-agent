"""Warm end-to-end retrieval latency on the dev questions: vector, lexical, hybrid (+ topic filter)
and rerank (slice 5: each reranker x candidate source x N).

    cd backend && PYTHONPATH=. .venv/bin/python -m evals.retrieval.latency \\
        --out evals/retrieval/results/latency_dev_s4.json [--passes 3]

Times the production functions exactly as the agent would call them (knowledge.retrieve, no
EXPLAIN check, connection checkout included), embedding included. The model is loaded and the
connection pool warmed once before timing. Every dev question is run once per pass per mode;
p50/p95 are over all timed calls. Dev only; no LLM, no network.

Rerank configs: each reranker is loaded once (its cold load and first-call time are reported once,
outside the timed numbers: that is what prewarm must hide), then every config gets 3 warm-up calls
that are not timed. Reported per config: end-to-end (embed + SQL + rerank) and rerank alone.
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


WARMUP_CALLS = 3
RERANK_CONFIGS = [(model, source, n) for model in ("minilm", "bge") for source in ("vec", "union") for n in (10, 20)]


def modes(strategy: str, k: int, rerankers: list[str]) -> dict[str, Callable[[str], Awaitable[object]]]:
    """The configurations timed, keyed by name."""
    from knowledge.retrieve import hybrid_search, lexical_search_timed, rerank_search, vector_search_timed
    from knowledge.topics import predict_topics

    def rerank_fn(model: str, source: str, n: int) -> Callable[[str], Awaitable[object]]:
        """A rerank config as a one-argument coroutine function."""
        return lambda q: rerank_search(q, k, n, source, model, strategy)

    reranked = {f"rerank_{model}_{source}_n{n}": rerank_fn(model, source, n)
                for model, source, n in RERANK_CONFIGS if model in rerankers}

    async def hybrid_predicted(q: str) -> object:
        """Hybrid with the keyword topic filter (prediction time included)."""
        return await hybrid_search(q, k, strategy, "or", predict_topics(q))

    return {
        "vector": lambda q: vector_search_timed(q, k, strategy),
        "lexical_or": lambda q: lexical_search_timed(q, k, strategy, "or"),
        "hybrid_or": lambda q: hybrid_search(q, k, strategy, "or"),
        "hybrid_or_predicted": hybrid_predicted,
        **reranked,
    }


async def run(args: argparse.Namespace) -> dict:
    """Warm up, then time every mode over the dev questions."""
    from knowledge import embeddings, rerank

    questions = [q.question for q in load_questions() if q.split == "dev"]
    rerankers = args.rerankers.split(",") if args.rerankers else []
    configs = modes(args.strategy, args.k, rerankers)
    t0 = time.perf_counter()
    await embeddings.aembed_query("warm up")
    cold: dict = {}
    for model in rerankers:  # cold load + first call, reported once, never inside p95
        rerank.get_model(model)
        t1 = time.perf_counter()
        rerank.score(model, "first call question", ["first call passage"] * 20)
        cold[model] = {"model_id": rerank.model_id(model), "load_seconds": rerank.load_seconds.get(model),
                       "first_call_ms_20_pairs": (time.perf_counter() - t1) * 1000}
    warmup = time.perf_counter() - t0
    out: dict = {}
    for name, fn in configs.items():
        for _ in range(WARMUP_CALLS):  # not timed
            await fn("warm up question about fees")
        times, rerank_times, pools = [], [], []
        for _ in range(args.passes):
            for q in questions:
                start = time.perf_counter()
                res = await fn(q)
                times.append((time.perf_counter() - start) * 1000)
                t = getattr(res, "timings_ms", {})
                if "rerank" in t:
                    rerank_times.append(t["rerank"])
                    pools.append(t["pool_size"])
        out[name] = {"p50": m.percentile(times, 50), "p95": m.percentile(times, 95), "max": max(times),
                     "n": len(times), "within_budget_p95": m.percentile(times, 95) <= BUDGET_P95_MS}
        if rerank_times:
            out[name]["rerank_only"] = {"p50": m.percentile(rerank_times, 50),
                                        "p95": m.percentile(rerank_times, 95), "max": max(rerank_times)}
            out[name]["pool_size_mean"] = sum(pools) / len(pools)
    return {
        "meta": {"started": datetime.now(timezone.utc).isoformat(), "git_commit": git_commit(),
                 "git_dirty": git_dirty(), "split": "dev", "questions": len(questions), "passes": args.passes,
                 "strategy": args.strategy, "k": args.k, "warmup_seconds": round(warmup, 3),
                 "machine": f"{platform.machine()} {platform.system()} {platform.release()}",
                 "budget_p95_ms": BUDGET_P95_MS,
                 "warmup_calls_per_config": WARMUP_CALLS,
                 "note": "warm, sequential, end-to-end per call: embed + SQL (+ fuse or rerank); connection "
                         "checkout included; reranker cold load / first call reported separately"},
        "reranker_cold": cold,
        "latency_ms": out,
    }


def main() -> None:
    """Parse args, run, write JSON, log a table."""
    parser = argparse.ArgumentParser(description="Warm retrieval latency on dev questions.")
    parser.add_argument("--out", required=True)
    parser.add_argument("--passes", type=int, default=3)
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--strategy", default="section_min")
    parser.add_argument("--rerankers", default="", help="comma list of reranker keys to time, e.g. minilm,bge")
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
    for model, c in result["reranker_cold"].items():
        logger.info("cold %s: load %.2fs, first call (20 pairs) %.1f ms", model, c["load_seconds"],
                    c["first_call_ms_20_pairs"])
    for name, v in result["latency_ms"].items():
        extra = (f"  rerank p50={v['rerank_only']['p50']:6.2f} p95={v['rerank_only']['p95']:6.2f} "
                 f"pool={v['pool_size_mean']:.1f}" if "rerank_only" in v else "")
        logger.info("%-26s p50=%6.2f ms  p95=%6.2f ms  max=%6.2f ms  n=%d  p95<=250: %s%s",
                    name, v["p50"], v["p95"], v["max"], v["n"], v["within_budget_p95"], extra)
    sys.exit(0)


if __name__ == "__main__":
    main()
