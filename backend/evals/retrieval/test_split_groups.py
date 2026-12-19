"""Unit tests for the validator's split report (pure; no database)."""
import uuid

from evals.retrieval.corpus_db import ChunkRow
from evals.retrieval.labels import Question, normalise
from evals.retrieval.validate import check_evidence, split_groups


def row(source: str, text: str, active: bool = True) -> ChunkRow:
    """A chunk row with the given text."""
    return ChunkRow(uuid.uuid4(), source, 0, "", text, normalise(text), active, False, "m")


def q(groups: list[list[str]]) -> Question:
    """An answerable dev question with these evidence groups."""
    return Question(id="q001", question="?", source="generated", split="dev", category="pricing",
                    answerable=True, evidence=groups)


DOC = {"fees.md": normalise("Physiotherapy initial assessment. New patient: $160.")}


def test_group_cut_across_chunks_is_split() -> None:
    """Both strings in the document, never together in one of its chunks: split."""
    chunks = [row("fees.md", "Physiotherapy initial assessment."), row("fees.md", "New patient: $160.")]
    assert split_groups([q([["Physiotherapy initial assessment", "$160"]])], chunks, DOC) == [
        ("q001", ["Physiotherapy initial assessment", "$160"], ["fees.md"])]


def test_group_kept_whole_is_not_split() -> None:
    """One chunk holds the whole group: not split; a group absent from the doc is not split."""
    chunks = [row("fees.md", "Physiotherapy initial assessment. New patient: $160.")]
    assert split_groups([q([["assessment", "$160"], ["MRI"]])], chunks, DOC) == []


def test_split_is_a_warning_for_other_strategies_and_format_is_an_error() -> None:
    """Non-reference strategy: a split group warns; a group in no doc text at all is an error."""
    chunks = [row("fees.md", "Physiotherapy initial assessment."), row("fees.md", "New patient: $160.")]
    errors, warnings = check_evidence([q([["assessment", "$160"]])], chunks, "fixed", DOC)
    assert not errors and any("split by fixed" in w for w in warnings)
    errors, _ = check_evidence([q([["Fees > Physio", "$160"]])], chunks, "fixed", DOC)
    assert errors and "format-dependent" in errors[0]
    errors, _ = check_evidence([q([["assessment", "$160"]])], chunks, "section", DOC)
    assert errors and "format-dependent" not in errors[0]
