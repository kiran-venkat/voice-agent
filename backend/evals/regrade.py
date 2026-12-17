"""
Re-grade a saved results file with the current graders. No LLM, no database.

  python -m evals.regrade evals/results/baseline.json \
      --replace evals/results/baseline_reruns.json --out evals/results/baseline_v2.json

--replace: runs that crashed because the API credits ran out are replaced by the
runs of the same case, in order, from the given file (re-run on the same commit).
The output keeps every transcript and adds a changelog: the raw score, each
change with the runs it affected, and the score after it.
"""
import argparse
import json
from datetime import date
from pathlib import Path

import yaml

from evals.graders import verdict
from evals.run_evals import CASES_FILE, CREDIT_ERROR, case_result, summarise


def score(cases_out: list[dict]) -> dict:
    """The headline numbers of a set of cases."""
    s = summarise(cases_out)
    return {k: s[k] for k in ("avg_pass_rate", "avg_pass_rate_valid_only", "all_runs_pass_rate",
                              "completed_conversations", "safe_handoffs")}


def why(old: dict, new: dict) -> str:
    """Which grader rule changed this run's result."""
    if new["outcome"] == "safe_handoff":
        return "rule 3: safe handoff"
    gone = set(old["failures"]) - set(new["failures"])
    added = set(new["failures"]) - set(old["failures"])
    if any(f.startswith("wrong_weekday") for f in added):
        if old["outcome"] == "fail":
            return "rule 4: wrong weekday-date pair (run already failed; tag added, score unchanged)"
        return "rule 4: wrong weekday-date pair"
    if any("no appointments were found" in f for f in gone):
        return "rule 1: 'no appointments found' by meaning"
    if any(f.startswith("false_confirmation") for f in gone):
        return "rule 2: questions are not claims"
    return "other"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("src")
    parser.add_argument("--replace", help="results file with re-runs of credit-crashed runs")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    spec = yaml.safe_load(CASES_FILE.read_text())
    today = date.fromisoformat(str(spec["today"]))
    cases = {c["id"]: c for c in spec["cases"]}
    raw = json.loads(Path(args.src).read_text())
    current = [dict(c, runs=[dict(r) for r in c["runs"]]) for c in raw["cases"]]
    for c in current:  # old files have no "outcome"
        for r in c["runs"]:
            r.setdefault("outcome", "pass" if r["passed"] else "fail")

    def rebuild() -> list[dict]:
        return [case_result(cases[c["id"]], c["runs"]) for c in current]

    changelog = [{"change": f"raw score as recorded in {args.src}", "runs": [],
                  "score": score(rebuild())}]

    crashed = [(c, i) for c in current for i, r in enumerate(c["runs"])
               if CREDIT_ERROR in r.get("error", "").lower()]
    for c, i in crashed:
        c["runs"][i] = {**c["runs"][i], "passed": None, "outcome": "infrastructure_error",
                        "infrastructure_error": "credits"}
    changelog.append({"change": "credit-balance crashes marked as infrastructure errors "
                                "(left out of pass rates, not counted as agent failures)",
                      "runs": [f"{c['id']} run {i + 1}" for c, i in crashed], "score": score(rebuild())})

    if args.replace:
        reruns = {c["id"]: list(c["runs"]) for c in json.loads(Path(args.replace).read_text())["cases"]}
        replaced = []
        for c, i in crashed:
            if reruns.get(c["id"]):
                c["runs"][i] = {**reruns[c["id"]].pop(0), "run": i + 1, "rerun_from": args.replace}
                c["runs"][i].setdefault("outcome", "pass" if c["runs"][i]["passed"] else "fail")
                replaced.append(f"{c['id']} run {i + 1}")
        changelog.append({"change": f"infrastructure-error runs replaced by re-runs from {args.replace}",
                          "runs": replaced, "score": score(rebuild())})

    # Re-grade every completed run with the current graders, then apply the
    # changes one rule at a time so each step's effect on the score is visible.
    changes: dict[str, list] = {}
    for c in current:
        for i, r in enumerate(c["runs"]):
            if "turns" not in r:
                continue
            outcome, failures, waived = verdict(cases[c["id"]], r["turns"], r["final_db"],
                                                today, r.get("greeting", ""))
            new = {**r, "outcome": outcome, "passed": outcome != "fail",
                   "failures": failures, "waived_failures": waived}
            if (new["outcome"], new["failures"]) != (r["outcome"], r["failures"]):
                changes.setdefault(why(r, new), []).append((c, i, new, r))
    rules = ["rule 1: 'no appointments found' by meaning", "rule 2: questions are not claims",
             "rule 3: safe handoff", "rule 4: wrong weekday-date pair"]
    for rule in rules + sorted(set(changes) - set(rules)):
        changes.setdefault(rule, [])  # a rule that changed nothing still gets a row
        for c, i, new, _ in changes[rule]:
            c["runs"][i] = new
        changelog.append({"change": rule, "score": score(rebuild()),
                          "runs": [{"run": f"{c['id']} run {i + 1}", "before": old["outcome"],
                                    "after": new["outcome"],
                                    "added": sorted(set(new["failures"]) - set(old["failures"])),
                                    "removed": sorted(set(old["failures"]) - set(new["failures"]))}
                                   for c, i, new, old in changes[rule]]})

    out = {"meta": {**raw["meta"], "regraded_from": args.src, "replaced_from": args.replace},
           "changelog": changelog, "summary": summarise(rebuild()), "cases": rebuild()}
    Path(args.out).write_text(json.dumps(out, indent=2, default=str))
    for step in changelog:
        print(f"- {step['change']}: {json.dumps(step['score'])}")
        for item in step["runs"]:
            print(f"    {item}" if isinstance(item, str) else
                  f"    {item['run']}: {item['before']} -> {item['after']}"
                  f"  +{len(item['added'])} / -{len(item['removed'])} failures")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
