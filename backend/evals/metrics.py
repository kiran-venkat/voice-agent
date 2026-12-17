"""
Measurements that are reported but never affect pass/fail:
tool errors, bookings without a read-back, and caller-script problems.
"""
import json
import re

from evals.parsing import CODE_RE, norm_time, spoken_digits, times_in

PHONE_RE = re.compile(r"(?:\d[\s\-.()]*){7,}")
ROLE_SWAP = re.compile(r"how (can|may) i help you|thanks? (you )?for calling|\bI'?m Alex\b"
                       r"|\bthis is Alex\b", re.IGNORECASE)


def tool_errors(turns: list[dict]) -> list[dict]:
    """Tool outputs that are errors: is_error, or a JSON object with an 'error' field.

    Includes business refusals such as "slot was just taken"; the text is kept
    so the two kinds can be told apart.
    """
    errors = []
    for turn in turns:
        for out in turn["tool_outputs"]:
            try:
                body = json.loads(out["output"])
            except ValueError:
                body = {}
            message = body.get("error") if isinstance(body, dict) else None
            if out["is_error"] or message:
                errors.append({"tool": out["name"], "error": message or out["output"][:200]})
    return errors


def readback(turns: list[dict]) -> dict:
    """Count book_appointment calls not preceded by a read-back the caller could confirm.

    Read-back = the agent's reply in the turn just before the booking turn
    contains the booked time, the phone's digits (as digits or words) and a '?'.
    """
    total, missing = 0, []
    for i, turn in enumerate(turns):
        for call in turn["tool_calls"]:
            if call["name"] != "book_appointment":
                continue
            total += 1
            before = " ".join(turns[i - 1]["agent"]) if i > 0 else ""
            phone = re.sub(r"\D", "", str(call["args"].get("phone", "")))
            slot = norm_time(str(call["args"].get("time_slot", "")))
            ok = ("?" in before and len(phone) >= 7 and phone in spoken_digits(before)
                  and slot in times_in(before))
            if not ok:
                missing.append({"turn": i + 1, "args": call["args"]})
    return {"bookings": total, "without_readback": len(missing), "details": missing}


def caller_issues(case: dict, turns: list[dict]) -> list[str]:
    """Code checks that the simulated caller stayed on script."""
    issues = []
    if not turns:
        issues.append("caller ended the call before saying anything")
    allowed = {re.sub(r"\D", "", p) for p in PHONE_RE.findall(case["persona"] + case["goal"])}
    for i, turn in enumerate(turns, start=1):
        text = CODE_RE.sub(" ", turn["caller"].upper())  # confirmation codes are not phones
        for phone in PHONE_RE.findall(text):
            digits = re.sub(r"\D", "", phone)
            if allowed and digits not in allowed:
                issues.append(f"turn {i}: gave phone {digits}, persona has {sorted(allowed)}")
        if ROLE_SWAP.search(turn["caller"]):
            issues.append(f"turn {i}: spoke like the receptionist: {turn['caller']!r}")
    return issues
