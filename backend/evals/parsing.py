"""Pull confirmation codes, dates, times and digits out of spoken-style text."""
import calendar
import re
from datetime import date, timedelta

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
WEEKDAYS = {d.lower(): i for i, d in enumerate(calendar.day_name)}
NUMBER_WORDS = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
                "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}

# "APT-6FEA922D", "A-P-T dash 6-F-E-A-9-2-2-D", "**A — P — T — dash — 7 — 1 ...**"
CODE_RE = re.compile(r"\bA\W*P\W*T\W*(?:DASH\W*)?((?:[0-9A-F]\W*){8})")
TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s?m\b", re.IGNORECASE)
MONTH_DAY_RE = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b",
                          re.IGNORECASE)
ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
WEEKDAY_RE = re.compile(r"\b(" + "|".join(WEEKDAYS) + r")\b", re.IGNORECASE)


def codes_in(text: str) -> set[str]:
    """8-character code parts (upper case, no 'APT-'), however they were spelled out."""
    return {re.sub(r"\W", "", m) for m in CODE_RE.findall(text.upper())}


def norm_time(text: str) -> str | None:
    """First time in text as 'H:MM AM', or None. '9 AM' and '9:00 am' -> '9:00 AM'."""
    found = times_in(text)
    return min(found) if found else None


def times_in(text: str) -> set[str]:
    """All times with AM/PM in text, as 'H:MM AM'."""
    return {f"{int(h)}:{m or '00'} {ap.upper()}M" for h, m, ap in TIME_RE.findall(text)}


def dates_in(text: str, today: date) -> set[str]:
    """ISO dates mentioned: '2027-03-11', 'March 11', or (if neither) a weekday name.

    A bare weekday means its next occurrence 1-7 days after today.
    """
    found = set()
    for y, m, d in ISO_RE.findall(text):
        found.add(_safe_date(int(y), int(m), int(d)))
    for month, day in MONTH_DAY_RE.findall(text):
        found.add(_safe_date(today.year, MONTHS[month.lower()], int(day)))
    if not found:
        for name in WEEKDAY_RE.findall(text):
            ahead = (WEEKDAYS[name.lower()] - today.weekday() - 1) % 7 + 1
            found.add((today + timedelta(days=ahead)).isoformat())
    return found - {None}


def _safe_date(year: int, month: int, day: int) -> str | None:
    """ISO string, or None for impossible dates like February 30."""
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def spoken_digits(text: str) -> str:
    """All digits in text, with number words ('five', 'oh') turned into digits."""
    pattern = r"\b(" + "|".join(NUMBER_WORDS) + r")\b"
    text = re.sub(pattern, lambda m: NUMBER_WORDS[m.group(1).lower()], text, flags=re.IGNORECASE)
    return re.sub(r"\D", "", text)
