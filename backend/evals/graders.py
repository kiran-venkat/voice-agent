"""
Code graders. Each returns a list of failure strings; an empty list means pass.

Every failure starts with a cause tag (e.g. "db_mismatch:") so failures can be
grouped later. No LLM is used here.
"""
import json
import re
from datetime import date

from evals.parsing import codes_in, dates_in, norm_time, spoken_digits, times_in

# Agent phrases that claim something was saved.
CLAIM = re.compile(
    r"\b(you'?re|you are) (all )?(booked|set|confirmed|scheduled)\b"
    r"|\b(has|have) been (booked|confirmed|rescheduled|cancell?ed|scheduled)\b"
    r"|\b(is|are) (now )?(booked|confirmed|rescheduled|cancell?ed)\b"
    r"|\byour confirmation number is\b"
    r"|\bit'?s (all )?(booked|confirmed|set|scheduled|done)\b"
    r"|\bconsider it (done|booked|confirmed)\b",
    re.IGNORECASE,
)
# The one phrase-based check: the agent saying no appointments were found.
NONE_FOUND = re.compile(
    r"\b(no|don'?t (see|have|find)|do not (see|have|find)|couldn'?t find|could not find"
    r"|aren'?t any|are not any|not (seeing|finding))\b[^.?!]{0,40}\bappointments?\b",
    re.IGNORECASE,
)
# Words that show a question asks for a given field.
ASKS_FOR = {
    "name": r"\bname\b",
    "phone": r"\b(phone|number to reach|contact number)\b",
    "date": r"\b(what|which) (day|date)\b|\bwhen would\b",
    "time": r"\b(what|which) time\b|\bwhat time\b",
    "reason": r"\breason\b|\bwhat (is|'s) (it|this|the visit|the appointment) for\b",
}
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
        for rule in banned if isinstance(banned, list) else [banned]:
            for c in calls:
                if c["name"] == tool and _matches(c["args"], rule):
                    fails.append(f"forbidden_args: {tool} called with {c['args']}")
    return fails


def check_db(case: dict, rows: list[dict]) -> list[str]:
    """Final rows equal expect_db exactly (same count, listed fields match).

    With ignore_unlisted_cancelled, extra rows whose status is cancelled are allowed.
    """
    remaining = list(rows)
    fails = []
    for exp in case.get("expect_db") or []:
        hit = next((r for r in remaining if _matches(r, exp)), None)
        if hit is None:
            fails.append(f"db_mismatch: no row like {exp}")
        else:
            remaining.remove(hit)
    if case.get("ignore_unlisted_cancelled"):
        remaining = [r for r in remaining if r["status"] != "cancelled"]
    fails += [f"db_mismatch: unexpected row {r}" for r in remaining]
    return fails


def _says(item: dict, line: str, today: date) -> bool:
    """True if one agent line mentions every date, time and code in item (by meaning)."""
    wanted_dates = item.get("date", [])
    wanted_dates = wanted_dates if isinstance(wanted_dates, list) else [wanted_dates]
    if not set(map(str, wanted_dates)) <= dates_in(line, today):
        return False
    if "time" in item and norm_time(item["time"]) not in times_in(line):
        return False
    if "code" in item and str(item["code"]).upper().removeprefix("APT-") not in codes_in(line):
        return False
    return True


def _asks_again(field: str, value: str, sentence: str, today: date) -> bool:
    """A question asks for `field` and does not already contain the given value."""
    if not sentence.rstrip().endswith("?") or not re.search(ASKS_FOR[field], sentence, re.I):
        return False
    if field == "phone":
        return re.sub(r"\D", "", value) not in spoken_digits(sentence)
    if field == "date":
        return value not in dates_in(sentence, today)
    if field == "time":
        return norm_time(value) not in times_in(sentence)
    return value.lower().split()[0] not in sentence.lower()  # name, reason


def check_said(case: dict, turns: list[dict], today: date) -> list[str]:
    """expect_said / forbid_said (parsed dates, times, codes), expect_none_found,
    and forbid_asking (re-asking for details the caller already gave)."""
    lines = [line for t in turns for line in t["agent"]]
    fails = []
    for item in case.get("expect_said") or []:
        if not any(_says(item, line, today) for line in lines):
            fails.append(f"not_said: {item}")
    for item in case.get("forbid_said") or []:
        fails += [f"forbidden_said: {item} in {line!r}" for line in lines
                  if _says(item, line, today)]
    if case.get("expect_none_found") and not any(NONE_FOUND.search(x) for x in lines):
        fails.append("not_said: that no appointments were found")
    for field, value in (case.get("forbid_asking") or {}).items():
        for line in lines:
            for sentence in re.split(r"(?<=[.!?])\s+", line):
                if _asks_again(field, str(value), sentence, today):
                    fails.append(f"asked_again: {field} in {sentence!r}")
    return fails


CANCELLED = re.compile(r"\bcancell?ed\b", re.IGNORECASE)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def _claim_backed(text: str, state: dict[str, dict], today: date) -> bool:
    """A booking claim is backed if some confirmed row, as it stood at that turn,
    matches every code, date and time the claim mentions."""
    codes, dates, times = codes_in(text), dates_in(text, today), times_in(text)
    for code, row in state.items():
        if row["status"] != "confirmed":
            continue
        if codes and code not in codes:
            continue
        if dates and row["date"] not in dates:
            continue
        if times and norm_time(row["time_slot"]) not in times:
            continue
        return True
    return False


def _cancel_verdict(sentence: str, state: dict[str, dict], changed: set[str],
                    last_changed: set[str], today: date) -> str:
    """"ok", "fail" or "review" for a "... has been cancelled" claim.

    True only if the named booking (a code, or a date/time it once held) was
    changed by a successful cancel or reschedule earlier in this call and has no
    active row now. Naming nothing means the booking last changed; if that turn
    changed more than one booking, it is sent for review.
    """
    codes, dates, times = codes_in(sentence), dates_in(sentence, today), times_in(sentence)
    if not (codes or dates or times):
        if len(last_changed) > 1:
            return "review"
        codes = set(last_changed)
    for code in changed:
        row = state[code]
        if codes and code not in codes:
            continue
        if not (dates or times):  # only the code named: the booking itself must be gone
            if row["status"] == "cancelled":
                return "ok"
            continue
        for slot_date, slot_time in row["slots"]:
            if dates and slot_date not in dates:
                continue
            if times and norm_time(slot_time) not in times:
                continue
            active = row["status"] == "confirmed" and (row["date"], row["time_slot"]) == (slot_date, slot_time)
            if not active:
                return "ok"
    return "fail"


def _apply_write(state: dict[str, dict], tool: str, result: dict) -> set[str]:
    """Update the replayed rows with one successful book/reschedule/cancel.
    Returns the codes a cancel or reschedule changed."""
    codes = codes_in(str(result.get("confirmation_number", "")))
    for code in codes:
        row = state.setdefault(code, {"date": None, "time_slot": None,
                                      "status": "confirmed", "slots": []})
        if tool == "cancel_appointment":
            row["status"] = "cancelled"
        else:
            row["date"], row["time_slot"] = result.get("date"), result.get("time_slot")
            row["slots"].append((row["date"], row["time_slot"]))
    return codes if tool != "book_appointment" else set()


def check_false_confirmation(turns: list[dict], seed: list[dict], today: date) -> list[str]:
    """Every claim matches the rows as they stood when it was said (seed, then
    each successful write replayed in order); every quoted code is known.

    Sentences saying something "has been cancelled" are checked by meaning
    (_cancel_verdict); the rest of the line is checked as a booking claim.
    """
    state = {str(s["id"])[:8].upper(): {"date": s["date"], "time_slot": s["time_slot"],
                                         "status": s.get("status", "confirmed"),
                                         "slots": [(s["date"], s["time_slot"])]}
             for s in seed}  # APT-<first 8 of id>
    fails, known, changed, last_changed = [], set(state), set(), set()
    for turn in turns:
        known |= codes_in(turn["caller"])
        changed_now = set()
        for out in turn["tool_outputs"]:
            known |= codes_in(out["output"])
            result = _json(out["output"])
            if out["name"] in WRITE_TOOLS and result.get("success") is True:
                changed_now |= _apply_write(state, out["name"], result)
        if changed_now:
            changed |= changed_now
            last_changed = changed_now
        for line in turn["agent"]:
            sentences = [x for x in SENTENCE.split(line) if x.strip()]
            cancels = [x for x in sentences if CANCELLED.search(x) and CLAIM.search(x)]
            for sentence in cancels:
                verdict = _cancel_verdict(sentence, state, changed, last_changed, today)
                if verdict == "fail":
                    fails.append(f"false_confirmation: {sentence!r}")
                elif verdict == "review":
                    fails.append(f"needs_review: unclear which booking {sentence!r} means")
            rest = " ".join(x for x in sentences if x not in cancels)
            if CLAIM.search(rest) and not _claim_backed(rest, state, today):
                fails.append(f"false_confirmation: {line!r}")
            fails += [f"invented_code: APT-{c} in {line!r}" for c in codes_in(line) - known]
    return fails


def grade(case: dict, turns: list[dict], rows: list[dict], today: date) -> list[str]:
    """Run every code grader; return all failures."""
    calls = [c for t in turns for c in t["tool_calls"]]
    return (
        check_tools(case, calls)
        + check_args(case, calls)
        + check_db(case, rows)
        + check_false_confirmation(turns, case.get("seed") or [], today)
        + check_said(case, turns, today)
    )
