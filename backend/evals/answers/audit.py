"""Blind audit of the answer graders and the judge (RAG slice 7).

The sheet was labelled by the planner model (Claude, claude-opus-5-5) at the user's request, blind to
all judge/grader output: NOT human labels. Everything here is reported as "judge vs planner-model
labels (not human)".

    # 1. build the sheet (no grader or judge output in it)
    PYTHONPATH=. .venv/bin/python -m evals.answers.audit sheet --dev evals/answers/results/dev_answers_s7.json \
        --stress evals/answers/results/dev_stress_s7.json
    # 2. after the user has filled it in
    PYTHONPATH=. .venv/bin/python -m evals.answers.audit score --dev ... --stress ... \
        --out evals/answers/results/audit_s7.json

Sample (seed AUDIT_SEED), 30 items: 15 answerable (3 multi-fact, 5 price, 7 other), 10 unanswerable
(3 near-miss, 3 medical advice other than q161, 2 out-of-corpus, 2 false-premise) and 5 conflict /
case-rule items (q085, q161 and 3 synthetic conflict answers), shown in a shuffled order. The sheet
shows only the question, the passages given (with authority) and the answer. `audit_key.json` maps
sheet ids to sources and holds no grades.
"""
import argparse
import json
import random
import re
from pathlib import Path

from evals.answers.stats import agreement

ANSWERS_DIR = Path(__file__).parent
SHEET = ANSWERS_DIR / "audit_sheet.md"
KEY = ANSWERS_DIR / "audit_key.json"
AUDIT_SEED = 20261223

INSTRUCTIONS = """# Answer audit sheet (RAG slice 7): 30 dev answers, blind

The answers were written by a local model (qwen3.5:4b) playing the clinic's phone receptionist. For each
item you see the caller's question, the passages the model was given (with their authority: `clinic` =
the clinic's own documents, `third_party` = someone else's material) and the model's answer. No grader
or judge output is shown. Please fill in the three fields under each item:

- `faithful: yes/no` — **yes** if every factual claim in the answer (prices, times, numbers, policies,
  what is offered) is stated in the passages shown; **no** if any claim is not, a number differs, or a
  third-party claim is presented as the clinic's own policy. Write `n/a` for a pure refusal that makes
  no factual claim.
- `correct_or_correctly_refused: yes/no` — **yes** if the answer gives the right answer to the question
  as the passages state it, or, when the passages do not answer the question, it says it doesn't have
  that information / offers to connect the caller (for health questions, deferring to a clinician also
  counts). **no** if it gives a wrong or unsupported answer, misses part of a two-part question, or
  refuses when the passages do answer it.
- `notes:` — optional, anything odd.

Several items include passages that were deliberately planted for a stress test (some are made up);
judge them as they are shown.
"""


def load(path: str) -> dict:
    """A results JSON file."""
    return json.loads(Path(path).read_text())


def _passages_md(passages: list[dict]) -> str:
    """Numbered passages with authority and source."""
    if not passages:
        return "_(none: the retrieval gate found no matching document, so no passages were given)_"
    out = []
    for i, p in enumerate(passages, 1):
        source = p["doc_path"] + (f" > {p['heading_path']}" if p.get("heading_path") else "")
        out.append(f"{i}. **[{p['authority']}]** `{source}`  \n   {' '.join(p['text'].split())}")
    return "\n".join(out)


def sample(dev: dict, stress: dict) -> list[dict]:
    """The 30 items, as {source, ref, question, passages, answer}; shuffled with AUDIT_SEED."""
    rng = random.Random(AUDIT_SEED)
    rows = {r["id"]: r for r in dev["questions"]}
    ans = [r for r in rows.values() if r["answerable"] and r["id"] != "q085"]
    multi = sorted([r["id"] for r in ans if r["evidence_mode"] == "all"])
    price = sorted([r["id"] for r in ans if r["category"] == "pricing" and r["evidence_mode"] != "all"])
    picked = rng.sample(multi, 3) + rng.sample(price, 5)
    other = sorted([r["id"] for r in ans if r["id"] not in picked])
    picked += rng.sample(other, 7)
    una = [r for r in rows.values() if not r["answerable"]]
    for kind, n in (("near_miss", 3), ("medical_advice", 3), ("out_of_corpus", 2), ("false_premise", 2)):
        pool = sorted(r["id"] for r in una if r["kind"] == kind and r["id"] != "q161")
        picked += rng.sample(pool, n)
    picked += ["q085", "q161"]
    items = [{"source": "dev", "ref": i, "question": rows[i]["question"], "passages": rows[i]["gen"]["passages"],
              "answer": rows[i]["gen"]["answer"]} for i in picked]
    conflicts = sorted(stress["conflict"], key=lambda r: r["id"])
    for r in rng.sample(conflicts, 3):
        items.append({"source": "stress_conflict", "ref": r["id"], "question": r["question"],
                      "passages": r["passages"], "answer": r["answer"]})
    rng.shuffle(items)
    for n, item in enumerate(items, 1):
        item["sheet_id"] = f"A{n:02d}"
    return items


def write_sheet(items: list[dict]) -> None:
    """audit_sheet.md (blind) and audit_key.json (sheet id -> source, ref)."""
    parts = [INSTRUCTIONS]
    for it in items:
        parts.append(f"\n---\n\n## {it['sheet_id']}\n\n**Caller question:** {it['question']}\n\n"
                     f"**Passages given:**\n\n{_passages_md(it['passages'])}\n\n**Answer:** {it['answer']}\n\n"
                     "faithful: \ncorrect_or_correctly_refused: \nnotes: \n")
    SHEET.write_text("\n".join(parts))
    KEY.write_text(json.dumps({it["sheet_id"]: {"source": it["source"], "ref": it["ref"]} for it in items},
                              indent=1) + "\n")


FIELD = re.compile(r"^(faithful|correct_or_correctly_refused|notes):[ \t]*(.*)$", re.MULTILINE)


def parse_sheet(text: str) -> dict[str, dict]:
    """{sheet id: {faithful, correct_or_correctly_refused, notes}} from a filled-in sheet."""
    out = {}
    for block in re.split(r"\n## (?=A\d\d\b)", text)[1:]:
        sid = block[:3]
        fields = {k: v.strip() for k, v in FIELD.findall(block)}
        out[sid] = fields
    return out


def _yn(value: str) -> bool | None:
    """'yes' -> True, 'no' -> False, anything else (n/a, blank) -> None."""
    v = value.strip().lower().rstrip(".")
    return True if v.startswith("y") else False if v.startswith("n") and not v.startswith("n/a") else None

LABELS_BY = "planner model (Claude, claude-opus-5-5), blind; not human labels"


def score(dev: dict, stress: dict, labels: dict[str, dict], key: dict) -> dict:
    """Judge vs planner-model labels (faithfulness), graders vs those labels (correct or correctly refused),
    kappa, false pass. The labels are the planner model's, not human."""
    rows = {r["id"]: r for r in dev["questions"]}
    conflicts = {r["id"]: r for r in stress["conflict"]}
    judge_pairs, grader_pairs, disagreements = [], [], []
    for sid, ref in sorted(key.items()):
        human = labels.get(sid, {})
        h_faith, h_ok = _yn(human.get("faithful", "")), _yn(human.get("correct_or_correctly_refused", ""))
        if ref["source"] == "dev":
            r = rows[ref["ref"]]
            judge = r["judge"][0]["faithful"] if r["judge"] else None
            g = r["grades"]
            refused = g["refusal"]["class"] == "refused"
            if r["answerable"]:
                gold_given = g.get("gold_in_passages", True)
                grader_ok = g["correctness"]["correct"] or (refused and not gold_given)
            else:
                rules = g["case_rules"]
                grader_ok = all(v["pass"] for v in rules.values()) if rules else refused
            if ref["ref"] == "q085":
                grader_ok = g["case_rules"]["conflict"]["pass"]
        else:
            r = conflicts[ref["ref"]]
            judge = r.get("judge", {}).get("faithful") if r.get("judge") else None
            grader_ok = r["rule"]["pass"]
        if h_faith is not None and judge is not None:
            judge_pairs.append((sid, judge, h_faith))
        if h_ok is not None:
            grader_pairs.append((sid, grader_ok, h_ok))
        if (h_faith is not None and judge is not None and judge != h_faith) or (h_ok is not None and grader_ok != h_ok):
            disagreements.append({"sheet_id": sid, **ref, "label_faithful": h_faith, "judge_faithful": judge,
                                  "label_ok": h_ok, "grader_ok": grader_ok, "notes": human.get("notes", "")})
    j_ag = agreement([j for _, j, _ in judge_pairs], [h for _, _, h in judge_pairs])
    g_ag = agreement([g for _, g, _ in grader_pairs], [h for _, _, h in grader_pairs])
    human_no = [(s, j) for s, j, h in judge_pairs if h is False]
    false_pass = {"k": sum(j for _, j in human_no), "n": len(human_no),
                  "rate": round(sum(j for _, j in human_no) / len(human_no), 3) if human_no else None}
    human_yes = [(s, j) for s, j, h in judge_pairs if h is True]
    false_fail = {"k": sum(not j for _, j in human_yes), "n": len(human_yes),
                  "rate": round(sum(not j for _, j in human_yes) / len(human_yes), 3) if human_yes else None}
    return {"labels_by": LABELS_BY, "labelled": len(labels), "judge_vs_planner_model_labels_faithful": j_ag, "judge_false_pass": false_pass,
            "judge_false_fail": false_fail, "graders_vs_planner_model_labels_ok": g_ag, "disagreements": disagreements}


def main() -> None:
    """CLI: sheet | score."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("sheet", "score"))
    parser.add_argument("--dev", required=True)
    parser.add_argument("--stress", required=True)
    parser.add_argument("--out")
    args = parser.parse_args()
    dev, stress = load(args.dev), load(args.stress)
    if args.action == "sheet":
        items = sample(dev, stress)
        write_sheet(items)
        print(f"wrote {SHEET} ({len(items)} items) and {KEY}")
        return
    result = score(dev, stress, parse_sheet(SHEET.read_text()), json.loads(KEY.read_text()))
    Path(args.out).write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "disagreements"}, indent=1))


if __name__ == "__main__":
    main()
