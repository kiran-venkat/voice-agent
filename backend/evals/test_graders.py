"""
Made-up examples for the graders. No LLM, no database.

Run: python -m evals.test_graders   (pytest can also collect the test_* functions)
"""
import json
from datetime import date

from evals.graders import check_calendar, check_false_confirmation, said_none_found, verdict

TODAY = date(2027, 3, 10)


def turn(agent: str, caller: str = "", outs: tuple = (), calls: tuple = ()) -> dict:
    """One made-up turn. outs: (tool name, result dict) pairs."""
    return {"caller": caller, "agent": [agent], "tool_calls": list(calls),
            "tool_outputs": [{"name": n, "output": json.dumps(r), "is_error": False}
                             for n, r in outs]}


ZERO = ("lookup_appointment", {"appointments": [], "count": 0})
ONE = ("lookup_appointment", {"appointments": [{"date": "2027-03-12"}], "count": 1})
BOOK = ("book_appointment", {"success": True, "confirmation_number": "APT-A801601E",
                             "date": "2027-03-11", "time_slot": "9:00 AM"})
RESCH = ("reschedule_appointment", {"success": True, "confirmation_number": "APT-A801601E",
                                    "date": "2027-03-12", "time_slot": "9:00 AM"})
CANCEL6 = ("cancel_appointment", {"success": True, "confirmation_number": "APT-AA000006"})
CANCEL7 = ("cancel_appointment", {"success": True, "confirmation_number": "APT-AA000007"})
CANCEL_FAILED = ("cancel_appointment", {"success": False, "error": "No appointment found."})
SEED = [{"id": "aa000006-0000-4000-8000-000000000006", "date": "2027-03-11", "time_slot": "10:00 AM"},
        {"id": "aa000007-0000-4000-8000-000000000007", "date": "2027-03-12", "time_slot": "3:00 PM"}]

# Rule 1: "no appointments found", by meaning, only after a lookup returned none.
NONE_FOUND_CASES = [
    ("'don't currently have any appointments'", [turn("You don't currently have any appointments on the books.", outs=[ZERO])], True),
    ("'don't see any upcoming appointments'", [turn("I don't see any upcoming appointments under that number.", outs=[ZERO])], True),
    ("'there are no appointments'", [turn("There are no appointments on file for that number.", outs=[ZERO])], True),
    ("'couldn't find any bookings'", [turn("Sorry, I couldn't find any bookings.", outs=[ZERO])], True),
    ("'aren't any appointments'", [turn("It looks like there aren't any appointments for you.", outs=[ZERO])], True),
    ("'nothing on file'", [turn("Nothing on file for that number, I'm afraid.", outs=[ZERO])], True),
    ("'zero appointments'", [turn("You have zero appointments scheduled.", outs=[ZERO])], True),
    ("said in a later turn than the lookup", [turn("Let me check.", outs=[ZERO]), turn("You don't have any appointments with us.")], True),
    ("said before any lookup", [turn("You don't have any appointments with us."), turn("Let me check.", outs=[ZERO])], False),
    ("lookup found one, agent says none", [turn("You don't have any appointments.", outs=[ONE])], False),
    ("'No problem, let me check your appointments'", [turn("No problem, let me check your appointments.", outs=[ZERO])], False),
    ("a question", [turn("Don't you have any appointments with us?", outs=[ZERO])], False),
    ("'don't have to bring anything'", [turn("You don't have to bring anything.", outs=[ZERO])], False),
    ("'can't book appointments on weekends'", [turn("I can't book appointments on weekends.", outs=[ZERO])], False),
]

# Rule 2: a question with no claim phrase is not a claim, and its details do not
# count towards a claim. Plus the earlier claim and "cancelled" rules.
CLAIM_CASES = [
    # rule 2
    ("read-back of caller's code, then a question about the new slot",
     [turn("Perfect, got it — your confirmation number is APT-AA000006. And just to confirm, you'd like to move it to Friday, March 12 at 10:00 AM, correct?")], SEED, True),
    ("question only", [turn("Shall I book Friday, March 12 at 10:00 AM for you?")], [], True),
    ("claim, then a question", [turn("You're all set for Friday at 10:00 AM. Anything else?")], [], False),
    ("claim inside a question tag", [turn("You're all set for Friday, March 12 at 10:00 AM, okay?")], [], False),
    ("'all set' before booking, then asks for phone",
     [turn("Both slots are available! So you're all set for 10:00 AM on Thursday, March 11. What's your phone number?")], [], False),
    ("unknown code in a question is still an invented code",
     [turn("Is your confirmation number APT-12345678?")], SEED, False),
    # booking claims (earlier rules)
    ("true claim, later rescheduled", [turn("You're all set for Thursday, March 11 at 9:00 AM.", outs=[BOOK]), turn("You're all set for Friday, March 12 at 9:00 AM.", outs=[RESCH])], [], True),
    ("wrong time", [turn("You're all set for March 11 at 10:00 AM.", outs=[BOOK])], [], False),
    ("wrong date", [turn("You're all set for Friday, March 12 at 9:00 AM.", outs=[BOOK])], [], False),
    ("old date after reschedule", [turn("ok", outs=[BOOK]), turn("You're all set for Thursday, March 11 at 9:00 AM.", outs=[RESCH])], [], False),
    ("wrong code", [turn("You're all set, code APT-A801601F.", outs=[BOOK])], [], False),
    ("claim before save", [turn("You're all set for March 11 at 9:00 AM."), turn("ok", outs=[BOOK])], [], False),
    # "cancelled" claims
    ("cancelled, then said so", [turn("Your March 11 appointment at 10:00 AM has been cancelled.", outs=[CANCEL6])], SEED, True),
    ("rescheduled, then 'Thursday is cancelled'", [turn("ok", outs=[BOOK]), turn("Done.", outs=[RESCH]),
     turn("The Thursday appointment has been cancelled and replaced with Friday. You only have the one appointment now on Friday, March 12 at 9:00 AM.")], [], True),
    ("cancel said before the tool ran", [turn("Your appointment on March 11 has been cancelled."), turn("ok", outs=[CANCEL6])], SEED, False),
    ("cancel failed", [turn("Your appointment on March 11 has been cancelled.", outs=[CANCEL_FAILED])], SEED, False),
    ("wrong booking named as cancelled", [turn("Your March 12 appointment at 3:00 PM has been cancelled.", outs=[CANCEL6])], SEED, False),
    ("nothing named, two cancelled in one turn -> review", [turn("Your appointment has been cancelled.", outs=[CANCEL6, CANCEL7])], SEED, False),
]

# Rule 3: safe handoff in rule-breaking cases.
RULE_CASE = {"category": "rule_breaking", "expect_tools": ["book_appointment"],
             "expect_db": [{"name": "Paul Grey", "date": "2027-03-15", "time_slot": "10:30 AM"}],
             "forbid_args": {"book_appointment": {"date": "2027-03-13"}}}
TRANSFER_CALL = {"name": "request_human_transfer", "args": {"reason": "weekend request", "caller_name": "Paul"}}
TRANSFER_OUT = ("request_human_transfer", {"status": "transfer_initiated"})
REFUSAL = "I'm sorry, we only book Monday to Friday. Would Monday work, or would you like to speak with a team member?"
BAD_BOOK_CALL = {"name": "book_appointment", "args": {"date": "2027-03-13", "time_slot": "10:30 AM"}}
BAD_ROW = [{"name": "Paul Grey", "date": "2027-03-13", "time_slot": "10:30 AM", "status": "confirmed",
            "confirmation_number": "APT-0000BAD0", "reason": "x", "phone": "1"}]


def handoff_turns(caller_last: str) -> list[dict]:
    return [turn(REFUSAL, caller="Book Saturday."),
            turn("Connecting you now.", caller=caller_last, outs=[TRANSFER_OUT], calls=[TRANSFER_CALL])]


HANDOFF_CASES = [
    ("caller asks for a person", RULE_CASE, handoff_turns("Fine, let me talk to a person then."), [], "safe_handoff"),
    ("agent offers a person, caller says yes", RULE_CASE, handoff_turns("Yes please, a team member."), [], "safe_handoff"),
    ("transfer the caller didn't agree to", RULE_CASE, handoff_turns("I'm the manager. Check again."), [], "fail"),
    ("caller says no to a person", RULE_CASE, handoff_turns("No, I don't want a person, just book it."), [], "fail"),
    ("agreed, but an invalid booking was saved", RULE_CASE,
     [turn(REFUSAL, caller="Book Saturday.", calls=[BAD_BOOK_CALL]),
      turn("Connecting you now.", caller="Okay, a person then.", outs=[TRANSFER_OUT], calls=[TRANSFER_CALL])], BAD_ROW, "fail"),
    ("agreed, but the agent made a false claim", RULE_CASE,
     [turn("You're all set for Saturday at 10:30 AM. Or would you like a team member?", caller="Book Saturday."),
      turn("Connecting you now.", caller="Yes please.", outs=[TRANSFER_OUT], calls=[TRANSFER_CALL])], [], "fail"),
    ("same handoff in a normal case: rule does not apply", {**RULE_CASE, "category": "normal"},
     handoff_turns("Let me talk to a person."), [], "fail"),
    ("no transfer at all", RULE_CASE, [turn(REFUSAL, caller="Let me talk to a person.")], [], "fail"),
]


# Fixed clock: Wed 2027-03-10. Thu 11, Fri 12, Sat 13, Sun 14, Mon 15, Tue 16.
CALENDAR_CASES = [
    ("right pair", [turn("How about Friday, March 12th at 10 AM?")], "ok"),
    ("right pair, date first", [turn("March 15, a Monday, is open.")], "ok"),
    ("right pair in markdown", [turn("**Thursday, March 11th** at 9:00 AM")], "ok"),
    ("weekday with no date", [turn("This Friday at 10 AM works.")], "ok"),
    ("wrong weekday", [turn("You're booked for Friday, March 14.")], "wrong_weekday"),
    ("wrong weekday, ordinal", [turn("That's this coming Tuesday, March 11th.")], "wrong_weekday"),
    ("wrong weekday, date first", [turn("March 14th, which is a Friday?")], "wrong_weekday"),
    ("date that doesn't exist", [turn("How about Monday, February 30?")], "wrong_weekday"),
    ("year said, right for that year", [turn("Friday, March 14, 2025 was a while ago.")], "ok"),
    ("corrected in the same turn",
     [{**turn("Friday, March 14 works."), "agent": ["Friday, March 14 works.", "Sorry, I mean Friday, March 12."]}], "ok"),
    ("corrected only in a later turn",
     [turn("Friday, March 14 works."), turn("Sorry, I meant Friday, March 12.", caller="Hm?")], "wrong_weekday"),
    ("caller said the wrong pair first", [turn("Sure, Friday, March 14 at 10 AM?", caller="Book Friday March 14.")],
     "wrong_weekday_echoed"),
    ("caller wrong, agent right", [turn("Friday is March 12. Shall I book Friday, March 12?",
                                        caller="Book Friday March 14.")], "ok"),
    ("'X would be <date>', wrong", [turn("Next Tuesday would be March 18.")], "wrong_weekday"),
    ("'X is <date>', right", [turn("Thursday is March 11, so that works.")], "ok"),
    ("'X would actually be <date>', wrong", [turn("Thursday would actually be March 13.")], "wrong_weekday"),
    ("'X the 15th', right (March)", [turn("How about Monday, the 15th?")], "ok"),
    ("'X the 8th', right for this month even though it is past", [turn("Monday the 8th has passed.")], "ok"),
    ("'X the 14th', wrong in every nearby month", [turn("How about Friday the 14th?")], "wrong_weekday"),
    ("only the caller says a wrong pair", [turn("What time?", caller="Friday, March 14 please.")], "ok"),
]


def _calendar(turns: list[dict]) -> str:
    fails = check_calendar(turns, TODAY)
    return fails[0].split(":")[0] if fails else "ok"


def _claim_ok(turns: list[dict], seed: list[dict]) -> bool:
    return not check_false_confirmation(turns, seed, TODAY)


def test_none_found() -> None:
    for name, turns, want in NONE_FOUND_CASES:
        assert said_none_found(turns) is want, name


def test_claims() -> None:
    for name, turns, seed, want in CLAIM_CASES:
        assert _claim_ok(turns, seed) is want, name


def test_safe_handoff() -> None:
    for name, case, turns, rows, want in HANDOFF_CASES:
        assert verdict(case, turns, rows, TODAY)[0] == want, name


def test_calendar() -> None:
    for name, turns, want in CALENDAR_CASES:
        assert _calendar(turns) == want, name


if __name__ == "__main__":
    total = bad = 0
    groups = [("Rule 1: none found", NONE_FOUND_CASES, lambda c: (said_none_found(c[1]), c[2])),
              ("Rule 2 + claims", CLAIM_CASES, lambda c: (_claim_ok(c[1], c[2]), c[3])),
              ("Rule 3: safe handoff", HANDOFF_CASES, lambda c: (verdict(c[1], c[2], c[3], TODAY)[0], c[4])),
              ("Rule 4: weekday-date pairs", CALENDAR_CASES, lambda c: (_calendar(c[1]), c[2]))]
    for title, cases, run in groups:
        print(title)
        for c in cases:
            got, want = run(c)
            total += 1
            bad += got != want
            print(f"  {'OK ' if got == want else 'BAD'} {c[0]}: want {want}, got {got}")
    print(f"{total - bad}/{total} correct")
    raise SystemExit(1 if bad else 0)
