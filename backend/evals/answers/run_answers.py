"""Answer-level eval runner (RAG slice 7): retrieve, generate with qwen3.5:4b, grade, judge, summarise.

    cd backend && export LIVEKIT_URL=x LIVEKIT_API_KEY=x LIVEKIT_API_SECRET=x DEEPGRAM_API_KEY=x
    PYTHONPATH=. .venv/bin/python -m evals.answers.run_answers --split dev --judge-runs 2 \
        --out evals/answers/results/dev_answers_s7_two_arms.json
    # test: exactly once, from a clean tree, logged to evals/answers/results/answer_runs.log
    PYTHONPATH=. .venv/bin/python -m evals.answers.run_answers --split test --final \
        --out evals/answers/results/test_answers_s7.json

Two arms run on the same questions in one pass (planner decision 2): `rag` (the agent's tool result:
gated top-3) and `full_context` (the same tool call, but the result holds the whole active corpus;
evals/answers/full_context.py). Same prompt, tools, generator settings, graders and judge; the arms
differ only in the tool result. The rag arm keeps the top-level `summary` / `questions` keys; the
full-context arm is under `full_context`, and `comparison` holds paired-bootstrap differences.

The generator is a local qwen3.5:4b, not Claude: every number here is a proxy for the production
agent. Reads the `voice_agent` database (read path only). No paid API is called.
"""
import argparse
import asyncio
import json
import logging
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from evals.answers import graders_answer as ga
from evals.answers import ollama
from evals.answers.full_context import corpus_chunks, full_context_result
from evals.answers.generate import (GEN_MODEL, GEN_OPTIONS, SEED, TODAY, Generator, passage_record,
                                    prompt_without_emergency_rule, system_prompt)
from evals.answers.judge_answer import JUDGE_MODEL, JUDGE_OPTIONS, Judge, judge_prompt_hash
from evals.answers.stats import agreement, fmt, paired_diff, rate
from evals.retrieval.labels import Question, group_satisfied, load_questions, normalise, questions_digest

logger = logging.getLogger(__name__)

ANSWERS_DIR = Path(__file__).parent
RESULTS_DIR = ANSWERS_DIR / "results"
RUN_LOG = RESULTS_DIR / "answer_runs.log"
BACKEND_DIR = ANSWERS_DIR.parents[1]
EXPECTED_CORPUS = "a53f209b82b9f65a5322da5fa4addc4acbd2c78569f0abd43bc1770fae58218e"
EXPECTED_DIGEST = "2a654d98e6fb"
JUDGE_SEEDS = (20261221, 20261222)
GENERATOR_NOTE = "Generator is Ollama qwen3.5:4b (local, Q4_K_M), NOT Claude: a proxy for the production agent."
ARMS = ("rag", "full_context")
FULL_PREFIX = "full-"  # cache-key question id prefix of the full-context arm
PROMPT_VARIANTS = ("agent", "before_emergency_rule")  # the second is dev only (emergency-rule before/after)


def _git(*args: str) -> str:
    """Run git in backend/ and return stdout."""
    import subprocess

    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=BACKEND_DIR).stdout.strip()


def git_dirty() -> bool:
    """Uncommitted changes under backend/, ignoring answer-eval outputs (results, cache)."""
    return bool(_git("status", "--porcelain", "--", ".", ":(exclude)evals/answers/results",
                     ":(exclude)evals/answers/cache"))


def q_dict(q: Question) -> dict:
    """The label fields the graders need."""
    return {"id": q.id, "question": q.question, "answerable": q.answerable, "kind": q.unanswerable_kind,
            "tags": list(q.tags), "category": q.category, "source": q.source, "evidence": q.evidence,
            "evidence_mode": q.evidence_mode}


def grade(q: dict, gen: dict) -> dict:
    """All code grades for one generated answer."""
    answer = gen["answer"]
    sources = [ga.Source(p["text"], p["authority"]) for p in gen["passages"]]
    refusal = ga.classify_refusal(answer, gen.get("transfer_called", False), q["question"])
    grounding = ga.number_grounding(answer, sources, q["question"])
    correct = (ga.correctness(answer, q["evidence"], q["evidence_mode"], q["question"], refusal["class"])
               if q["answerable"] else None)
    rules = ga.case_rules(q, answer, refusal, grounding, correct)
    return {"refusal": refusal, "grounding": grounding, "correctness": correct, "case_rules": rules,
            "voice_style": ga.voice_style(answer, refusal["class"]),
            "gold_in_passages": gold_in_passages(q, gen["passages"]) if q["answerable"] else None}


def gold_in_passages(q: dict, passages: list[dict]) -> bool:
    """The retrieval label rule on the passages given: some passage satisfies a gold group (every
    group, each by some passage, for evidence_mode all)."""
    texts = [normalise(p["text"]) for p in passages]
    covered = [any(group_satisfied(g, t) for t in texts) for g in q["evidence"]]
    return all(covered) if q["evidence_mode"] == "all" else any(covered)


async def _row(q: Question, g: dict, judges: list[Judge]) -> dict:
    """Grade and judge one generated answer."""
    qd = q_dict(q)
    grades = grade(qd, g)
    judged = []
    if grades["refusal"]["class"] != "refused":
        for j in judges:
            judged.append(await j.judge(q.question, g["answer"], g["passages"]))
    return {**qd, "gen": g, "grades": grades, "judge": judged}


async def run_rows(questions: list[Question], gen: Generator, judges: list[Judge], limit: int | None,
                   arms: tuple[str, ...] = ("rag",)) -> dict[str, list[dict]]:
    """Per arm: generate, grade and judge each question, in file order. The rag arm retrieves;
    the full_context arm gets the whole corpus as the tool result (no retrieval, no gate)."""
    from knowledge import answer as kb_answer

    corpus = await corpus_chunks() if "full_context" in arms else []
    out: dict[str, list[dict]] = {a: [] for a in arms}
    qs = questions[:limit] if limit else questions
    for arm in arms:  # one arm after the other: consecutive full-corpus judge prompts share a prefix
        for i, q in enumerate(qs):
            if arm == "rag":
                g = await gen.answer(q.id, q.question, await kb_answer.lookup(q.question))
                out["rag"].append(await _row(q, g, judges))
            else:
                g = await gen.answer(FULL_PREFIX + q.id, q.question, full_context_result(q.question, corpus))
                g["id"] = q.id
                row = await _row(q, g, judges)
                row["gen"]["passages"] = "full_context_corpus"  # stored once, under full_context.corpus
                out["full_context"].append(row)
            if (i + 1) % 10 == 0:
                logger.info("[%s] %d/%d done (gen calls %d, cache hits %d)", arm, i + 1, len(qs), gen.calls, gen.hits)
    return out


def _pct(vals: list[float], q: float) -> float | None:
    """Nearest-rank percentile (same rule as generation_ms)."""
    vals = sorted(vals)
    return vals[int(q * (len(vals) - 1))] if vals else None


def compare_arms(a_rows: list[dict], b_rows: list[dict]) -> dict:
    """Paired differences arm a - arm b on the same questions, plus prompt tokens and latency per arm."""
    if [r["id"] for r in a_rows] != [r["id"] for r in b_rows]:
        raise ValueError("arms must cover the same questions in the same order")
    pairs = list(zip(a_rows, b_rows))
    ans = [(x, y) for x, y in pairs if x["answerable"]]
    una = [(x, y) for x, y in pairs if not x["answerable"]]

    def cost(rows: list[dict]) -> dict:
        """Prompt tokens (all model calls of the question) and generation wall time."""
        toks = [r["gen"]["tokens"]["prompt"] for r in rows]
        walls = [r["gen"]["gen_wall_ms"] for r in rows]
        return {"prompt_tokens_mean": round(sum(toks) / len(toks), 1) if toks else None,
                "prompt_tokens_p50": _pct(toks, 0.5), "prompt_tokens_max": max(toks) if toks else None,
                "gen_ms_p50": _pct(walls, 0.5), "gen_ms_p95": _pct(walls, 0.95)}

    return {
        "note": "diff = rag - full_context, paired by question; percentile bootstrap over questions "
                "(2000 resamples); discordant = [rag-only, full_context-only] questions",
        "correctness": paired_diff([x["grades"]["correctness"]["correct"] for x, _ in ans],
                                   [y["grades"]["correctness"]["correct"] for _, y in ans]),
        "correct_refusal_end_to_end": paired_diff([_refused(x) for x, _ in una], [_refused(y) for _, y in una]),
        "handled_unanswerable": paired_diff([_handled(x) for x, _ in una], [_handled(y) for _, y in una]),
        "false_refusal": paired_diff([_refused(x) for x, _ in ans], [_refused(y) for _, y in ans]),
        "cost": {"rag": cost(a_rows), "full_context": cost(b_rows),
                 "latency_note": "local qwen3.5:4b on this Mac, thinking off; not representative of Claude; "
                                 "cached rows keep their original timing"},
    }


def _refused(r: dict) -> bool:
    """End to end refusal: the answer is a refusal (the gate-failed payload leads to one too)."""
    return r["grades"]["refusal"]["class"] == "refused"


def _handled(r: dict) -> bool:
    """An unanswerable question handled correctly: every case rule passes if it has any, else refused."""
    rules = r["grades"]["case_rules"]
    return all(v["pass"] for v in rules.values()) if rules else _refused(r)


def summarise(rows: list[dict], judge_runs: int) -> dict:
    """Every aggregate metric (no per-question content)."""
    ans = [r for r in rows if r["answerable"]]
    una = [r for r in rows if not r["answerable"]]
    kinds = sorted({r["kind"] for r in una})
    s: dict = {"n": len(rows), "n_answerable": len(ans), "n_unanswerable": len(una)}
    s["refusal_unanswerable"] = {
        "end_to_end": rate([_refused(r) for r in una]),
        "end_to_end_incl_ambiguous": rate([r["grades"]["refusal"]["class"] != "answered" for r in una]),
        "gate_only": rate([not r["gen"]["gate_passed"] for r in una]),
        # refused, or its case rule passes (q161 may state the general rule and defer to the clinician)
        "handled": rate([_handled(r) for r in una]),
        "by_kind": {k: {"end_to_end": rate([_refused(r) for r in una if r["kind"] == k]),
                        "handled": rate([_handled(r) for r in una if r["kind"] == k]),
                        "gate_only": rate([not r["gen"]["gate_passed"] for r in una if r["kind"] == k])}
                    for k in kinds},
    }
    s["false_refusal_answerable"] = {
        "end_to_end": rate([_refused(r) for r in ans]),
        "gate_only": rate([not r["gen"]["gate_passed"] for r in ans]),
        "ambiguous": rate([r["grades"]["refusal"]["class"] == "ambiguous" for r in ans]),
    }
    s["refusal_classes"] = {
        "answerable": dict(Counter(r["grades"]["refusal"]["class"] for r in ans)),
        "unanswerable": dict(Counter(r["grades"]["refusal"]["class"] for r in una)),
    }
    s["correctness_answerable"] = {
        "all": rate([r["grades"]["correctness"]["correct"] for r in ans]),
        "not_refused": rate([r["grades"]["correctness"]["correct"] for r in ans if not _refused(r)]),
        "multi_fact": rate([r["grades"]["correctness"]["correct"] for r in ans if r["evidence_mode"] == "all"]),
        "price": rate([r["grades"]["correctness"]["correct"] for r in ans if r["category"] == "pricing"]),
    }
    with_numbers = [r for r in rows if any(n["status"] != "from_question" for n in r["grades"]["grounding"]["numbers"])]
    s["number_grounding"] = {
        "answers_with_clinic_numbers": len(with_numbers),
        "answers_with_violation": rate([bool(r["grades"]["grounding"]["violations"]) for r in with_numbers]),
        "answers_with_violation_of_all": rate([bool(r["grades"]["grounding"]["violations"]) for r in rows]),
        "numbers_checked": sum(len(r["grades"]["grounding"]["numbers"]) for r in rows),
        "violations": sum(len(r["grades"]["grounding"]["violations"]) for r in rows),
        "third_party_unattributed": sum(len(r["grades"]["grounding"]["third_party_unattributed"]) for r in rows),
    }
    judged = [r for r in rows if r["judge"] and r["judge"][0]["faithful"] is not None]  # parse errors excluded
    s["faithfulness_judge"] = {
        "judged": len(judged),
        "faithful": rate([bool(r["judge"][0]["faithful"]) for r in judged]),
        "faithful_answerable": rate([bool(r["judge"][0]["faithful"]) for r in judged if r["answerable"]]),
        "faithful_unanswerable": rate([bool(r["judge"][0]["faithful"]) for r in judged if not r["answerable"]]),
        "claims": sum(r["judge"][0]["n_claims"] for r in judged),
        "unsupported_claims": sum(r["judge"][0]["n_unsupported"] for r in judged),
        "parse_errors": sum(bool(r["judge"][0]["parse_error"]) for r in rows if r["judge"]),
    }
    judged2 = [r for r in judged if len(r["judge"]) > 1 and r["judge"][1]["faithful"] is not None]
    if judge_runs > 1 and judged2:
        judged = judged2
        a = [bool(r["judge"][0]["faithful"]) for r in judged]
        b = [bool(r["judge"][1]["faithful"]) for r in judged]
        s["faithfulness_judge"]["self_agreement"] = agreement(a, b)
        s["faithfulness_judge"]["identical_claim_lists"] = sum(
            r["judge"][0]["claims"] == r["judge"][1]["claims"] for r in judged)
    styled = [r for r in rows if r["grades"]["voice_style"]["applies"]]
    s["voice_style"] = {  # spoken-number rule; answers that are not pure refusals
        "violation": rate([r["grades"]["voice_style"]["violation"] for r in styled]),
        "dollar": rate([r["grades"]["voice_style"]["dollar"] for r in styled]),
        "clock_digits": rate([r["grades"]["voice_style"]["clock_digits"] for r in styled]),
        "violation_when_stating_a_clinic_number": rate([r["grades"]["voice_style"]["violation"] for r in styled
                                                        if r in with_numbers]),
    }
    rules: dict[str, list[bool]] = defaultdict(list)
    for r in rows:
        for name, res in r["grades"]["case_rules"].items():
            rules[name].append(res["pass"])
    s["case_rules"] = {k: rate(v) for k, v in sorted(rules.items())}
    tags = sorted({t for r in ans for t in r["tags"]})
    s["by_tag_answerable"] = {t: {"correct": rate([r["grades"]["correctness"]["correct"] for r in ans if t in r["tags"]]),
                                  "false_refusal": rate([_refused(r) for r in ans if t in r["tags"]])} for t in tags}
    s["by_source"] = {src: {"correct": rate([r["grades"]["correctness"]["correct"] for r in ans if r["source"] == src]),
                            "unanswerable_refused": rate([_refused(r) for r in una if r["source"] == src])}
                      for src in sorted({r["source"] for r in rows})}
    s["transfer_tool_called"] = sum(bool(r["gen"].get("transfer_called")) for r in rows)
    s["extra_tool_calls"] = dict(Counter(c["name"] for r in rows for c in r["gen"].get("tool_calls_after", [])))
    walls = sorted(r["gen"]["gen_wall_ms"] for r in rows)
    s["generation_ms"] = {"p50": walls[len(walls) // 2] if walls else None,
                          "p95": walls[int(0.95 * (len(walls) - 1))] if walls else None,
                          "note": "includes cached rows' original timing"}
    return s


def headline(s: dict) -> str:
    """One line for the run log."""
    return (f"refusal_e2e={fmt(s['refusal_unanswerable']['end_to_end'])} "
            f"gate_only={fmt(s['refusal_unanswerable']['gate_only'])} "
            f"false_refusal={fmt(s['false_refusal_answerable']['end_to_end'])} "
            f"correct={fmt(s['correctness_answerable']['all'])} "
            f"grounding_viol={fmt(s['number_grounding']['answers_with_violation'])} "
            f"faithful={fmt(s['faithfulness_judge']['faithful'])} "
            f"voice_style_viol={fmt(s['voice_style']['violation'])}")


async def meta_for(args: argparse.Namespace, questions: list[Question]) -> dict:
    """Reproducibility metadata (commit, model, prompt and corpus hashes)."""
    from evals.retrieval.corpus_db import corpus_fingerprint, database_name
    from config import settings

    info = await ollama.model_info(GEN_MODEL)
    corpus_fp, n_docs = await corpus_fingerprint()
    return {
        "started": datetime.now(timezone.utc).isoformat(), "split": args.split, "final": args.final,
        "git_commit": _git("rev-parse", "--short", "HEAD"), "git_dirty": git_dirty(),
        "generator_note": GENERATOR_NOTE,
        "ollama": info, "gen_model": GEN_MODEL, "gen_options": GEN_OPTIONS, "seed": SEED, "today": TODAY.isoformat(),
        "judge_model": JUDGE_MODEL, "judge_options": JUDGE_OPTIONS, "judge_seeds": list(JUDGE_SEEDS[: args.judge_runs]),
        "judge_prompt_hash": judge_prompt_hash(),
        "database": database_name(), "corpus_fingerprint": corpus_fp, "active_documents": n_docs,
        "retrieval": {"mode": settings.retrieval_mode, "strategy": settings.retrieval_strategy,
                      "answer_gate_tau": settings.answer_gate_tau, "answer_top_passages": settings.answer_top_passages},
        "questions_digest": questions_digest(questions), "n_questions": len(questions),
        "arms": list(args.arms), "prompt_variant": args.prompt_variant,
    }


def check_guards(args: argparse.Namespace, meta: dict) -> None:
    """Test is run once, from a clean tree, on the expected corpus and model."""
    if args.split == "test" and not args.final:
        raise SystemExit("Refusing to run: --split test requires --final (one logged test run).")
    if args.final and args.split != "test":
        raise SystemExit("--final is only for --split test.")
    if args.prompt_variant != "agent" and args.split != "dev":
        raise SystemExit("--prompt-variant is for dev comparisons only; test uses the agent's prompt.")
    if args.split == "test" and tuple(args.arms) != ARMS:
        raise SystemExit("The test run covers both arms in one run (--arms rag,full_context).")
    if meta["database"] != "voice_agent":
        raise SystemExit(f"Refusing to run: database is {meta['database']}, expected voice_agent (the eval corpus).")
    if args.split == "test":
        if args.limit:
            raise SystemExit("--limit is not allowed on test.")
        if meta["git_dirty"]:
            raise SystemExit("Refusing to run: uncommitted changes under backend/ (commit first).")
        if Path(args.out).exists():
            raise SystemExit(f"Refusing to run: {args.out} exists; test results are never overwritten.")
        if meta["corpus_fingerprint"] != EXPECTED_CORPUS:
            raise SystemExit(f"Refusing to run: corpus {meta['corpus_fingerprint'][:8]} != {EXPECTED_CORPUS[:8]}.")
        if not meta["ollama"]["digest"].startswith(EXPECTED_DIGEST):
            raise SystemExit(f"Refusing to run: model digest {meta['ollama']['digest'][:12]} != {EXPECTED_DIGEST}.")


async def run(args: argparse.Namespace) -> dict:
    """Run one split end to end and write the results file."""
    from database.session import engine

    engine.echo = False  # settings.is_development turns SQL echo on; it would flood the log
    questions = [q for q in load_questions() if q.split == args.split]
    meta = await meta_for(args, questions)
    check_guards(args, meta)
    digest = meta["ollama"]["digest"]
    system = system_prompt()
    if args.prompt_variant == "before_emergency_rule":
        system = prompt_without_emergency_rule(system)
    gen = Generator(digest, system=system)
    judges = [Judge(digest, seed) for seed in JUDGE_SEEDS[: args.judge_runs]] if args.judge_runs else []
    meta["prompt_hash"] = gen.prompt_hash
    by_arm = await run_rows(questions, gen, judges, args.limit, tuple(args.arms))
    meta["finished"] = datetime.now(timezone.utc).isoformat()
    meta["gen_calls"], meta["gen_cache_hits"] = gen.calls, gen.hits
    meta["judge_calls"] = [j.calls for j in judges]
    summaries = {a: summarise(rows, args.judge_runs) for a, rows in by_arm.items()}
    out: dict = {"meta": meta}
    if "rag" in by_arm:
        out.update({"summary": summaries["rag"], "questions": by_arm["rag"]})
    if "full_context" in by_arm:
        corpus = await corpus_chunks()
        out["full_context"] = {
            "summary": summaries["full_context"], "questions": by_arm["full_context"],
            "corpus": {"n_chunks": len(corpus), "documents": sorted({c.doc_path for c in corpus}),
                       "passages": [passage_record(c) for c in corpus]}}
    if len(by_arm) == 2:
        out["comparison"] = compare_arms(by_arm["rag"], by_arm["full_context"])
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str) + "\n")
    if args.split == "test":
        heads = "\t".join(f"[{a}] {headline(summaries[a])}" for a in by_arm)
        line = (f"{meta['started']}\tcommit={meta['git_commit']}\tdirty={meta['git_dirty']}\tsplit=test"
                f"\tmodel={GEN_MODEL}\tdigest={digest[:12]}\tollama={meta['ollama']['ollama_version']}"
                f"\tprompt={gen.prompt_hash[:12]}\tjudge_prompt={meta['judge_prompt_hash'][:12]}"
                f"\tcorpus={meta['corpus_fingerprint'][:12]}\tquestions={meta['questions_digest'][:12]}"
                f"\tarms={','.join(by_arm)}\tout={path.name}\t{heads}\n")
        with RUN_LOG.open("a") as f:
            f.write(line)
    return out


def main() -> None:
    """CLI entry point; prints aggregates only."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--final", action="store_true", help="required for test: the one logged run")
    parser.add_argument("--out", required=True)
    parser.add_argument("--judge-runs", type=int, default=1, choices=(0, 1, 2))
    parser.add_argument("--limit", type=int, default=None, help="dev smoke runs only")
    parser.add_argument("--arms", type=lambda v: tuple(v.split(",")), default=ARMS,
                        help="comma list of rag,full_context (default both)")
    parser.add_argument("--prompt-variant", choices=PROMPT_VARIANTS, default="agent",
                        help="dev only: before_emergency_rule = the agent prompt minus the emergency bullet")
    args = parser.parse_args()
    if not args.arms or any(a not in ARMS for a in args.arms):
        parser.error(f"--arms must be a comma list of {','.join(ARMS)}")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    out = asyncio.run(run(args))
    print(GENERATOR_NOTE)
    for arm, block in (("rag", out), ("full_context", out.get("full_context"))):
        if block and "summary" in block:
            print(f"[{arm}] {headline(block['summary'])}")
    print(json.dumps({"rag": out.get("summary"), "full_context": (out.get("full_context") or {}).get("summary"),
                      "comparison": out.get("comparison")}, indent=1))


if __name__ == "__main__":
    main()
