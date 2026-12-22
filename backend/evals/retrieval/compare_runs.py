"""Compare two DEV retrieval results files: ranking identity and per-question rank changes.

    cd backend && PYTHONPATH=. .venv/bin/python -m evals.retrieval.compare_runs A.json B.json [--min-change 2]

- Identity (e.g. exact vs HNSW of one strategy): how many questions have the same ranked top-k
  chunk ids, the same top-1, and the largest score difference.
- Rank changes (e.g. section vs another strategy): answerable questions whose answer rank moved
  by >= --min-change (a miss within k counts as rank k+1), with each side's top 3.
- Paired bootstrap of the per-question RR@10 difference (B - A) over answerable questions:
  mean, 95% CI, better/worse/same counts (the slice-4 decision rule uses this).
- Paired bootstrap of the AUROC difference (B - A) of the two runs' refusal scores (slice 5).

Refuses test-split files: per-question test results are not looked at (rag.md, slice 2 fix-up).
"""
import argparse
import json
import logging
import sys
from pathlib import Path

from evals.retrieval import metrics_ir as m

logger = logging.getLogger(__name__)


def load_dev(path: str) -> dict:
    """A results file, refused unless it is a dev-split run."""
    data = json.loads(Path(path).read_text())
    if data["meta"]["split"] != "dev":
        raise SystemExit(f"Refusing: {path} is a {data['meta']['split']} run; compare dev runs only.")
    return data


def identity(a: dict, b: dict) -> dict:
    """Same ranked ids / same top-1 counts and the max |score difference| at equal ranks."""
    qa = {r["id"]: r for r in a["questions"]}
    qb = {r["id"]: r for r in b["questions"]}
    if set(qa) != set(qb):
        raise SystemExit("The two files cover different questions.")
    same_list = same_top1 = 0
    max_diff = 0.0
    for qid, ra in qa.items():
        ids_a = [t["chunk_id"] for t in ra["top"]]
        ids_b = [t["chunk_id"] for t in qb[qid]["top"]]
        same_list += ids_a == ids_b
        same_top1 += ids_a[:1] == ids_b[:1]
        max_diff = max([max_diff, *(abs(x["score"] - y["score"]) for x, y in zip(ra["top"], qb[qid]["top"]))])
    return {"questions": len(qa), "same_ranked_ids": same_list, "same_top1": same_top1,
            "max_score_diff": max_diff}


def rank_changes(a: dict, b: dict, min_change: int) -> list[dict]:
    """Answerable questions whose answer rank differs by >= min_change between a and b."""
    k = a["meta"]["k"]
    qb = {r["id"]: r for r in b["questions"]}
    out = []
    for ra in a["questions"]:
        if not ra["answerable"]:
            continue
        rb = qb[ra["id"]]
        rank_a = ra["answer_rank"] or k + 1
        rank_b = rb["answer_rank"] or k + 1
        if abs(rank_a - rank_b) >= min_change:
            out.append({"id": ra["id"], "question": ra["question"], "mode": ra["evidence_mode"],
                        "rank_a": ra["answer_rank"], "rank_b": rb["answer_rank"],
                        "top3_a": ra["top"][:3], "top3_b": rb["top"][:3]})
    return out


def paired_rr(a: dict, b: dict) -> "m.PairedDiff":
    """Paired bootstrap of RR@10(B) - RR@10(A) over the answerable questions both files share."""
    qb = {r["id"]: r for r in b["questions"]}
    ans = [r for r in a["questions"] if r["answerable"]]
    if {r["id"] for r in ans} != {r["id"] for r in b["questions"] if r["answerable"]}:
        raise SystemExit("The two files cover different answerable questions.")
    k = min(10, a["meta"]["k"], b["meta"]["k"])
    rr_a = [m.rr_at_rank(r["answer_rank"], k) for r in ans]
    rr_b = [m.rr_at_rank(qb[r["id"]]["answer_rank"], k) for r in ans]
    return m.paired_bootstrap_diff(rr_a, rr_b)


def paired_auroc(a: dict, b: dict) -> "m.PairedAurocDiff":
    """Paired bootstrap of AUROC(B) - AUROC(A) of the top-1 refusal scores, same questions."""
    qb = {r["id"]: r for r in b["questions"]}
    if set(qb) != {r["id"] for r in a["questions"]}:
        raise SystemExit("The two files cover different questions.")
    ans = [r for r in a["questions"] if r["answerable"]]
    una = [r for r in a["questions"] if not r["answerable"]]
    return m.paired_bootstrap_auroc_diff([r["top1_score"] for r in ans], [r["top1_score"] for r in una],
                                         [qb[r["id"]]["top1_score"] for r in ans],
                                         [qb[r["id"]]["top1_score"] for r in una])


def _fmt_top(top: list[dict]) -> str:
    """Compact top-3: source > heading (tokens) score."""
    return " | ".join(f"{t['source_path']}>{t['heading_path'] or '-'} ({t.get('tokens', '?')}t, {t['score']:.3f})"
                      for t in top)


def main() -> None:
    """Parse args, compare, log."""
    parser = argparse.ArgumentParser(description="Compare two dev retrieval results files.")
    parser.add_argument("a")
    parser.add_argument("b")
    parser.add_argument("--min-change", type=int, default=2)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    a, b = load_dev(args.a), load_dev(args.b)
    ma, mb = a["meta"], b["meta"]
    logger.info("A: %s %s/%s  B: %s %s/%s", Path(args.a).name, ma["strategy"], ma["index"],
                Path(args.b).name, mb["strategy"], mb["index"])
    if ma["strategy"] == mb["strategy"]:
        logger.info("identity: %s", identity(a, b))
    p = paired_rr(a, b)
    logger.info("paired bootstrap RR@10 (B - A): %+.3f [%+.3f, %+.3f] n=%d better=%d worse=%d same=%d "
                "excludes0=%s", p.mean_diff, *p.ci95, p.n, p.better, p.worse, p.same, p.excludes_zero)
    au = paired_auroc(a, b)
    logger.info("paired bootstrap AUROC (B - A): %.3f -> %.3f, %+.3f [%+.3f, %+.3f] excludes0=%s",
                au.auroc_a, au.auroc_b, au.diff, *au.ci95, au.excludes_zero)
    changes = rank_changes(a, b, args.min_change)
    logger.info("answerable questions with |rank change| >= %d: %d (miss = rank > %d)",
                args.min_change, len(changes), ma["k"])
    for c in changes:
        logger.info("\n%s [%s] rank %s -> %s: %s\n  A: %s\n  B: %s", c["id"], c["mode"], c["rank_a"],
                    c["rank_b"], c["question"], _fmt_top(c["top3_a"]), _fmt_top(c["top3_b"]))
    sys.exit(0)


if __name__ == "__main__":
    main()
