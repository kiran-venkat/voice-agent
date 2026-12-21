"""Re-judge the answers of an existing dev results file with the current judge config, and compare
verdicts with the ones stored in that file (RAG slice 7). Used to check that raising the judge's
num_ctx (8192 -> 20480, for the full-context arm) does not change verdicts on the audited answers.

    PYTHONPATH=. .venv/bin/python -m evals.answers.rejudge --dev evals/answers/results/dev_answers_s7.json \
        --out evals/answers/results/dev_rejudge_ctx20k_s7.json

Dev only (refuses a test file). Prints aggregates only.
"""
import argparse
import asyncio
import json
from pathlib import Path

from evals.answers import ollama
from evals.answers.judge_answer import JUDGE_MODEL, JUDGE_OPTIONS, Judge, judge_prompt_hash
from evals.answers.run_answers import JUDGE_SEEDS
from evals.answers.stats import agreement


async def run(dev_path: Path, out_path: Path) -> dict:
    """Judge every judged row again (seed JUDGE_SEEDS[0]) and compare."""
    dev = json.loads(dev_path.read_text())
    if dev["meta"]["split"] != "dev":
        raise SystemExit("rejudge is for dev files only")
    info = await ollama.model_info(JUDGE_MODEL)
    judge = Judge(info["digest"], JUDGE_SEEDS[0])
    rows = []
    for r in dev["questions"]:
        if not r["judge"] or r["judge"][0]["faithful"] is None:
            continue
        new = await judge.judge(r["question"], r["gen"]["answer"], r["gen"]["passages"])
        rows.append({"id": r["id"], "old": r["judge"][0]["faithful"], "new": new["faithful"],
                     "same_claims": new.get("claims") == r["judge"][0].get("claims")})
    both = [x for x in rows if x["new"] is not None]
    out = {"meta": {"dev_file": dev_path.name, "old_judge_options": dev["meta"]["judge_options"],
                    "new_judge_options": JUDGE_OPTIONS, "judge_prompt_hash": judge_prompt_hash(),
                    "old_judge_prompt_hash": dev["meta"]["judge_prompt_hash"], "ollama": info},
           "summary": {"n": len(rows), "parse_errors_new": len(rows) - len(both),
                       "verdict_agreement": agreement([x["old"] for x in both], [x["new"] for x in both]),
                       "identical_claim_lists": sum(x["same_claims"] for x in both),
                       "changed": [x["id"] for x in both if x["old"] != x["new"]]},
           "rows": rows}
    out_path.write_text(json.dumps(out, indent=1) + "\n")
    return out


def main() -> None:
    """CLI."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dev", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = asyncio.run(run(Path(args.dev), Path(args.out)))
    print(json.dumps(out["summary"], indent=1))


if __name__ == "__main__":
    main()
