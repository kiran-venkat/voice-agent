"""Print the label-audit material from a dev results file: a seeded random sample, and the misses.

    cd backend && PYTHONPATH=. .venv/bin/python -m evals.retrieval.audit_sample \\
        evals/retrieval/results/dev_vector_exact_run1.json [--n 20] [--misses 10]

The sample is drawn from ALL dev questions (hits, misses, unanswerable) with a fixed seed, so
labels are audited independently of whether retrieval got them right (fixing labels only on
misses would bias scores upward). The misses list is for classifying failure causes.
"""
import argparse
import json
import logging
import random
import textwrap
from pathlib import Path

from evals.retrieval.labels import load_questions

logger = logging.getLogger(__name__)

AUDIT_SEED = 20261219


def _show(row: dict, evidence: list[list[str]], top_n: int) -> None:
    """Log one question with its labels and top retrieved chunks."""
    status = ("answerable, first relevant rank " + (str(min(row["relevant_ranks"])) if row["relevant_ranks"] else "none")
              if row["answerable"] else f"unanswerable ({row['unanswerable_kind']})")
    logger.info("\n%s [%s] %s\n  Q: %s\n  evidence: %s\n  relevant chunks in corpus: %d | top-1 %.4f",
                row["id"], row["category"], status, row["question"], evidence, row["relevant_total"], row["top1_score"])
    for t in row["top"][:top_n]:
        logger.info("   %d. %.4f %s > %s", t["rank"], t["score"], t["source_path"],
                    textwrap.shorten(t["heading_path"], 60))


def main() -> None:
    """Draw the sample and list the misses."""
    parser = argparse.ArgumentParser()
    parser.add_argument("results")
    parser.add_argument("--n", type=int, default=20)
    parser.add_argument("--misses", type=int, default=10)
    parser.add_argument("--top", type=int, default=3)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    data = json.loads(Path(args.results).read_text())
    rows = sorted(data["questions"], key=lambda r: r["id"])
    evidence = {q.id: q.evidence for q in load_questions()}
    sample = random.Random(AUDIT_SEED).sample(rows, args.n)
    logger.info("=== random sample of %d dev questions (seed %d) ===", args.n, AUDIT_SEED)
    for r in sorted(sample, key=lambda r: r["id"]):
        _show(r, evidence[r["id"]], args.top)
    misses = [r for r in rows if r["answerable"] and (not r["relevant_ranks"] or min(r["relevant_ranks"]) > 1)]
    logger.info("\n=== %d answerable dev questions not at rank 1; first %d by id ===", len(misses), args.misses)
    for r in misses[: args.misses]:
        _show(r, evidence[r["id"]], args.top)


if __name__ == "__main__":
    main()
