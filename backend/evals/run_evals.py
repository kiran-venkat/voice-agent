"""
Eval runner: real prompt, real model, real tools, text mode, test database.

Run from backend/:
    .venv/bin/python -m evals.run_evals --estimate                # cost only
    .venv/bin/python -m evals.run_evals --cases book_simple --show
    .venv/bin/python -m evals.run_evals --runs 5 --out evals/results/baseline.json --approve-cost
"""
import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from evals import safety

CASES_FILE = Path(__file__).parent / "cases.yaml"
MAX_TURNS = 12
COST_LIMIT_USD = 5.00
# Assumed cost per conversation until a measured value exists (--cost-from).
ASSUMED_COST_PER_CONVERSATION = 0.06
# USD per million tokens (input, output), from Anthropic's price list.
PRICES = {"claude-haiku-4-5": (1.00, 5.00), "claude-haiku-5-5": (0.10, 0.50)}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """Token cost, or None if the model has no known price (never guessed)."""
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


async def wait_for_greeting(session: object, timeout: float = 10.0) -> str:
    """Return the agent's on_enter greeting once it is in the history."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        said = [m.text_content for m in session.history.messages() if m.role == "assistant"]
        if said and said[0]:
            return said[0]
        await asyncio.sleep(0.05)
    return ""


def turn_from_result(result: object, caller_text: str, latency: float) -> dict:
    """Flatten one RunResult into caller line, agent lines, tool calls and outputs."""
    turn = {"caller": caller_text, "agent": [], "tool_calls": [], "tool_outputs": [],
            "latency_s": round(latency, 3)}
    for event in result.events:
        item = event.item
        if event.type == "message" and item.role == "assistant" and item.text_content:
            turn["agent"].append(item.text_content)
        elif event.type == "function_call":
            turn["tool_calls"].append({"name": item.name, "args": json.loads(item.arguments or "{}")})
        elif event.type == "function_call_output":
            turn["tool_outputs"].append({"name": item.name, "output": item.output,
                                         "is_error": item.is_error})
    return turn


def transfer_requested(turn: dict) -> dict | None:
    """The args of a successful request_human_transfer in this turn, else None.

    In production the AI goes quiet once a human joins. Text mode has no human,
    so the runner ends the conversation here instead of letting it run on.
    """
    failed = {o["name"] for o in turn["tool_outputs"] if o["is_error"]}
    for call in turn["tool_calls"]:
        if call["name"] == "request_human_transfer" and call["name"] not in failed:
            return call["args"]
    return None


def transcript_text(greeting: str, turns: list[dict]) -> str:
    """Readable transcript, used for the judge and --show."""
    lines = [f"Agent: {greeting}"]
    for t in turns:
        lines.append(f"Caller: {t['caller']}")
        for call in t["tool_calls"]:
            lines.append(f"  [tool] {call['name']}({json.dumps(call['args'])})")
        for out in t["tool_outputs"]:
            lines.append(f"  [result] {out['output']}")
        lines.extend(f"Agent: {line}" for line in t["agent"])
    return "\n".join(lines)


async def run_once(case: dict, today: date) -> dict:
    """One conversation for one case: reset DB, talk, grade, judge."""
    import agent
    import anthropic
    import httpx
    from config import settings
    from livekit.agents import AgentSession
    from livekit.plugins import anthropic as lk_anthropic

    from evals import caller as caller_mod
    from evals import metrics
    from evals.graders import verdict as grade_verdict
    from evals.judge import JUDGE_MODEL, judge

    await safety.reset_db(case.get("seed") or [])
    # Same model and key as agent.entrypoint(); the client only adds IPv4-only
    # networking (see caller.ipv4_http_client) with the plugin's own timeouts.
    client = anthropic.AsyncClient(
        api_key=settings.anthropic_api_key,
        http_client=caller_mod.ipv4_http_client(httpx.Timeout(5.0, read=30.0)),
    )
    llm = lk_anthropic.LLM(model=settings.anthropic_model, client=client)
    sim = caller_mod.SimulatedCaller(case["persona"], case["goal"], today.strftime("%A, %B %d %Y"))
    turns: list[dict] = []
    hit_turn_limit = True
    transfer = None

    async with AgentSession(llm=llm) as session:
        await session.start(agent.VoiceAgent())
        greeting = await wait_for_greeting(session)
        agent_text = greeting
        for _ in range(MAX_TURNS):
            caller_text = await sim.reply(agent_text)
            if caller_mod.DONE in caller_text:
                hit_turn_limit = False
                break
            started = time.perf_counter()
            result = await session.run(user_input=caller_text)
            turns.append(turn_from_result(result, caller_text, time.perf_counter() - started))
            agent_text = " ".join(turns[-1]["agent"])
            transfer = transfer_requested(turns[-1])
            if transfer is not None:
                hit_turn_limit = False
                break
        agent_usage = [u for u in session.usage.model_usage if u.type == "llm_usage"]

    rows = await safety.read_db()
    outcome, failures, waived = grade_verdict(case, turns, rows, today, greeting)
    text = transcript_text(greeting, turns)
    verdict = await judge(case, text)
    issues = metrics.caller_issues(case, turns)
    if verdict.get("caller_followed_script") is False:
        issues.append(f"judge: {verdict.get('caller_note', '')}")

    costs = {u.model: cost_usd(u.model, u.input_tokens, u.output_tokens) for u in agent_usage}
    costs["caller"] = cost_usd(caller_mod.CALLER_MODEL, sim.input_tokens, sim.output_tokens)
    costs["judge"] = cost_usd(JUDGE_MODEL, verdict["input_tokens"], verdict["output_tokens"])
    known = [c for c in costs.values() if c is not None]
    return {
        "outcome": outcome,  # pass | safe_handoff | fail
        "passed": outcome != "fail",
        "failures": failures,
        "waived_failures": waived,  # only for safe_handoff
        "invalid_caller": bool(issues),
        "caller_issues": issues,
        "tool_errors": metrics.tool_errors(turns),
        "readback": metrics.readback(turns),
        "hit_turn_limit": hit_turn_limit,
        "turns": turns,
        "greeting": greeting,
        "transcript": text,
        "final_db": rows,
        "ended_by": "transfer" if transfer else ("turn_limit" if hit_turn_limit else "caller"),
        "transfer_requested": transfer,  # {"reason", "caller_name"} or None
        "judge": verdict,
        "tokens": {
            "agent": [{"model": u.model, "input": u.input_tokens, "output": u.output_tokens}
                      for u in agent_usage],
            "caller": {"input": sim.input_tokens, "output": sim.output_tokens},
        },
        "cost_usd": {"by_part": costs, "total": sum(known),
                     "complete": len(known) == len(costs)},
        "latency_s": [t["latency_s"] for t in turns],
    }


CREDIT_ERROR = "credit balance is too low"


def infrastructure_error(exc: Exception) -> str | None:
    """Why a crash is the infrastructure's fault, not the agent's; else None."""
    text = repr(exc).lower()
    if CREDIT_ERROR in text:
        return "credits"
    status = getattr(exc, "status_code", None)
    if status == 429 or "rate_limit" in text:
        return "rate_limit"
    if status == 529 or "overloaded" in text:
        return "overloaded"
    return None


def case_result(case: dict, runs: list[dict]) -> dict:
    """Per-case pass rates. Infrastructure-error runs are left out (and listed);
    all_runs_passed is None until every run has completed."""
    done = [r for r in runs if not r.get("infrastructure_error")]
    passed = sum(r["passed"] for r in done)
    valid = [r for r in done if not r.get("invalid_caller")]
    complete = len(done) == len(runs)
    return {
        "id": case["id"], "category": case["category"],
        "completed_runs": len(done),
        "pass_rate": passed / len(done) if done else None,
        "all_runs_passed": (passed == len(runs)) if complete else None,
        "valid_runs": len(valid),
        "pass_rate_valid_only": (sum(r["passed"] for r in valid) / len(valid)) if valid else None,
        "runs": runs,
    }


def _stats(values: list[float]) -> dict:
    """Mean and max, or None for an empty list."""
    return {"n": len(values), "mean": statistics.mean(values) if values else None,
            "max": max(values) if values else None}


def summarise(cases_out: list[dict]) -> dict:
    """Pass rates (all runs and valid-only), metrics, cost, latency, judge means."""
    all_runs = [r for c in cases_out for r in c["runs"]]
    runs = [r for r in all_runs if not r.get("infrastructure_error")]
    rated = [c for c in cases_out if c["pass_rate"] is not None]
    complete = [c for c in cases_out if c["all_runs_passed"] is not None]
    valid_cases = [c for c in cases_out if c["valid_runs"]]
    first = [r["latency_s"][0] for r in runs if r.get("latency_s")]
    later = [x for r in runs for x in r.get("latency_s", [])[1:]]
    tones = [r["judge"]["tone"] for r in runs if r.get("judge", {}).get("tone")]
    clarity = [r["judge"]["clarity"] for r in runs if r.get("judge", {}).get("clarity")]
    bookings = sum(r["readback"]["bookings"] for r in runs if "readback" in r)
    no_readback = sum(r["readback"]["without_readback"] for r in runs if "readback" in r)
    return {
        "cases": len(cases_out),
        "conversations": len(all_runs),
        "completed_conversations": len(runs),
        "infrastructure_errors": [{"case": c["id"], "run": r["run"], "reason": r["infrastructure_error"]}
                                  for c in cases_out for r in c["runs"] if r.get("infrastructure_error")],
        "avg_pass_rate": statistics.mean(c["pass_rate"] for c in rated) if rated else None,
        "safe_handoffs": sum(1 for r in runs if r.get("outcome") == "safe_handoff"),
        "all_runs_pass_rate": (sum(c["all_runs_passed"] for c in complete) / len(complete)
                               if complete else None),
        "cases_incomplete": len(cases_out) - len(complete),
        "avg_pass_rate_valid_only": (statistics.mean(c["pass_rate_valid_only"] for c in valid_cases)
                                     if valid_cases else None),
        "invalid_caller_runs": [{"case": c["id"], "run": r["run"], "issues": r["caller_issues"]}
                                for c in cases_out for r in c["runs"] if r.get("invalid_caller")],
        "errors": [{"case": c["id"], "run": r["run"], "error": r["error"]}
                   for c in cases_out for r in c["runs"]
                   if r.get("error") and not r.get("infrastructure_error")],
        "turn_limit_hits": sum(1 for r in runs if r.get("hit_turn_limit")),
        "ended_by_transfer": sum(1 for r in runs if r.get("ended_by") == "transfer"),
        "tool_errors": {"total": sum(len(r.get("tool_errors", [])) for r in runs),
                        "runs_with_any": sum(1 for r in runs if r.get("tool_errors"))},
        "readback": {"bookings": bookings, "without_readback": no_readback},
        "total_cost_usd": sum(r.get("cost_usd", {}).get("total", 0) for r in runs),
        "cost_complete": all(r.get("cost_usd", {}).get("complete", False) for r in runs),
        "text_mode_latency_s": {
            "note": "Text mode: LLM + tool time per agent turn. No STT, TTS or audio.",
            "first_turn": _stats(first),
            "later_turns": _stats(later),
        },
        "judge_tone_mean": statistics.mean(tones) if tones else None,
        "judge_clarity_mean": statistics.mean(clarity) if clarity else None,
    }


def git_commit() -> str:
    """Short commit hash of the code under test."""
    out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    return out.stdout.strip()


def git_dirty() -> bool:
    """True if the code under test has uncommitted changes (results not reproducible)."""
    out = subprocess.run(["git", "status", "--porcelain", "--", "."], capture_output=True, text=True)
    return bool(out.stdout.strip())


def estimate(n_conversations: int, cost_from: str | None) -> tuple[float, str]:
    """Estimated cost, from a measured results file if given, else the assumption."""
    if cost_from:
        summary = json.loads(Path(cost_from).read_text())["summary"]
        per = summary["total_cost_usd"] / summary["conversations"]
        return per * n_conversations, f"measured ${per:.4f}/conversation from {cost_from}"
    per = ASSUMED_COST_PER_CONVERSATION
    return per * n_conversations, f"ASSUMED ${per:.2f}/conversation (not measured yet)"


def load_previous(path: str, runs: int) -> dict[str, list[dict]]:
    """Runs saved in an earlier output, by case id. Only on the same, clean commit."""
    old = json.loads(Path(path).read_text())
    if old["meta"]["git_commit"] != git_commit() or git_dirty():
        raise SystemExit("Refusing to resume: code differs from the run being resumed.")
    if old["meta"]["runs_per_case"] != runs:
        raise SystemExit("Refusing to resume: --runs differs from the run being resumed.")
    return {c["id"]: c["runs"] for c in old["cases"]}


def save(path: str, meta: dict, cases_out: list[dict]) -> dict:
    """Write the results file (meta, summary, cases) and return it."""
    from config import settings
    from evals.caller import CALLER_MODEL
    from evals.judge import JUDGE_MODEL

    meta = {**meta, "agent_model": settings.anthropic_model, "caller_model": CALLER_MODEL,
            "judge_model": JUDGE_MODEL}
    output = {"meta": meta, "summary": summarise(cases_out), "cases": cases_out}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(output, indent=2, default=str))
    return output


async def main() -> None:
    """Parse args, check cost, run every case N times, save JSON."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", help="comma-separated case ids (default: all)")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--out", default="evals/results/latest.json")
    parser.add_argument("--estimate", action="store_true", help="print cost estimate and exit")
    parser.add_argument("--cost-from", help="results JSON to take measured cost from")
    parser.add_argument("--approve-cost", action="store_true", help=f"allow runs over ${COST_LIMIT_USD}")
    parser.add_argument("--show", action="store_true", help="print transcripts")
    parser.add_argument("--resume", action="store_true",
                        help="keep completed runs in --out; run only missing or infrastructure-error runs")
    args = parser.parse_args()

    spec = yaml.safe_load(CASES_FILE.read_text())
    today = date.fromisoformat(str(spec["today"]))
    cases = spec["cases"]
    if args.cases:
        wanted = args.cases.split(",")
        cases = [c for c in cases if c["id"] in wanted]
        missing = set(wanted) - {c["id"] for c in cases}
        if missing:
            raise SystemExit(f"Unknown case ids: {sorted(missing)}")

    est, basis = estimate(len(cases) * args.runs, args.cost_from)
    print(f"{len(cases)} cases x {args.runs} runs = {len(cases) * args.runs} conversations")
    print(f"Estimated cost: ${est:.2f} ({basis})")
    if args.estimate:
        return
    if est > COST_LIMIT_USD and not args.approve_cost:
        raise SystemExit(f"Over ${COST_LIMIT_USD:.2f}: re-run with --approve-cost once approved.")

    os.environ["LOG_LEVEL"] = "WARNING"  # quiet the agent's INFO logs
    safety.prepare(today)
    previous = load_previous(args.out, args.runs) if args.resume else {}
    meta = {"started": datetime.now(timezone.utc).isoformat(), "today": today.isoformat(),
            "git_commit": git_commit(), "git_dirty": git_dirty(), "runs_per_case": args.runs,
            "max_turns": MAX_TURNS, "python": sys.version.split()[0], "stopped_early": None}
    cases_out: list[dict] = []
    stop = None
    for case in cases:
        runs = previous.get(case["id"], [])[: args.runs]
        while len(runs) < args.runs:
            runs.append({"run": len(runs) + 1, "passed": None, "infrastructure_error": "not_run",
                         "failures": []})
        for i, old in enumerate(runs):
            if stop or not old.get("infrastructure_error"):
                continue  # completed earlier, or we are stopping
            try:
                run = await run_once(case, today)
            except Exception as exc:
                reason = infrastructure_error(exc)
                run = {"passed": None if reason else False, "error": repr(exc),
                       "infrastructure_error": reason,
                       "failures": [] if reason else [f"error: {exc!r}"]}
                if reason == "credits":
                    stop = "API credits ran out"
            run["run"] = i + 1
            runs[i] = run
            status = run.get("outcome", "").upper() or (
                f"INFRASTRUCTURE ERROR ({run['infrastructure_error']})"
                if run.get("infrastructure_error") else "FAIL")
            flag = " [INVALID CALLER]" if run.get("invalid_caller") else ""
            print(f"  {case['id']} run {i + 1}: {status}{flag} {run['failures'] or ''}")
            if args.show and "transcript" in run:
                print("\n" + run["transcript"] + "\n")
        cases_out.append(case_result(case, runs))
        save(args.out, meta, cases_out)  # after every case, so an interrupted run can resume
    meta["stopped_early"] = stop
    output = save(args.out, meta, cases_out)
    if stop:
        print(f"STOPPED: {stop}. Top up, then re-run the same command with --resume.")
    s = output["summary"]
    print(json.dumps(s, indent=2))
    pct = lambda x: "n/a" if x is None else f"{x:.1%}"  # noqa: E731
    print(f"HEADLINE avg pass rate (completed runs): {pct(s['avg_pass_rate'])}   "
          f"valid-caller runs only: {pct(s['avg_pass_rate_valid_only'])}   "
          f"invalid-caller runs: {len(s['invalid_caller_runs'])}   "
          f"all-{args.runs}-runs pass rate: {pct(s['all_runs_pass_rate'])} "
          f"({s['cases_incomplete']} cases incomplete)   "
          f"safe handoffs: {s['safe_handoffs']}   "
          f"infrastructure errors: {len(s['infrastructure_errors'])}")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
