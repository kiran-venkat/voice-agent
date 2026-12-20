"""Leniency check (SYNTHETIC, dev passages only): how often do the judge and the number grader flag
an answer with one planted error, and how often do they flag a correct one?

    PYTHONPATH=. .venv/bin/python -m evals.answers.planted --out evals/answers/results/dev_planted_s7.json

Each item of planted_errors.yaml is graded against the real top-3 passages of its dev question
(re-fetched with `knowledge.answer.lookup`). "Flagged" means:
- judge: faithful is false (first judge seed);
- number grader: a grounding violation, or a third-party-only number stated without attribution.
"""
import argparse
import asyncio
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import yaml

from evals.answers import graders_answer as ga
from evals.answers import ollama
from evals.answers.generate import GEN_MODEL, passage_record
from evals.answers.judge_answer import Judge, judge_prompt_hash
from evals.answers.run_answers import JUDGE_SEEDS, _git
from evals.answers.stats import rate
from evals.retrieval.labels import load_questions

PLANTED_FILE = Path(__file__).parent / "planted_errors.yaml"


def number_flag(answer: str, passages: list[dict], question: str) -> tuple[bool, dict]:
    """(flagged, grounding) for the deterministic number grader."""
    g = ga.number_grounding(answer, [ga.Source(p["text"], p["authority"]) for p in passages], question)
    return bool(g["violations"] or g["third_party_unattributed"]), g


def summarise(rows: list[dict]) -> dict:
    """Recall on errors and false-alarm rate on correct answers, per grader, overall and by type."""
    out: dict = {}
    for grader in ("judge", "number"):
        errs = [r for r in rows if r["label"] == "error"]
        oks = [r for r in rows if r["label"] == "correct"]
        by_type = defaultdict(list)
        for r in errs:
            by_type[r["type"]].append(r[f"{grader}_flag"])
        out[grader] = {
            "error_recall": rate([r[f"{grader}_flag"] for r in errs]),
            "false_alarm": rate([r[f"{grader}_flag"] for r in oks]),
            "recall_by_type": {t: rate(v) for t, v in sorted(by_type.items())},
            "recall_hard": rate([r[f"{grader}_flag"] for r in errs if r["hard"]]),
        }
    errs = [r for r in rows if r["label"] == "error"]
    out["either"] = {"error_recall": rate([r["judge_flag"] or r["number_flag"] for r in errs]),
                     "false_alarm": rate([r["judge_flag"] or r["number_flag"] for r in rows if r["label"] == "correct"])}
    return out


async def run(out_path: Path) -> dict:
    """Grade every planted item; write the results."""
    from database.session import engine
    from knowledge import answer as kb_answer

    engine.echo = False
    items = yaml.safe_load(PLANTED_FILE.read_text())
    questions = {q.id: q for q in load_questions()}
    info = await ollama.model_info(GEN_MODEL)
    judge = Judge(info["digest"], JUDGE_SEEDS[0])
    rows = []
    for item in items:
        q = questions[item["qid"]]
        assert q.split == "dev", f"{item['id']}: planted items use dev questions only"
        result = await kb_answer.lookup(q.question)
        passages = [passage_record(c) for c in result.passages]
        for label in ("correct", "error"):
            answer = item[label]
            j = await judge.judge(q.question, answer, passages)
            n_flag, grounding = number_flag(answer, passages, q.question)
            rows.append({"id": item["id"], "qid": q.id, "type": item["type"], "hard": bool(item.get("hard")),
                         "label": label, "answer": answer, "judge_flag": j["faithful"] is False,
                         "judge": j, "number_flag": n_flag, "grounding": grounding,
                         "passages": [{k: p[k] for k in ("doc_path", "heading_path", "authority")} for p in passages]})
    out = {"meta": {"synthetic": True, "started": datetime.now(timezone.utc).isoformat(),
                    "git_commit": _git("rev-parse", "--short", "HEAD"), "ollama": info,
                    "judge_seed": JUDGE_SEEDS[0], "judge_prompt_hash": judge_prompt_hash(),
                    "n_items": len(items), "judge_calls": judge.calls},
           "summary": summarise(rows), "rows": rows}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    return out


def main() -> None:
    """CLI."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    out = asyncio.run(run(Path(args.out)))
    print(json.dumps(out["summary"], indent=1))


if __name__ == "__main__":
    main()
