"""Find the numbers in spoken-style text: digits and number words, with what kind of number each is.

Used by the answer graders (number grounding, correctness). Pure, no I/O.

A `Mention` is one number as said: its kind (money, clock, duration, percent, digits, count, day,
bare), its unit for durations, and its possible *readings*. A reading is a tuple of values that
must all be found elsewhere for the mention to count as present. Most mentions have one reading
with one value; spoken clock times and number pairs are ambiguous and get several:
- "eight thirty a.m." -> clock (8, 30)
- "fourteen twenty Alder Avenue" -> (1420,) or (14, 20)
- "five five five, oh one four two" -> digits "5550142"

What counts:
- digits always (`$160`, `8:30 a.m.`, `555-0142`, `15%`, `911`, `24th`);
- number words with a unit or a cue (`one hundred sixty dollars`, `fifteen minutes`, `eight
  a.m.`, `two to three business days`, `under eighteen`), and bare number words of two or more
  (`three family physicians`). A bare "one" or "zero" is not counted in an answer ("one of our
  doctors", "one moment"); `bare_ones=True` (used for passages) keeps them.
- "half an hour" = 30 minutes; "noon" = 12:00 p.m.; "midnight" = 12:00 a.m. "a day" / "an hour"
  are not numbers (documented limit).
- ordinals only as days of a month ("December twenty-fourth", "the 24th of December").
"""
import re
from dataclasses import dataclass, field

ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine".split())}
TEENS = {w: 10 + i for i, w in enumerate(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split())
        if w != "_"}
SCALES = {"hundred": 100, "thousand": 1000}
ORDINALS = {w: i + 1 for i, w in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
    "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split())}
ORDINALS["thirtieth"] = 30
MONTHS = ("january|february|march|april|may|june|july|august|september|october|november|december"
          "|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec")

_NUMWORD = r"(?:" + "|".join(sorted([*ONES, *TEENS, *TENS, *SCALES, "oh"], key=len, reverse=True)) + r")"
# A run of number words: "one hundred and sixty", "twenty-four", "five five five, oh one four two".
# "a hundred" is allowed at the start. Commas/dots only between single digits (phone numbers) are
# handled by splitting the run into groups later.
WORD_RUN = re.compile(
    r"(?<![\w-])(?:a\s+(?=hundred|thousand))?" + _NUMWORD
    + r"(?:(?:\s*,\s*|\s+and\s+|[\s-]+)" + _NUMWORD + r")*(?!\w)", re.IGNORECASE)

UNITS = {
    "minute": "minute", "minutes": "minute", "min": "minute", "mins": "minute",
    "hour": "hour", "hours": "hour", "hr": "hour", "hrs": "hour",
    "day": "day", "days": "day", "week": "week", "weeks": "week",
    "month": "month", "months": "month", "year": "year", "years": "year",
}
COUNT_NOUNS = (r"sessions?|visits?|appointments?|doctors?|physicians?|clinicians?|locations?|sites?"
               r"|doses?|shots?|tests?|forms?|times?|people|patients?|plans?|options?|cards?|steps?"
               r"|business days?")
_SUFFIX_CLOCK = re.compile(
    r"\s*(?:([ap])\.?\s?m\b\.?|o'?clock\b|in the (morning)|in the (afternoon|evening))", re.IGNORECASE)
_SUFFIX_MONEY = re.compile(r"\s*(?:dollars?|bucks)\b", re.IGNORECASE)
_SUFFIX_CENTS = re.compile(r"\s*cents?\b", re.IGNORECASE)
_SUFFIX_PERCENT = re.compile(r"\s*(?:%|percent\b|per\s+cent\b)", re.IGNORECASE)
_SUFFIX_UNIT = re.compile(r"(?:\s+|-)(?:business\s+|working\s+|calendar\s+)?(" + "|".join(UNITS) + r")\b",
                          re.IGNORECASE)
_SUFFIX_COUNT = re.compile(r"\s+(?:\w+\s+)?(?:" + COUNT_NOUNS + r")\b", re.IGNORECASE)
_PREFIX_CUE = re.compile(r"(?:under|over|aged?|older than|younger than|at least|up to|within|press|pressing"
                         r"|option|extension|number|dial|call|suite|room)\s+$", re.IGNORECASE)
_MONTH_BEFORE = re.compile(r"(?:" + MONTHS + r")\.?\s+(?:the\s+)?$", re.IGNORECASE)
_RANGE_JOIN = re.compile(r"^\s*(?:to|or|-|–|—|through|thru|until|till|and)\s*$", re.IGNORECASE)

# Digit patterns, in priority order (earlier ones claim their span first).
PHONE_D = re.compile(r"(?<!\d)(?:\(\d{3}\)\s?|\d{3}[-.\s])?\d{3}[-.]\d{4}(?!\d)")
CLOCK_D = re.compile(r"(?<![\d:$])(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s?m\b\.?", re.IGNORECASE)
CLOCK_COLON_D = re.compile(r"(?<![\d:$])(\d{1,2}):(\d{2})(?![\d:])")
MONEY_D = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
ORDINAL_D = re.compile(r"(?<![\d.])(\d{1,2})(?:st|nd|rd|th)\b", re.IGNORECASE)
NUM_D = re.compile(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)(?![\d])")
SPECIAL = re.compile(r"\b(?:(half (?:an )?hour)|(noon|midday)|(midnight)|half past ("
                     + "|".join([*ONES, *TEENS]) + r"))\b", re.IGNORECASE)


@dataclass
class Mention:
    """One number as said in the text."""

    text: str
    start: int
    end: int
    kind: str  # money | clock | duration | percent | digits | count | day | bare
    readings: list[tuple[float, ...]]
    unit: str | None = None  # duration unit (minute, hour, day, week, month, year)
    ampm: str | None = None  # clock: "a" | "p" | None (unknown)
    digits: str | None = None  # kind digits: the digit string
    words: bool = False  # said in words (not digits)
    tags: set[str] = field(default_factory=set)

    @property
    def value(self) -> float:
        """The first reading's first value (convenience for tests)."""
        return self.readings[0][0]


def _num(text: str) -> float:
    """'1,600' -> 1600.0."""
    return float(text.replace(",", ""))


def _word_type(tok: str) -> str:
    """ones | zero | teens | tens | hundred | thousand."""
    if tok in ("zero", "oh"):
        return "zero"
    if tok in ONES:
        return "ones"
    if tok in TEENS:
        return "teens"
    if tok in TENS:
        return "tens"
    return tok


# state -> {word type: next state}; a word type missing from the map starts a new number.
_NEXT = {
    "start": {"ones": "O", "zero": "Z", "teens": "T", "tens": "X", "hundred": "H", "thousand": "K"},
    "Z": {},
    "O": {"hundred": "H", "thousand": "K"},
    "T": {"hundred": "H", "thousand": "K"},
    "X": {"ones": "XO", "thousand": "K"},
    "XO": {"hundred": "H", "thousand": "K"},
    "H": {"ones": "HO", "teens": "HO", "tens": "HX", "thousand": "K"},
    "HX": {"ones": "HO", "thousand": "K"},
    "HO": {"thousand": "K"},
    "K": {"ones": "KO", "teens": "KT", "tens": "KX"},
    "KO": {"hundred": "KH"},
    "KT": {},
    "KX": {"ones": "KT"},
    "KH": {"ones": "KT", "teens": "KT", "tens": "KX2"},
    "KX2": {"ones": "KT"},
}


def _word_groups(run: str) -> list[tuple[str, list[str]]]:
    """Split a run of number words into numbers: [(separator before it, [words])].

    "one hundred and sixty" -> one number; "five five five" -> three; "twenty twenty-seven" ->
    two ("twenty", "twenty seven"); "eight thirty" -> two; "two and three" -> two.
    """
    groups: list[tuple[str, list[str]]] = []
    cur: list[str] = []
    state, sep, pending = "start", "", " "
    for tok in re.findall(r"[a-z]+|,", run.lower()):
        if tok == ",":
            pending = ","
            continue
        if tok == "a":  # only before hundred/thousand at the start of a number (WORD_RUN)
            if cur:
                groups.append((sep, cur))
                cur, state, sep = [], "start", pending
            cur.append(tok)
            continue
        if tok == "and":
            if state in ("H", "K", "KH"):
                cur.append(tok)
            else:
                pending = "and"
            continue
        wtype = _word_type(tok)
        nxt = _NEXT[state].get(wtype) if pending != "," and not (cur and cur[-1] == "and" and wtype in
                                                                   ("hundred", "thousand")) else None
        if state == "start" or (cur == ["a"] and wtype in ("hundred", "thousand")):
            nxt = _NEXT["start"][wtype]
        if nxt is None:
            while cur and cur[-1] == "and":
                cur.pop()
            groups.append((sep, cur))
            cur, sep = [], pending
            nxt = _NEXT["start"][wtype]
        cur.append(tok)
        state, pending = nxt, " "
    while cur and cur[-1] == "and":
        cur.pop()
    if cur:
        groups.append((sep, cur))
    return groups


def words_value(words: list[str]) -> float:
    """['one', 'hundred', 'sixty'] -> 160; ['a', 'hundred'] -> 100; ['oh'] -> 0."""
    total, current = 0, 0
    for w in words:
        if w in ("a", "and"):
            continue
        if w == "oh":
            current += 0
        elif w in ONES:
            current += ONES[w]
        elif w in TEENS:
            current += TEENS[w]
        elif w in TENS:
            current += TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w == "thousand":
            total += (current or 1) * 1000
            current = 0
    return float(total + current)


def _is_single_digit(words: list[str]) -> bool:
    """True for one digit word ('five', 'oh', 'zero')."""
    return len(words) == 1 and (words[0] in ONES or words[0] == "oh")


def _context_after(text: str, end: int) -> tuple[str, re.Match | None]:
    """What follows a number: (kind, match) for clock suffix, money, cents, percent, unit, count."""
    for kind, rx in (("clock", _SUFFIX_CLOCK), ("money", _SUFFIX_MONEY), ("cents", _SUFFIX_CENTS),
                     ("percent", _SUFFIX_PERCENT), ("duration", _SUFFIX_UNIT), ("count", _SUFFIX_COUNT)):
        m = rx.match(text, end)
        if m:
            return kind, m
    return "", None


def _ampm(m: re.Match) -> str | None:
    """'a' / 'p' from a clock-suffix match, or None for "o'clock"."""
    if m.group(1):
        return m.group(1).lower()
    if m.group(2):
        return "a"
    if m.group(3):
        return "p"
    return None


def _overlaps(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    """True if [start, end) overlaps a claimed span."""
    return any(start < e and s < end for s, e in spans)


def find_numbers(text: str, *, bare_ones: bool = False) -> list[Mention]:
    """Every number in text, in order of position (see the module docstring)."""
    out: list[Mention] = []
    spans: list[tuple[int, int]] = []

    def claim(m: Mention) -> None:
        out.append(m)
        spans.append((m.start, m.end))

    for m in SPECIAL.finditer(text):
        if m.group(1):
            claim(Mention(m.group(0), m.start(), m.end(), "duration", [(30.0,)], unit="minute", words=True))
        elif m.group(2):
            claim(Mention(m.group(0), m.start(), m.end(), "clock", [(12.0, 0.0)], ampm="p", words=True))
        elif m.group(3):
            claim(Mention(m.group(0), m.start(), m.end(), "clock", [(12.0, 0.0)], ampm="a", words=True))
        else:
            hour = float({**ONES, **TEENS}[m.group(4).lower()])
            claim(Mention(m.group(0), m.start(), m.end(), "clock", [(hour, 30.0)], words=True))
    for m in PHONE_D.finditer(text):
        if not _overlaps(spans, m.start(), m.end()):
            digits = re.sub(r"\D", "", m.group(0))
            claim(Mention(m.group(0), m.start(), m.end(), "digits", [(float(digits),)], digits=digits))
    for m in CLOCK_D.finditer(text):
        if not _overlaps(spans, m.start(), m.end()):
            claim(Mention(m.group(0), m.start(), m.end(), "clock",
                          [(float(m.group(1)), float(m.group(2) or 0))], ampm=m.group(3).lower()))
    for m in CLOCK_COLON_D.finditer(text):
        if not _overlaps(spans, m.start(), m.end()):
            claim(Mention(m.group(0), m.start(), m.end(), "clock", [(float(m.group(1)), float(m.group(2)))]))
    for m in MONEY_D.finditer(text):
        if not _overlaps(spans, m.start(), m.end()):
            claim(Mention(m.group(0), m.start(), m.end(), "money", [(_num(m.group(1)),)]))
    for m in ORDINAL_D.finditer(text):
        if not _overlaps(spans, m.start(), m.end()):
            claim(Mention(m.group(0), m.start(), m.end(), "day", [(float(m.group(1)),)]))
    for m in NUM_D.finditer(text):
        if _overlaps(spans, m.start(), m.end()):
            continue
        kind, ctx = _context_after(text, m.end())
        value = _num(m.group(1))
        mention = Mention(m.group(0), m.start(), m.end(), "bare", [(value,)])
        _apply_context(mention, kind, ctx, text)
        claim(mention)
    # Ordinal day words right after a month name: "December twenty-fourth".
    for m in re.finditer(r"(?:(" + "|".join(TENS) + r")[\s-])?(" + "|".join(ORDINALS) + r")\b", text, re.IGNORECASE):
        if _overlaps(spans, m.start(), m.end()) or not _MONTH_BEFORE.search(text[: m.start()]):
            continue
        value = ORDINALS[m.group(2).lower()] + (TENS[m.group(1).lower()] if m.group(1) else 0)
        claim(Mention(m.group(0), m.start(), m.end(), "day", [(float(value),)], words=True))
    for m in WORD_RUN.finditer(text):
        if _overlaps(spans, m.start(), m.end()):
            continue
        for mention in _word_mentions(text, m):
            claim(mention)
    out.sort(key=lambda x: x.start)
    _ranges(out, text)
    _cents(out, text)
    if not bare_ones:  # "one of our doctors", "zero": not a quantity unless a unit or range makes it one
        out = [m for m in out if not (m.words and m.kind == "bare" and len(m.readings) == 1 and m.value <= 1)]
    return out


def _apply_context(mention: Mention, kind: str, ctx: re.Match | None, text: str) -> None:
    """Set a mention's kind from what follows it (and a cue before it), extending its text."""
    if kind == "clock":
        values = mention.readings[0]
        mention.kind, mention.ampm = "clock", _ampm(ctx)
        mention.readings = [(values[0], 0.0)] if len(values) == 1 else [values]
    elif kind == "money":
        mention.kind = "money"
    elif kind == "cents":
        mention.kind = "money"
        mention.readings = [(r[0] / 100,) for r in mention.readings]
        mention.tags.add("cents")
    elif kind == "percent":
        mention.kind = "percent"
    elif kind == "duration":
        mention.kind, mention.unit = "duration", UNITS[ctx.group(1).lower()]
    elif kind == "count":
        mention.kind = "count"
    elif _PREFIX_CUE.search(text[: mention.start]):
        mention.kind = "count"
    elif _MONTH_BEFORE.search(text[: mention.start]):
        mention.kind = "day"
    if ctx is not None and kind:
        mention.end = ctx.end()
        mention.text = text[mention.start: mention.end]


def _word_mentions(text: str, m: re.Match) -> list[Mention]:
    """Mentions from one run of number words."""
    run = m.group(0)
    groups = _word_groups(run)
    kind, ctx = _context_after(text, m.end())
    # A phone number or code read digit by digit: three or more single digits.
    if len(groups) >= 3 and all(_is_single_digit(g) for _, g in groups):
        digits = "".join(str(int(words_value(g))) for _, g in groups)
        return [Mention(run, m.start(), m.end(), "digits", [(float(digits),)], digits=digits, words=True)]
    values = [words_value(g) for _, g in groups]
    if len(groups) == 2 and groups[1][0] != ",":
        h, mm = values
        if kind == "clock" and h <= 12 and 0 <= mm < 60:
            mention = Mention(run, m.start(), m.end(), "clock", [(h, mm)], words=True)
            _apply_context(mention, kind, ctx, text)
            mention.readings = [(h, mm)]
            return [mention]
        if 1 <= h <= 99 and 10 <= mm <= 99 and groups[1][0] != "and":
            # "fourteen twenty" (1420), "twenty twenty-seven" (2027), "eight thirty" (8:30), "one sixty"
            mention = Mention(run, m.start(), m.end(), "bare", [(h * 100 + mm,), (h, mm)], words=True)
            _apply_context(mention, kind, ctx, text)
            if mention.kind == "clock":
                mention.readings = [(h, mm)]
            return [mention]
    mentions: list[Mention] = []
    # Each group is its own number; context applies to the last one.
    pos = m.start()
    for i, (_, words) in enumerate(groups):
        first = re.search(r"\b" + words[0] + r"\b", text[pos: m.end()], re.IGNORECASE)
        start = pos + (first.start() if first else 0)
        last_word = words[-1]
        last = list(re.finditer(r"\b" + last_word + r"\b", text[start: m.end()], re.IGNORECASE))
        end = start + (last[0].end() if last else len(words[0]))
        value = words_value(words)
        mention = Mention(text[start:end], start, end, "bare", [(value,)], words=True)
        if i == len(groups) - 1:
            _apply_context(mention, kind, ctx, text)
        elif _PREFIX_CUE.search(text[:start]):
            mention.kind = "count"
        pos = end
        mentions.append(mention)
    return mentions


def _ranges(mentions: list[Mention], text: str) -> None:
    """'two to three business days', '8 to 12 hours', 'seven thirty to eleven a.m.': the first number
    of a range takes the second's kind and unit (a clock's a.m./p.m. is not copied)."""
    for a, b in zip(mentions, mentions[1:]):
        if a.kind in ("bare", "count") and b.kind in ("duration", "money", "percent", "clock", "count") \
                and _RANGE_JOIN.match(text[a.end: b.start]):
            a.kind, a.unit = b.kind, b.unit
            if b.kind == "clock":
                a.readings = [r if len(r) == 2 else (r[0], 0.0) for r in a.readings]
                a.readings = [r for r in a.readings if r[0] <= 12 and r[1] < 60] or [(a.value, 0.0)]


def _cents(mentions: list[Mention], text: str) -> None:
    """'twelve dollars and fifty cents' -> one money mention, 12.5."""
    for a, b in zip(mentions, mentions[1:]):
        if a.kind == "money" and "cents" in b.tags and re.match(r"^\s*and\s*$", text[a.end: b.start]):
            a.readings = [(a.value + b.value,)]
            a.end, a.text = b.end, text[a.start: b.end]
            b.tags.add("merged")
    mentions[:] = [m for m in mentions if "merged" not in m.tags]


def digit_blobs(text: str) -> list[str]:
    """Digit strings of every digit run in text, separators removed ('555-0142' -> '5550142')."""
    return [re.sub(r"\D", "", m.group(0)) for m in re.finditer(r"\d[\d\s().-]*\d|\d", text)]
