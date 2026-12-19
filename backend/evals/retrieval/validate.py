"""Validate questions.yaml against the ingested corpus (strategy=section, read-only).

    cd backend && PYTHONPATH=. .venv/bin/python -m evals.retrieval.validate [--strategy NAME]

Errors (exit 1):
- schema problems (ids, enums, evidence on unanswerable questions, missing kinds, splits,
  evidence_mode: every multi_doc question must be `all`, and `all` needs >= 2 groups);
- an evidence group satisfied by no searchable chunk (active doc, not quarantined);
- a group satisfied ONLY by inactive or partner-lab-brochure chunks;
- a `conflict` question whose group is satisfied by a brochure chunk;
- a generated question whose lexical overlap with its best relevant chunk exceeds 0.6, checked
  for the reference strategy (`section`, which the questions were written and capped against)
  only: bigger chunks hold more of a question's words, so for other strategies the overlap is
  reported, not capped;
- for a non-reference strategy, a group no chunk satisfies that is not even satisfied by a whole
  document's text: the label depends on formatting and must be made format-neutral.
Split report (slice 3): a group is SPLIT by a strategy when some active clinic document contains
all its strings in its normalised text but no chunk of that document does. It is a real miss for
that strategy, not a label error; counts and the list are logged.
Warnings: groups matching many chunks, splits differing from split.py, fewer than 20 held-out
(external or human) questions. The overlap cap applies to generated questions only; held-out
questions are labelled verbatim and their overlap is reported, not capped.
"""
import argparse
import asyncio
import logging
import statistics
import sys
from collections import Counter

from evals.retrieval import split as split_mod
from evals.retrieval.corpus_db import BROCHURE_PATH, ChunkRow, database_name, load_chunks
from evals.retrieval.labels import (
    HELD_OUT_SOURCES, Question, from_raw, group_satisfied, load_raw, normalise, overlap, schema_errors,
)

logger = logging.getLogger(__name__)

OVERLAP_CAP = 0.6
LOOSE_GROUP_CHUNKS = 4  # a group matching this many searchable chunks is probably too loose
MIN_HELD_OUT = 20
SOURCE_ORDER = ("generated", "external", "human")
REFERENCE_STRATEGY = "section"


def load_doc_texts(source_paths: set[str]) -> dict[str, str]:
    """Normalised running text (lowercased, whitespace collapsed) of each named corpus document,
    read from the corpus folder with the same normalisation every strategy chunks from."""
    from knowledge.ingest import corpus_root
    from knowledge.loaders import list_corpus_files, load_document, relative_source_path
    from knowledge.normalise import normalise_document, plain_text

    root = corpus_root()
    out = {}
    for path in list_corpus_files(root):
        rel = relative_source_path(path, root)
        if rel in source_paths:
            out[rel] = normalise(plain_text(normalise_document(load_document(path, root))).text)
    return out


def split_groups(questions: list[Question], chunks: list[ChunkRow],
                 doc_texts: dict[str, str]) -> list[tuple[str, list[str], list[str]]]:
    """(question id, group, docs) for every evidence group this strategy splits: the docs listed
    contain the whole group in their text, but none of their chunks satisfies it."""
    by_doc: dict[str, list[ChunkRow]] = {}
    for c in chunks:
        if c.searchable and c.source_path != BROCHURE_PATH:
            by_doc.setdefault(c.source_path, []).append(c)
    out = []
    for q in questions:
        for group in q.evidence:
            docs = [d for d, text in sorted(doc_texts.items())
                    if d in by_doc and group_satisfied(group, text)
                    and not any(group_satisfied(group, c.text_norm) for c in by_doc[d])]
            if docs:
                out.append((q.id, group, docs))
    return out


def check_evidence(questions: list[Question], chunks: list[ChunkRow], strategy: str = REFERENCE_STRATEGY,
                   doc_texts: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """Errors and warnings from matching every evidence group against the chunks."""
    errors: list[str] = []
    warnings: list[str] = []
    for q in questions:
        for group in q.evidence:
            matched = [c for c in chunks if group_satisfied(group, c.text_norm)]
            searchable = [c for c in matched if c.searchable]
            clinic = [c for c in searchable if c.source_path != BROCHURE_PATH]
            brochure = [c for c in searchable if c.source_path == BROCHURE_PATH]
            inactive = [c for c in matched if not c.doc_active]
            where = f"{q.id} group {group}"
            in_docs = [d for d, t in (doc_texts or {}).items() if group_satisfied(group, t)]
            if not searchable and strategy != REFERENCE_STRATEGY and in_docs:
                warnings.append(f"{where}: split by {strategy} (whole group only in the text of {in_docs})")
            elif not searchable:
                extra = f" (only in inactive: {sorted({c.source_path for c in inactive})})" if inactive else ""
                kind = "" if strategy == REFERENCE_STRATEGY else " and no document text does (format-dependent label)"
                errors.append(f"{where}: no searchable chunk satisfies it{extra}{kind}")
            elif not clinic:
                errors.append(f"{where}: satisfied only by the partner-lab brochure")
            if "conflict" in q.tags and brochure:
                errors.append(f"{where}: conflict question, but a brochure chunk satisfies the group")
            elif brochure:
                warnings.append(f"{where}: also satisfied by a brochure chunk")
            if inactive and searchable:
                warnings.append(f"{where}: also satisfied by inactive {sorted({c.source_path for c in inactive})} (not counted)")
            if len(searchable) >= LOOSE_GROUP_CHUNKS:
                warnings.append(f"{where}: matches {len(searchable)} chunks (too loose?)")
    return errors, warnings


def best_overlap(q: Question, chunks: list[ChunkRow]) -> float:
    """Highest overlap between the question and any searchable chunk relevant to it."""
    relevant = [c for c in chunks if c.searchable and any(group_satisfied(g, c.text_norm) for g in q.evidence)]
    return max((overlap(q.question, c.text) for c in relevant), default=0.0)


def _distribution(values: list[float]) -> str:
    """One-line summary: n, quartiles, max and a 0.1-wide histogram."""
    if not values:
        return "n=0"
    qs = statistics.quantiles(values, n=4) if len(values) > 1 else [values[0]] * 3
    buckets = Counter(min(int(v * 10), 9) for v in values)
    hist = " ".join(f"{b / 10:.1f}-{(b + 1) / 10:.1f}:{buckets.get(b, 0)}" for b in range(10))
    return (f"n={len(values)} mean={statistics.mean(values):.2f} p25={qs[0]:.2f} median={qs[1]:.2f} "
            f"p75={qs[2]:.2f} max={max(values):.2f} | {hist}")


def log_counts(questions: list[Question]) -> None:
    """Counts per split x category x answerable, and unanswerable kinds per split."""
    cats = sorted({q.category for q in questions})
    logger.info("\nCounts (answerable / unanswerable):")
    logger.info("  %-10s %12s %12s %12s", "category", "dev", "test", "total")
    for cat in cats + ["ALL"]:
        row = []
        for split in ("dev", "test", None):
            sel = [q for q in questions if (cat == "ALL" or q.category == cat) and (split is None or q.split == split)]
            row.append(f"{sum(q.answerable for q in sel)}/{sum(not q.answerable for q in sel)}")
        logger.info("  %-10s %12s %12s %12s", cat, *row)
    logger.info("\nUnanswerable kinds:")
    for kind in sorted({q.unanswerable_kind for q in questions if q.unanswerable_kind}):
        d = sum(1 for q in questions if q.unanswerable_kind == kind and q.split == "dev")
        t = sum(1 for q in questions if q.unanswerable_kind == kind and q.split == "test")
        logger.info("  %-15s dev=%d test=%d", kind, d, t)
    logger.info("\nSources: %s", dict(Counter((q.source, q.split) for q in questions)))
    logger.info("Tags: %s", dict(Counter(t for q in questions for t in q.tags)))
    logger.info("evidence_mode all: %s", dict(Counter(q.split for q in questions if q.evidence_mode == "all")))


async def run(strategy: str) -> int:
    """Run every check, log the report, and return the exit code."""
    raw = load_raw()
    errors = schema_errors(raw)
    if errors:
        for e in errors:
            logger.error("ERROR %s", e)
        logger.error("%d schema error(s); fix them before the corpus checks.", len(errors))
        return 1
    questions = from_raw(raw)
    warnings: list[str] = []

    expected = split_mod.expected_splits(raw)
    moved = [q.id for q in questions if expected[q.id] != q.split]
    if moved:
        warnings.append(f"{len(moved)} split(s) differ from a fresh split.py assignment "
                        f"(fine if labels changed after assignment): {moved}")
    n_held_out = sum(q.source in HELD_OUT_SOURCES for q in questions)
    if n_held_out < MIN_HELD_OUT:
        warnings.append(f"{n_held_out} held-out questions (need >= {MIN_HELD_OUT} for a test run)")

    chunks = await load_chunks(strategy)
    if not any(c.searchable for c in chunks):
        logger.error("ERROR no searchable chunks for strategy %r in database %s", strategy, database_name())
        return 1
    answerable = [q for q in questions if q.answerable]
    doc_texts = load_doc_texts({c.source_path for c in chunks if c.searchable and c.source_path != BROCHURE_PATH})
    ev_errors, ev_warnings = check_evidence(answerable, chunks, strategy, doc_texts)
    errors += ev_errors
    warnings += ev_warnings

    logger.info("Database %s, strategy %s: %d chunks (%d searchable)", database_name(), strategy,
                len(chunks), sum(c.searchable for c in chunks))
    log_counts(questions)

    overlaps = {q.id: best_overlap(q, chunks) for q in questions if q.answerable}
    by_source = {s: [overlaps[q.id] for q in questions if q.answerable and q.source == s]
                 for s in SOURCE_ORDER}
    logger.info("\nLexical overlap with best relevant chunk (content tokens, stopwords removed, stemmed):")
    for source, values in by_source.items():
        logger.info("  %-9s %s", source, _distribution(values))
    over = sorted((v, qid) for qid, v in overlaps.items()
                  if v > OVERLAP_CAP and next(q for q in questions if q.id == qid).source == "generated")
    for v, qid in over:
        if strategy == REFERENCE_STRATEGY:
            errors.append(f"{qid}: overlap {v:.2f} > {OVERLAP_CAP} (rewrite the question and log it)")
    if over and strategy != REFERENCE_STRATEGY:
        logger.info("  over the %.1f cap with %s chunks (reported, not capped): %s", OVERLAP_CAP, strategy,
                    ", ".join(f"{qid}={v:.2f}" for v, qid in over))

    splits = split_groups(answerable, chunks, doc_texts)
    n_groups = sum(len(q.evidence) for q in answerable)
    unsatisfiable = sum(1 for q in answerable for g in q.evidence
                        if not any(c.searchable and group_satisfied(g, c.text_norm) for c in chunks))
    logger.info("\nSplit report (%s): %d of %d evidence groups split in >=1 document "
                "(dev %d, test %d); %d unsatisfiable by every chunk",
                strategy, len(splits), n_groups,
                sum(1 for qid, _, _ in splits if next(q for q in questions if q.id == qid).split == "dev"),
                sum(1 for qid, _, _ in splits if next(q for q in questions if q.id == qid).split == "test"),
                unsatisfiable)
    for qid, group, docs in splits:
        logger.info("  split %s %s in %s", qid, group, docs)
    top = sorted(((v, qid) for qid, v in overlaps.items()), reverse=True)[:5]
    logger.info("  highest: %s", ", ".join(f"{qid}={v:.2f}" for v, qid in top))

    for w in warnings:
        logger.warning("WARN  %s", w)
    for e in errors:
        logger.error("ERROR %s", e)
    logger.info("\n%d error(s), %d warning(s)", len(errors), len(warnings))
    return 1 if errors else 0


def main() -> None:
    """Parse args, validate, and exit non-zero on any error."""
    parser = argparse.ArgumentParser(description="Validate the retrieval question set.")
    parser.add_argument("--strategy", default=REFERENCE_STRATEGY)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    from database.session import engine

    async def _go() -> int:
        """Validate, then dispose the engine."""
        try:
            return await run(args.strategy)
        finally:
            await engine.dispose()

    sys.exit(asyncio.run(_go()))


if __name__ == "__main__":
    main()
