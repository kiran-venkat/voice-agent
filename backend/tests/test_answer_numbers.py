"""The spoken-number parser behind the answer graders (RAG slice 7). Pure, no LLM, no DB."""
import pytest

from evals.answers.numbers import find_numbers, words_value


def simple(text: str, **kw) -> list[tuple]:
    """(kind, first reading, unit or digits or ampm) per mention."""
    out = []
    for m in find_numbers(text, **kw):
        extra = m.unit or m.digits or m.ampm
        out.append((m.kind, m.readings[0], extra))
    return out


CASES = [
    # money, digits and words
    ("A first physio visit is $160.", [("money", (160.0,), None)]),
    ("It's $1,600 in total.", [("money", (1600.0,), None)]),
    ("That one is $12.50.", [("money", (12.5,), None)]),
    ("A first physio visit is one hundred sixty dollars.", [("money", (160.0,), None)]),
    ("It's a hundred and forty dollars for returning patients.", [("money", (140.0,), None)]),
    ("The follow-up is ninety-five dollars.", [("money", (95.0,), None)]),
    ("About 160 bucks.", [("money", (160.0,), None)]),
    ("It's twelve dollars and fifty cents.", [("money", (12.5,), None)]),
    ("Only fifty cents.", [("money", (0.5,), None)]),
    ("fifteen hundred dollars", [("money", (1500.0,), None)]),
    # clock times
    ("The lab opens at eight a.m.", [("clock", (8.0, 0.0), "a")]),
    ("We open at 8:30 AM.", [("clock", (8.0, 30.0), "a")]),
    ("from seven thirty a.m. to eleven a.m.", [("clock", (7.0, 30.0), "a"), ("clock", (11.0, 0.0), "a")]),
    ("8am-5pm", [("clock", (8.0, 0.0), "a"), ("clock", (5.0, 0.0), "p")]),
    ("We close at 1:00 p.m.", [("clock", (1.0, 0.0), "p")]),
    ("open until noon", [("clock", (12.0, 0.0), "p")]),
    ("seven in the morning", [("clock", (7.0, 0.0), "a")]),
    ("at eight o'clock", [("clock", (8.0, 0.0), None)]),
    ("half past nine", [("clock", (9.0, 30.0), None)]),
    ("eight to five p.m.", [("clock", (8.0, 0.0), None), ("clock", (5.0, 0.0), "p")]),
    # durations and ranges
    ("Results take two to three business days.", [("duration", (2.0,), "day"), ("duration", (3.0,), "day")]),
    ("Please stay for fifteen minutes after your shot.", [("duration", (15.0,), "minute")]),
    ("Fast for 8 to 12 hours.", [("duration", (8.0,), "hour"), ("duration", (12.0,), "hour")]),
    ("You need at least 24 hours' notice.", [("duration", (24.0,), "hour")]),
    ("a 24-hour notice period", [("duration", (24.0,), "hour")]),
    ("every one to two weeks", [("duration", (1.0,), "week"), ("duration", (2.0,), "week")]),
    ("about half an hour", [("duration", (30.0,), "minute")]),
    ("within 10 business days", [("duration", (10.0,), "day")]),
    ("one business day", [("duration", (1.0,), "day")]),
    # percent
    ("You get a 15% discount.", [("percent", (15.0,), None)]),
    ("fifteen percent off", [("percent", (15.0,), None)]),
    # phone numbers, digit by digit
    ("Call 555-0199.", [("digits", (5550199.0,), "5550199")]),
    ("(555) 201-0142", [("digits", (5552010142.0,), "5552010142")]),
    ("Call five five five, oh one four two.", [("digits", (5550142.0,), "5550142")]),
    ("call nine one one", [("digits", (911.0,), "911")]),
    # addresses, years, counts, days
    ("We're at fourteen twenty Alder Avenue.", [("bare", (1420.0,), None)]),
    ("at 88 Wharf Road", [("bare", (88.0,), None)]),
    ("It's at eighty-eight Wharf Road.", [("bare", (88.0,), None)]),
    ("the twenty twenty-seven fee schedule", [("bare", (2027.0,), None)]),
    ("We have three family physicians.", [("count", (3.0,), None)]),
    ("Northwind covers up to twelve sessions a year.", [("count", (12.0,), None)]),
    ("We don't vaccinate anyone under eighteen.", [("count", (18.0,), None)]),
    ("Press two for prescriptions.", [("count", (2.0,), None)]),
    ("On December twenty-fourth we close early.", [("day", (24.0,), None)]),
    ("We close early on December 24th.", [("day", (24.0,), None)]),
    # not numbers
    ("One of our doctors can help, one moment.", []),
    ("Your first visit is an assessment.", []),
    ("Is there anything else I can help with?", []),
]


@pytest.mark.parametrize("text,expected", CASES, ids=[c[0][:40] for c in CASES])
def test_find_numbers(text: str, expected: list[tuple]) -> None:
    """Each phrase yields exactly the expected mentions, in order."""
    assert simple(text) == expected


def test_ambiguous_word_pairs_keep_both_readings() -> None:
    """'eight thirty' (no suffix) may be 8:30 or 830; 'one sixty' may be 160 or 1 and 60."""
    (m,) = find_numbers("it's eight thirty")
    assert (830.0,) in m.readings and (8.0, 30.0) in m.readings
    (m,) = find_numbers("it's one sixty dollars")
    assert m.kind == "money" and (160.0,) in m.readings


def test_bare_ones_kept_for_passages() -> None:
    """Passages are parsed with bare_ones=True so a lone 'one' can ground an answer's '1'."""
    assert simple("we have one here") == []
    assert simple("we have one here", bare_ones=True) == [("bare", (1.0,), None)]
    assert simple("one location") == [("count", (1.0,), None)]  # a count noun makes it a quantity


@pytest.mark.parametrize("words,value", [
    (["one", "hundred", "sixty"], 160), (["a", "hundred"], 100), (["twenty", "four"], 24),
    (["two", "thousand", "and", "twenty", "seven"], 2027), (["fifteen", "hundred"], 1500), (["oh"], 0),
])
def test_words_value(words: list[str], value: int) -> None:
    """Number words compose as spoken English."""
    assert words_value(words) == value
