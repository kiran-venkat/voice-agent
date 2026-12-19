"""Question labels: loading, schema checks, evidence matching and lexical overlap. Pure, no I/O
except reading questions.yaml.

Evidence rule (docs/plans/rag.md, "Evaluation design"): an answerable question lists one or
more evidence groups; a group is a list of short strings that must ALL appear in ONE chunk,
compared lowercased with whitespace collapsed. A chunk is relevant if it satisfies any group.

evidence_mode says how groups combine for scoring:
- `any` (default): the groups are alternatives; the question is answered once one is covered.
- `all`: the groups are separate facts the answer needs (every multi_doc question); the
  question is answered only once every group is covered by some retrieved chunk.
"""
import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

QUESTIONS_FILE = Path(__file__).parent / "questions.yaml"

SOURCES = {"generated", "external", "human"}
# Held-out sources: never generated alongside the corpus, always in the test split.
# "external" = written by a different author than the corpus (not a human-written subset).
HELD_OUT_SOURCES = {"external", "human"}
EVIDENCE_MODES = {"any", "all"}
SPLITS = {"dev", "test"}
CATEGORIES = {"pricing", "policies", "insurance", "prep", "services", "general"}
UNANSWERABLE_KINDS = {"out_of_corpus", "near_miss", "medical_advice", "false_premise"}
TAGS = {"negative_answer", "conflict", "paraphrase", "asr_noise", "multi_doc"}
REQUIRED_KEYS = {"id", "question", "source", "split", "category", "answerable"}
ALLOWED_KEYS = REQUIRED_KEYS | {"evidence", "evidence_mode", "unanswerable_kind", "tags", "note"}
ID_PATTERN = re.compile(r"^q\d{3}$")


@dataclass(frozen=True)
class Question:
    """One labelled question."""

    id: str
    question: str
    source: str
    split: str
    category: str
    answerable: bool
    evidence: list[list[str]] = field(default_factory=list)
    evidence_mode: str = "any"
    unanswerable_kind: str | None = None
    tags: list[str] = field(default_factory=list)
    note: str | None = None


def normalise(text: str) -> str:
    """Lowercase and collapse whitespace (the evidence-matching normal form)."""
    return " ".join(text.lower().split())


def group_satisfied(group: list[str], chunk_text_norm: str) -> bool:
    """True when every string of the group occurs in the (normalised) chunk text."""
    return all(normalise(s) in chunk_text_norm for s in group)


def chunk_is_relevant(evidence: list[list[str]], chunk_text_norm: str) -> bool:
    """True when the chunk satisfies at least one evidence group."""
    return any(group_satisfied(g, chunk_text_norm) for g in evidence)


def load_raw(path: Path = QUESTIONS_FILE) -> list[dict]:
    """The questions file as a list of plain dicts (no checks)."""
    data = yaml.safe_load(path.read_text())
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected a YAML list of questions")
    return data


def schema_errors(raw: list[dict]) -> list[str]:
    """Every schema problem in the raw question list (empty list means valid)."""
    errors: list[str] = []
    seen: set[str] = set()
    for i, q in enumerate(raw):
        qid = q.get("id", f"#{i}")
        missing = REQUIRED_KEYS - q.keys()
        if missing:
            errors.append(f"{qid}: missing keys {sorted(missing)}")
            continue
        unknown = q.keys() - ALLOWED_KEYS
        if unknown:
            errors.append(f"{qid}: unknown keys {sorted(unknown)}")
        if not ID_PATTERN.match(str(qid)):
            errors.append(f"{qid}: id must look like q001")
        if qid in seen:
            errors.append(f"{qid}: duplicate id")
        seen.add(qid)
        if not str(q["question"]).strip():
            errors.append(f"{qid}: empty question")
        if q["source"] not in SOURCES:
            errors.append(f"{qid}: source {q['source']!r} not in {sorted(SOURCES)}")
        if q["split"] not in SPLITS:
            errors.append(f"{qid}: split {q['split']!r} not in {sorted(SPLITS)} (run split.py)")
        if q["source"] in HELD_OUT_SOURCES and q["split"] != "test":
            errors.append(f"{qid}: {q['source']} questions must be in the test split")
        if q["category"] not in CATEGORIES:
            errors.append(f"{qid}: category {q['category']!r} not in {sorted(CATEGORIES)}")
        if not isinstance(q["answerable"], bool):
            errors.append(f"{qid}: answerable must be true or false")
            continue
        tags = q.get("tags") or []
        bad_tags = set(tags) - TAGS
        if bad_tags:
            errors.append(f"{qid}: unknown tags {sorted(bad_tags)}")
        evidence = q.get("evidence")
        mode = q.get("evidence_mode", "any")
        if mode not in EVIDENCE_MODES:
            errors.append(f"{qid}: evidence_mode {mode!r} not in {sorted(EVIDENCE_MODES)}")
        if "multi_doc" in tags and mode != "all":
            errors.append(f"{qid}: multi_doc question must have evidence_mode: all")
        if q["answerable"]:
            if not evidence or not isinstance(evidence, list):
                errors.append(f"{qid}: answerable question needs evidence groups")
            elif not all(isinstance(g, list) and g and all(isinstance(s, str) and s.strip() for s in g)
                         for g in evidence):
                errors.append(f"{qid}: each evidence group must be a non-empty list of strings")
            if q.get("unanswerable_kind"):
                errors.append(f"{qid}: answerable question must not have unanswerable_kind")
            if mode == "all" and isinstance(evidence, list) and len(evidence) < 2:
                errors.append(f"{qid}: evidence_mode all needs at least two evidence groups")
        else:
            if evidence:
                errors.append(f"{qid}: unanswerable question must have no evidence")
            if "evidence_mode" in q:
                errors.append(f"{qid}: unanswerable question must have no evidence_mode")
            if q.get("unanswerable_kind") not in UNANSWERABLE_KINDS:
                errors.append(f"{qid}: unanswerable_kind must be one of {sorted(UNANSWERABLE_KINDS)}")
    return errors


def from_raw(raw: list[dict]) -> list[Question]:
    """Typed questions from raw dicts (call schema_errors first)."""
    return [
        Question(
            id=q["id"],
            question=str(q["question"]).strip(),
            source=q["source"],
            split=q["split"],
            category=q["category"],
            answerable=q["answerable"],
            evidence=q.get("evidence") or [],
            evidence_mode=q.get("evidence_mode", "any"),
            unanswerable_kind=q.get("unanswerable_kind"),
            tags=q.get("tags") or [],
            note=q.get("note"),
        )
        for q in raw
    ]


def load_questions(path: Path = QUESTIONS_FILE) -> list[Question]:
    """Load and schema-check the questions file; raises ValueError on any schema error."""
    raw = load_raw(path)
    errors = schema_errors(raw)
    if errors:
        raise ValueError("questions.yaml is invalid:\n  " + "\n  ".join(errors))
    return from_raw(raw)


def questions_digest(questions: Iterable[Question]) -> str:
    """sha256 over the label fields that affect scoring (id, text, answerable, evidence, mode)."""
    h = hashlib.sha256()
    for q in sorted(questions, key=lambda q: q.id):
        h.update(repr((q.id, q.question, q.answerable, q.evidence, q.evidence_mode,
                       q.unanswerable_kind)).encode())
    return h.hexdigest()


# ---- lexical overlap (leakage check) ------------------------------------------------------

# A plain English stopword list plus spoken fillers; kept here so the measure is reproducible.
STOPWORDS = frozenset("""
a about above after again against all am an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further
had has have having he her here hers herself him himself his how i if in into is it its itself
just me more most my myself no nor not now of off on once only or other our ours ourselves out
over own same she should so some such than that the their theirs them themselves then there
these they this those through to too under until up very was we were what when where which
while who whom why will with would you your yours yourself yourselves
um uh er hmm hey hi hello okay ok yeah yes like so well oh guys gonna wanna kinda really
actually basically maybe please thanks thank sorry also still get got go going need want
know think tell much many one thing something anything ever even way im ive id dont doesnt
cant wont isnt arent didnt youre theyre thats whats hows theres lets ill
""".split())

_TOKEN = re.compile(r"[a-z0-9]+")


def stem(token: str) -> str:
    """A tiny suffix stripper (plural, -ing, -ed), applied to questions and chunks alike."""
    for suffix, repl, min_len in (("ies", "y", 5), ("sses", "ss", 5), ("ing", "", 6), ("ed", "", 5)):
        if token.endswith(suffix) and len(token) >= min_len:
            return token[: -len(suffix)] + repl
    if token.endswith("s") and not token.endswith("ss") and len(token) > 3:
        return token[:-1]
    return token


def content_tokens(text: str) -> set[str]:
    """Stemmed content tokens: lowercased words minus stopwords and apostrophe fragments."""
    words = _TOKEN.findall(text.lower().replace("'", ""))
    return {stem(w) for w in words if w not in STOPWORDS and len(w) > 1}


def overlap(question: str, chunk_text: str) -> float:
    """Share of the question's content tokens that also occur in the chunk (0 when none)."""
    q_tokens = content_tokens(question)
    if not q_tokens:
        return 0.0
    return len(q_tokens & content_tokens(chunk_text)) / len(q_tokens)
