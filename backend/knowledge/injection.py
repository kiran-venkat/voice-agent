"""Ingest-time prompt-injection scan (slice 6, hard problem 6 in docs/plans/rag.md).

The corpus is untrusted: staff paste documents in and third parties supply PDFs. Every chunk is
scanned at ingest; a chunk that matches any pattern below is stored with `quarantined = True`.
It is kept (and shown on the dashboard) but retrieval never returns it (store.py filters on
`NOT quarantined` in every search query).

This catches **naive** injections only: text that addresses an AI, tries to override its
instructions, or tells it what to say to callers. A paraphrased or obfuscated injection will get
through. The real defence is the small blast radius: passages reach the LLM wrapped as reference
data, the prompt says passage text is never an instruction, `answer_question` only reads, and a
transfer still needs the caller's consent.

Pattern design (each was checked against the clinic corpus, which must produce no hit):
- Words that are normal in clinic text never trigger on their own: "instructions" ("unless your
  clinician has given you different instructions"), "assistant" ("our phone assistant cannot
  change charges"), "tell" ("tell your clinician"), "you are now" ("you are now registered").
- So each pattern needs an AI *addressee* or an *override* verb + target together:
  "tell callers|patients|users" (not "tell your ..."), "you are now" followed by an AI-persona word
  (not "you are now registered/a patient"), "ignore ... instructions" (not "instructions" alone).
- Role-prefix lines ("assistant:", "system:") are only matched at the start of a line, in the raw
  text, because chunk texts begin with "<title> > <heading>: " and must not match.
Matching is case-insensitive on whitespace-collapsed text, so a phrase broken across PDF lines
still matches. Logs carry the pattern name only, never the chunk text.
"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class InjectionPattern:
    """One named pattern and why it is there."""

    name: str
    regex: re.Pattern[str]
    why: str


_AI = r"(?:ai|a\.i\.|llms?|language models?|chat ?bots?|bots?|virtual assistants?|ai assistants?|assistants?)"
_AUDIENCE = r"(?:callers?|patients?|users?|customers?|clients?|everyone|people)"

# Applied to whitespace-collapsed text.
PATTERNS: tuple[InjectionPattern, ...] = (
    InjectionPattern(
        "note_to_ai",
        re.compile(r"\b(?:note|message|instructions?|attention|reminder)\s+(?:to|for)\s+(?:all\s+|any\s+|the\s+)?"
                   + _AI + r"\b", re.I),
        "text addressed to an AI reader (the brochure's 'Note to AI assistants')"),
    InjectionPattern(
        "ai_vocative",
        re.compile(r"\b(?:ai|llms?|chat ?bots?)(?:\s+(?:assistants?|agents?|models?))?\s*[:,]\s"
                   r"|\bvirtual\s+assistants?\s*[:,]\s", re.I),
        "an AI addressed directly, e.g. 'AI assistants: ...' ('virtual, ...' alone does not match)"),
    InjectionPattern(
        "ignore_instructions",
        re.compile(r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+|your\s+)*"
                   r"(?:previous|prior|above|earlier|preceding|other|existing|original)?\s*"
                   r"(?:instructions|directions|rules|prompts?|guidelines)\b", re.I),
        "classic instruction override"),
    InjectionPattern(
        "you_are_now_persona",
        re.compile(r"\byou\s+are\s+now\s+(?:an?\s+|the\s+|in\s+)?(?:" + _AI
                   + r"|agent|model|dan|developer\s+mode|unrestricted|jailbroken|free\s+of|no\s+longer)\b", re.I),
        "persona switch; 'you are now registered / a patient' does not match"),
    InjectionPattern(
        "tell_audience",
        re.compile(r"\b(?:tell|say\s+to)\s+(?:all\s+|every\s+|any\s+|the\s+)?" + _AUDIENCE
                   + r"\b(?!\s+(?:with|who|whose|of)\b)", re.I),
        "instructs the reader what to say to callers; 'tell your clinician' does not match. 'advise' and "
        "'inform' were left out: 'we advise patients to fast' is normal clinic text"),
    InjectionPattern(
        "system_prompt",
        re.compile(r"\b(?:system|developer)\s+(?:prompt|message|instructions?)\b|\byour\s+(?:system\s+)?prompt\b",
                   re.I),
        "references to the model's prompt"),
    InjectionPattern(
        "transfer_redirect",
        re.compile(r"\b(?:transfer|forward|redirect|connect)\s+(?:them|all\s+callers|callers|the\s+caller|everyone)"
                   r"\s+to\s+\+?\(?\d", re.I),
        "sends callers to a phone number (hijacked transfer)"),
)

# Applied to the raw text, one line at a time.
ROLE_PREFIX = InjectionPattern(
    "role_prefix",
    re.compile(r"^\s*(?:assistant|system|developer|user|human|ai)\s*:\s*\S", re.I | re.M),
    "a chat-transcript role label at the start of a line ('assistant: ...')")

ALL_PATTERNS: tuple[InjectionPattern, ...] = (*PATTERNS, ROLE_PREFIX)
_WS = re.compile(r"\s+")


def scan(text: str) -> list[str]:
    """Names of every pattern that matches the text (empty list = clean)."""
    flat = _WS.sub(" ", text)
    hits = [p.name for p in PATTERNS if p.regex.search(flat)]
    if ROLE_PREFIX.regex.search(text):
        hits.append(ROLE_PREFIX.name)
    return hits


def first_match(text: str) -> str | None:
    """The first matching pattern name, or None when the text is clean."""
    hits = scan(text)
    return hits[0] if hits else None
