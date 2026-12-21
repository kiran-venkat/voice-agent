"""Slice 7 full-context baseline arm (planner decision 2) without a model: the payload, paired
differences and the two-arm comparison."""
import json
import uuid

import pytest

from evals.answers.full_context import full_context_result
from evals.answers.run_answers import compare_arms
from evals.answers.stats import paired_diff
from knowledge.answer import PASSED_INSTRUCTION, LookupChunk, tool_payload, wrap_passage


def _chunk(i: int, path: str, authority: str = "clinic") -> LookupChunk:
    return LookupChunk(uuid.uuid4(), i, None, path, path.upper(), f"H{i}", f"{path.upper()} > H{i}: text {i}", authority)


def test_full_context_payload_is_the_rag_format_with_every_chunk() -> None:
    """Same JSON shape, wrapping and instruction as the RAG payload; every chunk; gate open."""
    chunks = [_chunk(1, "a.md"), _chunk(2, "a.md"), _chunk(3, "brochure.pdf", "third_party")]
    payload = json.loads(tool_payload(full_context_result("q", chunks)))
    assert payload == {"gate_passed": True, "passages": [wrap_passage(c) for c in chunks],
                       "instruction": PASSED_INSTRUCTION}
    assert 'authority="third_party"' in payload["passages"][2]


def test_paired_diff() -> None:
    """Hand-computed: a 7/10, b 5/10, 3 a-only, 1 b-only, diff 0.2 inside its CI."""
    a = [True] * 7 + [False] * 3
    b = [True] * 4 + [False] * 3 + [True] + [False] * 2
    d = paired_diff(a, b)
    assert (d["a"], d["b"], d["diff"], d["discordant"]) == (0.7, 0.5, 0.2, [3, 1])
    assert d["ci"][0] <= 0.2 <= d["ci"][1]
    assert paired_diff([True], [False])["ci"] is None
    with pytest.raises(ValueError):
        paired_diff([True], [])


def test_compare_arms_pairs_by_question() -> None:
    """Correctness over answerable, refusal over unanswerable; mismatched questions are an error."""
    def row(qid, answerable, cls, correct=False, toks=100, ms=10.0):
        return {"id": qid, "answerable": answerable,
                "gen": {"tokens": {"prompt": toks, "eval": 5}, "gen_wall_ms": ms},
                "grades": {"refusal": {"class": cls}, "case_rules": {},
                           "correctness": {"correct": correct} if answerable else None}}
    rag = [row("a", True, "answered", True), row("b", True, "refused"), row("c", False, "refused")]
    full = [row("a", True, "answered", True, 12000, 30.0), row("b", True, "answered", True, 12000, 30.0),
            row("c", False, "answered", toks=12000, ms=30.0)]
    c = compare_arms(rag, full)
    assert c["correctness"]["diff"] == -0.5 and c["false_refusal"]["diff"] == 0.5
    assert c["correct_refusal_end_to_end"]["diff"] == 1.0
    assert c["cost"]["full_context"]["prompt_tokens_mean"] == 12000 and c["cost"]["rag"]["gen_ms_p50"] == 10.0
    with pytest.raises(ValueError):
        compare_arms(rag, full[::-1])
