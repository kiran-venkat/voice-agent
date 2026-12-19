"""Assign dev/test splits in questions.yaml: stratified by (category, answerable), 40% dev, fixed seed.

    cd backend && PYTHONPATH=. .venv/bin/python -m evals.retrieval.split

Only questions with `split: TBD` are assigned; existing assignments are frozen, so a later
label fix never moves a question you have already looked at from dev into test. Held-out
questions (source external or human) always go to test. The dev set is frozen at
DEV_FROZEN_THROUGH (the questions tau and the dev baseline were tuned on): generated questions
with a later id also go to test, so adding questions never changes dev. Each stratum has its own seeded shuffle, so adding questions
to one stratum does not reshuffle the others. `expected_splits()` is reused by the validator
to report any assignment that differs from what this script would produce.
"""
import logging
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

from evals.retrieval.labels import HELD_OUT_SOURCES, QUESTIONS_FILE, load_raw

logger = logging.getLogger(__name__)

SEED = 20261219
DEV_SHARE = 0.4
UNASSIGNED = "TBD"
DEV_FROZEN_THROUGH = "q180"  # last id of the original stratified pool (slice 2 dev baseline)


def _dev_count(n: int) -> int:
    """Dev questions for a stratum of n (round half up)."""
    return int(DEV_SHARE * n + 0.5)


def expected_splits(raw: list[dict], frozen: dict[str, str] | None = None) -> dict[str, str]:
    """The split for every question: held-out and post-freeze ids to test, frozen ones kept, the
    rest filled per stratum toward 40% dev."""
    frozen = {k: v for k, v in (frozen or {}).items() if v in ("dev", "test")}
    out: dict[str, str] = {}
    strata: dict[tuple[str, bool], list[str]] = defaultdict(list)
    for q in raw:
        if q["source"] in HELD_OUT_SOURCES or q["id"] > DEV_FROZEN_THROUGH:
            out[q["id"]] = "test"
        else:
            strata[(q["category"], bool(q["answerable"]))].append(q["id"])
    for (category, answerable), ids in sorted(strata.items()):
        ids = sorted(ids)
        rng = random.Random(f"{SEED}:{category}:{answerable}")
        rng.shuffle(ids)
        dev_needed = _dev_count(len(ids)) - sum(1 for i in ids if frozen.get(i) == "dev")
        for qid in ids:
            if qid in frozen:
                out[qid] = frozen[qid]
            elif dev_needed > 0:
                out[qid] = "dev"
                dev_needed -= 1
            else:
                out[qid] = "test"
    return out


def assign(path: Path = QUESTIONS_FILE) -> dict[str, int]:
    """Fill every `split: TBD` line in the file in place; returns counts of what was assigned."""
    raw = load_raw(path)
    frozen = {q["id"]: q["split"] for q in raw if q.get("split") != UNASSIGNED}
    splits = expected_splits(raw, frozen)
    lines = path.read_text().splitlines(keepends=True)
    current_id: str | None = None
    counts = {"dev": 0, "test": 0}
    for i, line in enumerate(lines):
        m = re.match(r"^- id: (q\d{3})\s*$", line)
        if m:
            current_id = m.group(1)
            continue
        if current_id and re.match(rf"^\s+split: {UNASSIGNED}\s*$", line):
            value = splits[current_id]
            lines[i] = line.replace(UNASSIGNED, value)
            counts[value] += 1
    path.write_text("".join(lines))
    return counts


def main() -> None:
    """Assign the unassigned splits and log the counts."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    counts = assign()
    logger.info("assigned: %d dev, %d test (seed %d, dev share %.0f%%)",
                counts["dev"], counts["test"], SEED, DEV_SHARE * 100)
    if not any(counts.values()):
        logger.info("nothing to assign (no 'split: TBD' lines)")
    sys.exit(0)


if __name__ == "__main__":
    main()
