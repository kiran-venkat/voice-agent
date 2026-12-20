"""Cold vs prewarmed first knowledge lookup (slice 6). Free: local model, read-only DB.

    cd backend && PYTHONPATH=. .venv/bin/python scripts/measure_prewarm.py [--runs 3] [--out FILE]

Each measurement runs in a FRESH Python process (the embedding model is a per-process singleton):
- cold: no prewarm; the first lookup() pays the model load and first ONNX call;
- warm: agent.prewarm() first (what WorkerOptions.prewarm_fnc does in the worker), then lookup().
In both modes a DB connection is opened before the first lookup, so the difference is the model
alone; connect time is reported separately. The model files are already in the OS/fastembed cache
(a first-ever download, ~67 MB, is not measured here). Uses DATABASE_URL (default voice_agent).
"""
import argparse
import asyncio
import json
import logging
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

QUESTION = "how much does a physio first visit cost"
logger = logging.getLogger(__name__)


async def _child(mode: str) -> dict:
    """One fresh-process measurement; returns timings in ms."""
    t_import = time.perf_counter()
    import agent  # noqa: F401  (imports livekit plugins, as the worker does)
    from sqlalchemy import text

    from database.session import engine
    from knowledge import answer, embeddings

    out: dict = {"mode": mode, "import_agent_ms": (time.perf_counter() - t_import) * 1000}

    class Proc:
        """Stands in for livekit's JobProcess (only userdata is used)."""

        userdata: dict = {}

    if mode == "warm":
        t0 = time.perf_counter()
        agent.prewarm(Proc())  # type: ignore[arg-type]
        out["prewarm_ms"] = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    out["db_connect_ms"] = (time.perf_counter() - t0) * 1000
    out["model_loaded_before_first_lookup"] = embeddings._model is not None
    for label in ("first_lookup_ms", "second_lookup_ms"):
        t0 = time.perf_counter()
        res = await answer.lookup(QUESTION)
        out[label] = (time.perf_counter() - t0) * 1000
        out[label.replace("_ms", "_reported_latency_ms")] = res.latency_ms
    out["model_load_s"] = embeddings.load_seconds
    await engine.dispose()
    return out


def main() -> None:
    """Spawn fresh processes per mode and summarise."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out")
    parser.add_argument("--child", choices=["cold", "warm"], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        logging.disable(logging.CRITICAL)
        sys.stdout.write(json.dumps(asyncio.run(_child(args.child))) + "\n")
        return
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    env = {**os.environ, "LOG_LEVEL": "WARNING", "APP_ENV": "test"}
    runs: dict[str, list[dict]] = {"cold": [], "warm": []}
    for _ in range(args.runs):
        for mode in ("cold", "warm"):
            proc = subprocess.run([sys.executable, __file__, "--child", mode], capture_output=True, text=True,
                                  env=env, check=True)
            runs[mode].append(json.loads(proc.stdout.strip().splitlines()[-1]))
    keys = ("prewarm_ms", "db_connect_ms", "first_lookup_ms", "second_lookup_ms")
    summary = {mode: {k: statistics.median(r[k] for r in rs) for k in keys if k in rs[0]}
               for mode, rs in runs.items()}
    result = {"question": QUESTION, "runs_per_mode": args.runs, "statistic": "median over fresh processes",
              "summary_ms": summary, "runs": runs}
    for mode, s in summary.items():
        logger.info("%s: %s", mode, "  ".join(f"{k}={v:.1f}" for k, v in s.items()))
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
