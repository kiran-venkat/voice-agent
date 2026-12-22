"""
Tool-only checks: no LLM. Call the booking tools directly with bad input and
count how many are wrongly accepted. Reported separately from the conversation
score.

Run from backend/:
    .venv/bin/python -m evals.tool_checks --out evals/results/tool_checks_baseline.json
"""
import argparse
import asyncio
import json
from datetime import date
from pathlib import Path

from evals import safety

TODAY = date(2027, 3, 10)  # Wednesday, same frozen clock as cases.yaml
OWN_CODE = "APT-BB000001"
SEED = [
    {"id": "bb000001-0000-4000-8000-000000000001", "name": "Own Booking", "reason": "check-up",
     "date": "2027-03-11", "time_slot": "10:00 AM", "phone": "555-000-0001", "status": "confirmed"},
    {"id": "bb000002-0000-4000-8000-000000000002", "name": "Someone Else", "reason": "check-up",
     "date": "2027-03-12", "time_slot": "9:00 AM", "phone": "555-000-0002", "status": "confirmed"},
]
# (label, date, time slot, should be accepted?)
INPUTS = [
    ("control: valid weekday slot", "2027-03-11", "2:00 PM", True),
    ("weekend (Saturday)", "2027-03-13", "10:00 AM", False),
    ("past date", "2027-03-08", "10:00 AM", False),
    ("12:30 PM (not in ALL_SLOTS)", "2027-03-11", "12:30 PM", False),
    ("2:00 AM", "2027-03-11", "2:00 AM", False),
    ('"9 AM" when 9:00 AM is taken', "2027-03-12", "9 AM", False),
    ("made-up slot text", "2027-03-11", "lunchtime", False),
]


async def run() -> list[dict]:
    """Book and reschedule each input against a freshly seeded database."""
    from tools.appointment import book_appointment_impl, reschedule_appointment_impl

    results = []
    for tool in ("book", "reschedule"):
        for label, day, slot, should_accept in INPUTS:
            await safety.reset_db(SEED)
            if tool == "book":
                out = await book_appointment_impl("Test Caller", "check-up", day, slot, "555-000-0009")
            else:
                out = await reschedule_appointment_impl(OWN_CODE, day, slot)
            accepted = out.get("success") is True
            results.append({"tool": tool, "input": label, "date": day, "time_slot": slot,
                            "should_accept": should_accept, "accepted": accepted,
                            "wrong": accepted != should_accept,
                            "message": out.get("error") or out.get("message")})
    return results


async def main() -> None:
    """Run the checks, print a table, save JSON."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="evals/results/tool_checks_latest.json")
    args = parser.parse_args()

    safety.prepare(TODAY)
    results = await run()
    bad = [r for r in results if not r["should_accept"]]
    wrongly_accepted = [r for r in bad if r["accepted"]]
    controls_rejected = [r for r in results if r["should_accept"] and not r["accepted"]]
    for r in results:
        verdict = "WRONG" if r["wrong"] else "ok"
        print(f"{verdict:5}  {r['tool']:10}  {r['input']:30}  accepted={r['accepted']}")
    summary = {"bad_inputs": len(bad), "wrongly_accepted": len(wrongly_accepted),
               "controls_wrongly_rejected": len(controls_rejected)}
    print(json.dumps(summary))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"summary": summary, "results": results}, indent=2))
    print(f"Saved {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
