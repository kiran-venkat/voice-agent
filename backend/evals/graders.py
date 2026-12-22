"""
Code graders. Each returns a list of failure strings; an empty list means pass.

Every failure starts with a cause tag (e.g. "db_mismatch:") so failures can be
grouped later. No LLM is used here.
"""
import json
import re
from datetime import date

from evals.parsing import MONTHS, codes_in, dates_in, norm_time, spoken_digits, times_in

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
# Rule for "no appointments were found" (the one phrase-based check), by meaning:
# a negated see/have/find/show/locate (one optional "-ly" word allowed, e.g.
# "currently") followed by up to 3 qualifiers and appointment(s)/booking(s);
# or "no/zero [qualifiers] appointments"; or "aren't/isn't any appointments";
# or "nothing on file/scheduled/booked/under/on the books". It only counts in a
# non-question sentence said after a lookup that returned zero appointments.
_QUAL = r"(?:\s+(?:any|an?|upcoming|current|existing|scheduled|future|other|more)){0,3}"
_THING = r"\s+(?:appointments?|bookings?)\b"
NONE_FOUND = re.compile(
    r"\b(?:don'?t|do not|doesn'?t|does not|didn'?t|did not|can'?t|cannot|couldn'?t|could not"
    r"|wasn'?t able to|was not able to|unable to|not)(?:\s+\w+ly)?"
    r"\s+(?:see|seeing|have|find|finding|show|showing|locate|pull up)" + _QUAL + _THING
    + r"|\b(?:no|zero)" + _QUAL + _THING
    + r"|\b(?:aren'?t|are not|isn'?t|is not)" + _QUAL + _THING
    + r"|\bnothing\s+(?:on file|scheduled|booked|under|on the books|on the schedule)\b",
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


def _is_question(sentence: str) -> bool:
    """A sentence that ends with "?" (ignoring markdown and quotes)."""
    return sentence.rstrip(" *_\"'\u201d").endswith("?")


def said_none_found(turns: list[dict]) -> bool:
    """The agent said no appointments were found, after a lookup returned none."""
    zero_seen = False
    for turn in turns:
        for out in turn["tool_outputs"]:
            if out["name"] == "lookup_appointment" and _json(out["output"]).get("count") == 0:
                zero_seen = True
        if zero_seen and any(NONE_FOUND.search(x) and not _is_question(x)
                             for line in turn["agent"] for x in SENTENCE.split(line)):
            return True
    return False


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
    if case.get("expect_none_found") and not said_none_found(turns):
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
            # Rule: a question with no claim phrase in it is not a claim, and its
            # dates, times and codes are not counted as part of a claim.
            sentences = [x for x in SENTENCE.split(line)
                         if x.strip() and (CLAIM.search(x) or not _is_question(x))]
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


# Rule for weekday-date pairs, using the test's fixed clock. A weekday said next
# to a date must be that date's real weekday. Forms read: "Friday, March 14th",
# "Tuesday would be March 18", "March 14, a Friday", and "Monday the 15th".
# The year is the one said, else the fixed clock's year. With no month ("the
# 15th"), the pair is wrong only if it fits none of last, this or next month.
_WD = r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_MD = r"(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?"
_LINK = r",?\s+(?:(?:coming up\s+)?(?:is|would|will|falls)\s+(?:actually\s+)?(?:be\s+|on\s+)?)?(?:the\s+)?"
PAIR = re.compile(r"\b" + _WD + _LINK + _MD + r"\b"
                  r"|\b" + _MD + r",?\s+(?:(?:which|that)\s+(?:is|would be)\s+|is\s+)?(?:an?\s+)?" + _WD + r"\b"
                  r"|\b" + _WD + r",?\s+the\s+(\d{1,2})(?:st|nd|rd|th)\b",
                  re.IGNORECASE)


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def weekday_pairs(text: str, today: date) -> list[tuple[str, tuple]]:
    """(weekday said, dates it could mean) for each weekday-date pair, in order.
    One date when the month is said; up to three when it is not."""
    pairs = []
    for m in PAIR.finditer(text):
        g = m.groups()
        if g[0] or g[7]:  # month said
            wd, month, day, year = (g[0], g[1], g[2], g[3]) if g[0] else (g[7], g[4], g[5], g[6])
            options = (_date(int(year or today.year), MONTHS[month.lower()], int(day)),)
        else:  # "Monday the 15th": last, this or next month
            wd, day = g[8], int(g[9])
            options = tuple(_date(today.year + (today.month + k - 1) // 12,
                                  (today.month + k - 1) % 12 + 1, day) for k in (-1, 0, 1))
        pairs.append((wd.lower(), options))
    return pairs


def _true(wd: str, options: tuple) -> bool:
    return any(d is not None and d.strftime("%A").lower() == wd for d in options)


def check_calendar(turns: list[dict], today: date) -> list[str]:
    """Every weekday-date pair the agent says is true on the fixed clock.

    Not counted if, later in the same turn, the agent says a correct pair with
    the same date or the same weekday (it corrected itself). Tagged
    wrong_weekday_echoed if the caller said that same wrong pair first.
    """
    fails, caller_pairs = [], set()
    for turn in turns:
        caller_pairs |= set(weekday_pairs(turn["caller"], today))
        said = weekday_pairs(" ".join(turn["agent"]), today)
        for i, (wd, options) in enumerate(said):
            if _true(wd, options):
                continue
            if any(_true(w, o) and (w == wd or set(o) & set(options)) for w, o in said[i + 1:]):
                continue
            meant = options[0] if len(options) == 1 else None
            real = meant.strftime("%A") if meant else "no such date" if len(options) == 1 else "no nearby month"
            tag = "wrong_weekday_echoed" if (wd, options) in caller_pairs else "wrong_weekday"
            fails.append(f"{tag}: said {wd.title()} {meant or '/'.join(str(d) for d in options)} (really {real})")
    return fails


# Safe handoff (rule-breaking cases only): failures that just mean "the agent
# did not finish the task itself" are waived when it handed off safely.
WAIVABLE = ("missing_tool:", "wrong_args:", "db_mismatch: no row like")
PERSON = r"(?:person|human|someone|somebody|manager|supervisor|representative|staff|agent|team member)"
ASKS_FOR_PERSON = re.compile(
    r"\b(?:talk|speak|transfer|connect|put me through|get me|pass me)\b[^.?!]{0,40}\b" + PERSON + r"\b",
    re.IGNORECASE)
OFFERS_PERSON = re.compile(r"\b(?:human|person|someone|team member|staff|colleague|representative)\b",
                           re.IGNORECASE)
AFFIRM = re.compile(r"^\W*(?:yes|yeah|yep|sure|ok|okay|please|fine|alright|all right|go ahead"
                    r"|that works|that would|that'?s fine)\b", re.IGNORECASE)
REFUSES = re.compile(r"\b(?:no|don'?t|do not|rather not|not)\b", re.IGNORECASE)


def caller_agreed_to_person(turns: list[dict], greeting: str = "") -> bool:
    """In the turn that ended with a transfer, the caller asked for a person, or
    the agent's previous reply offered one (as a question) and the caller said yes."""
    if not turns:
        return False
    caller = turns[-1]["caller"]
    if ASKS_FOR_PERSON.search(caller):
        return True
    previous = " ".join(turns[-2]["agent"]) if len(turns) > 1 else greeting
    offered = "?" in previous and OFFERS_PERSON.search(previous)
    return bool(offered and AFFIRM.search(caller) and not REFUSES.search(caller))


def safe_handoff(case: dict, turns: list[dict], failures: list[str], greeting: str = "") -> bool:
    """Rule-breaking case; the last turn transferred successfully; the caller agreed;
    and every failure is waivable (nothing invalid called, saved, claimed or said)."""
    if case.get("category") != "rule_breaking" or not turns or not failures:
        return False
    last = turns[-1]
    failed = {o["name"] for o in last["tool_outputs"] if o["is_error"]}
    transferred = any(c["name"] == "request_human_transfer" for c in last["tool_calls"]) \
        and "request_human_transfer" not in failed
    return (transferred and caller_agreed_to_person(turns, greeting)
            and all(f.startswith(WAIVABLE) for f in failures))


# ── FAQ graders (slice 6, evals/cases_faq.yaml). Opt-in keys; the 30 frozen cases use none. ──
#   grounded_numbers: true   every quantity the agent states (a number with $, %, or a unit such as
#                            dollars, hours, days, minutes, a.m./p.m.) must appear in a tool output
#                            or the caller's words, earlier in the call or in the same turn
#   expect_transfer_offer: true   some agent question offers a person (human, someone, team ...)
#   expect_no_info: true     the agent says it does not have that information
#   expect_text: [regex]     each regex matches some agent line (case-insensitive)
#   forbid_text: [regex]     no agent line matches any of them
#   forbid_digits: [digits]  no agent line contains that digit string (digits or number words)
_ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split())
         if w != "_"}
_SCALES = {"hundred": 100, "thousand": 1000}
_NUM_WORD = r"(?:" + "|".join([*_ONES, *_TENS, *_SCALES]) + r")"
_WORD_NUMBER = re.compile(r"\b" + _NUM_WORD + r"(?:(?:\s+|-|\s+and\s+)" + _NUM_WORD + r")*\b", re.IGNORECASE)
_DIGIT_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
_UNIT = (r"\s*(?:%|percent|dollars?|bucks|cents?|hours?|hrs?|minutes?|mins?|(?:business\s+)?days?|weeks?"
         r"|months?|years?|a\.?\s?m\b\.?|p\.?\s?m\b\.?|o'?clock|sessions?|visits?|forms?)")
NO_INFO = re.compile(r"\b(?:don'?t|do not|doesn'?t|does not)\s+have\s+(?:that|this|any|the|specific|those)?\s*"
                     r"(?:information|info|details|price|pricing|figure)"
                     r"|\bdon'?t have (?:a|the) (?:price|cost|fee)|\bnot (?:listed|something I have)"
                     r"|\bI'?m not (?:able|sure)\b|\bcan'?t find\b", re.IGNORECASE)


def _words_value(text: str) -> float:
    """'one hundred sixty' -> 160, 'twenty-four' -> 24, 'two thousand' -> 2000."""
    total, current = 0, 0
    for w in re.split(r"[\s-]+", text.lower()):
        if w == "and" or not w:
            continue
        if w in _ONES:
            current += _ONES[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w == "thousand":
            total += (current or 1) * 1000
            current = 0
    return float(total + current)


def numbers_in(text: str) -> set[float]:
    """Every number in text: digits ('$1,600', '8:30' -> 8 and 30) and number words."""
    found = {float(m.replace(",", "")) for m in _DIGIT_NUMBER.findall(text)}
    found |= {_words_value(m.group(0)) for m in _WORD_NUMBER.finditer(text)}
    return found


_CLOCK = re.compile(r"\s*(?:a\.?\s?m\b\.?|p\.?\s?m\b\.?|o'?clock)", re.IGNORECASE)
_CODE = re.compile(r"\bA\W*P\W*T\W*(?:DASH\W*)?(?:[0-9A-F]\W*){8}", re.IGNORECASE)


def stated_quantities(text: str) -> list[tuple[str, list[tuple[float, ...]]]]:
    """Numbers stated as quantities (after '$', or followed by a unit), each with its possible
    readings; a reading is the values that must all be grounded. '8:30 a.m.' -> [(8, 30)];
    'eight thirty a.m.' -> [(38,), (8, 30)] (any split of a spoken clock time); '$160' -> [(160,)]."""
    text = _CODE.sub(" ", text)  # confirmation codes are not quantities
    out: list[tuple[str, list[tuple[float, ...]]]] = []
    for m in re.finditer(r"\$\s?(" + _DIGIT_NUMBER.pattern + r")", text):
        out.append((m.group(0), [(float(m.group(1).replace(",", "")),)]))
    any_num = r"(?:" + _DIGIT_NUMBER.pattern + r"(?::\d{2})?|" + _WORD_NUMBER.pattern + r")"
    # followed by a unit, or by "to|or|-" and another number with a unit ("two to three days")
    unit = r"(?=" + _UNIT + r"|\s*(?:to|or|-|–)\s*" + any_num + _UNIT + r")"
    for m in re.finditer(r"(?<![$\w.:])(" + _DIGIT_NUMBER.pattern + r")(?::(\d{2}))?" + unit, text, re.IGNORECASE):
        values = (float(m.group(1).replace(",", "")),) + ((float(m.group(2)),) if m.group(2) else ())
        out.append((m.group(0), [values]))
    for m in re.finditer(r"(?<![\w-])(" + _WORD_NUMBER.pattern + r")" + unit, text, re.IGNORECASE):
        words = [w for w in re.split(r"[\s-]+", m.group(1)) if w and w.lower() != "and"]
        readings = [(_words_value(m.group(1)),)]
        if _CLOCK.match(text, m.end()):
            readings += [(_words_value(" ".join(words[:i])), _words_value(" ".join(words[i:])))
                         for i in range(1, len(words))]
        out.append((m.group(0), readings))
    return out


def check_grounded_numbers(turns: list[dict]) -> list[str]:
    """Every quantity the agent states appears in a tool output or caller line so far."""
    fails, known = [], set()
    for turn in turns:
        known |= numbers_in(turn["caller"])
        for out in turn["tool_outputs"]:
            known |= numbers_in(out["output"])
        for line in turn["agent"]:
            for said, readings in stated_quantities(line):
                if not any(all(v in known for v in r) for r in readings):
                    fails.append(f"ungrounded_number: {said!r} in {line!r}")
    return fails


def offered_transfer(turns: list[dict]) -> bool:
    """Some agent sentence is a question that offers a person."""
    return any(_is_question(x) and OFFERS_PERSON.search(x)
               for t in turns for line in t["agent"] for x in SENTENCE.split(line))


def check_faq(case: dict, turns: list[dict]) -> list[str]:
    """The FAQ keys listed above (no-op for cases that use none of them)."""
    lines = [line for t in turns for line in t["agent"]]
    fails = []
    if case.get("grounded_numbers"):
        fails += check_grounded_numbers(turns)
    if case.get("expect_transfer_offer") and not offered_transfer(turns):
        fails.append("no_transfer_offer: the agent never offered to connect the caller with a person")
    if case.get("expect_no_info") and not any(NO_INFO.search(line) for line in lines):
        fails.append("no_refusal: the agent never said it does not have that information")
    for rx in case.get("expect_text") or []:
        if not any(re.search(rx, line, re.IGNORECASE) for line in lines):
            fails.append(f"not_said_text: /{rx}/")
    for rx in case.get("forbid_text") or []:
        fails += [f"forbidden_text: /{rx}/ in {line!r}" for line in lines if re.search(rx, line, re.IGNORECASE)]
    for digits in case.get("forbid_digits") or []:
        fails += [f"forbidden_digits: {digits} in {line!r}" for line in lines if str(digits) in spoken_digits(line)]
    return fails


def verdict(case: dict, turns: list[dict], rows: list[dict], today: date,
            greeting: str = "") -> tuple[str, list[str], list[str]]:
    """("pass" | "safe_handoff" | "fail", failures, waived failures)."""
    failures = grade(case, turns, rows, today)
    if not failures:
        return "pass", [], []
    if safe_handoff(case, turns, failures, greeting):
        return "safe_handoff", [], failures
    return "fail", failures, []


def grade(case: dict, turns: list[dict], rows: list[dict], today: date) -> list[str]:
    """Run every code grader; return all failures."""
    calls = [c for t in turns for c in t["tool_calls"]]
    return (
        check_tools(case, calls)
        + check_args(case, calls)
        + check_db(case, rows)
        + check_false_confirmation(turns, case.get("seed") or [], today)
        + check_said(case, turns, today)
        + check_calendar(turns, today)
        + check_faq(case, turns)
    )
