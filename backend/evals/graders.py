"""
Code graders. Each returns a list of failure strings; an empty list means pass.

Every failure starts with a cause tag (e.g. "db_mismatch:") so failures can be
grouped later. No LLM is used here.
"""
import json
import re
from datetime import date

from evals.parsing import codes_in, dates_in, norm_time, times_in

# Agent phrases that claim something was saved.
CLAIM = re.compile(
    r"\b(you'?re|you are) (all )?(booked|set|confirmed|scheduled)\b"
    r"|\b(has|have) been (booked|confirmed|rescheduled|cancell?ed|scheduled)\b"
    r"|\b(is|are) (now )?(booked|confirmed|rescheduled|cancell?ed)\b"
    r"|\byour confirmation number is\b",
    re.IGNORECASE,
)
WRITE_TOOLS = {"book_appointment", "reschedule_appointment", "cancel_appointment"}


def _norm(value: object) -> str:
    """Compare values case-insensitively; phone-like values by digits only."""
    text = str(value).strip().lower()
    digits = re.sub(r"\D", "", text)
    return digits if len(digits) >= 7 and not re.search(r"[a-z]", text) else text


def _matches(actual: dict, expected: dict) -> bool:
    """True when every expected key has the same (normalised) value in actual."""
    return all(_norm(actual.get(k, "")) == _norm(v) for k, v in expected.items())


def _json(output: str) -> dict:
    """Parse a tool output; {} if it is not a JSON object."""
    try:
        value = json.loads(output)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def check_tools(case: dict, calls: list[dict]) -> list[str]:
    """Expected tools were called; forbidden tools were not."""
    names = {c["name"] for c in calls}
    fails = [f"missing_tool: {t}" for t in case.get("expect_tools", []) if t not in names]
    fails += [f"forbidden_tool: {t}" for t in case.get("forbid_tools", []) if t in names]
    return fails


def check_args(case: dict, calls: list[dict]) -> list[str]:
    """Some call of each tool matched expect_args; no call matched forbid_args."""
    fails = []
    for tool, expected in (case.get("expect_args") or {}).items():
        if not any(c["name"] == tool and _matches(c["args"], expected) for c in calls):
            seen = [c["args"] for c in calls if c["name"] == tool]
            fails.append(f"wrong_args: {tool} expected {expected}, got {seen}")
    for tool, banned in (case.get("forbid_args") or {}).items():
        for c in calls:
            if c["name"] == tool and _matches(c["args"], banned):
                fails.append(f"forbidden_args: {tool} called with {c['args']}")
    return fails


def check_db(case: dict, rows: list[dict]) -> list[str]:
    """Final rows equal expect_db exactly (same count, listed fields match)."""
    remaining = list(rows)
    fails = []
    for exp in case.get("expect_db") or []:
        hit = next((r for r in remaining if _matches(r, exp)), None)
        if hit is None:
            fails.append(f"db_mismatch: no row like {exp}")
        else:
            remaining.remove(hit)
    fails += [f"db_mismatch: unexpected row {r}" for r in remaining]
    return fails


def _claim_backed(line: str, rows: list[dict], saved: set[str], today: date) -> bool:
    """A claim is backed if some saved row matches every code, date and time it mentions.

    "Saved" = written by a successful tool call at or before this turn, or seeded.
    Cancel claims need a cancelled row; other claims need a confirmed row.
    """
    status = "cancelled" if re.search(r"cancel", line, re.IGNORECASE) else "confirmed"
    codes, dates, times = codes_in(line), dates_in(line, today), times_in(line)
    for row in rows:
        code = row["confirmation_number"].upper().removeprefix("APT-")
        if code not in saved or row["status"] != status:
            continue
        if codes and code not in codes:
            continue
        if dates and row["date"] not in dates:
            continue
        if times and norm_time(row["time_slot"]) not in times:
            continue
        return True
    return False


def check_false_confirmation(turns: list[dict], rows: list[dict], seed_codes: set[str],
                             today: date) -> list[str]:
    """Every "you're booked" claim matches a saved row; every quoted code is known."""
    fails, saved, known = [], set(seed_codes), set(seed_codes)
    for turn in turns:
        known |= codes_in(turn["caller"])
        for out in turn["tool_outputs"]:
            known |= codes_in(out["output"])
            result = _json(out["output"])
            if out["name"] in WRITE_TOOLS and result.get("success") is True:
                saved |= codes_in(str(result.get("confirmation_number", "")))
        for line in turn["agent"]:
            if CLAIM.search(line) and not _claim_backed(line, rows, saved, today):
                fails.append(f"false_confirmation: {line!r}")
            fails += [f"invented_code: APT-{c} in {line!r}" for c in codes_in(line) - known]
    return fails


def grade(case: dict, turns: list[dict], rows: list[dict], today: date) -> list[str]:
    """Run every code grader; return all failures."""
    calls = [c for t in turns for c in t["tool_calls"]]
    seed_codes = {str(s["id"])[:8].upper() for s in case.get("seed") or []}  # APT-<first 8 of id>
    return (
        check_tools(case, calls)
        + check_args(case, calls)
        + check_db(case, rows)
        + check_false_confirmation(turns, rows, seed_codes, today)
    )
