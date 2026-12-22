"""load_dev_tau refuses a dev file whose config differs (slice 5: rerank N, model, candidates)."""
import json
from pathlib import Path

import pytest

from evals.retrieval.run_retrieval import load_dev_tau

BASE = {"mode": "rerank", "index": "exact", "k": 10, "strategy": "section_min", "embedding_model": "m",
        "corpus_fingerprint": "c", "chunks_fingerprint": "h", "lexical_query": None, "topic_filter": "none",
        "k_rrf": None, "candidates": "vec", "rerank_n": 10, "reranker": "minilm",
        "n": {"questions": 133}}  # question counts live under "n"; they must not take part in the check


def write_dev(tmp_path: Path, **overrides: object) -> Path:
    """A minimal dev results file with the given meta overrides."""
    meta = {**BASE, "n": {"questions": 73}, "split": "dev", "questions_digest": "d", **overrides}
    p = tmp_path / "dev.json"
    p.write_text(json.dumps({"meta": meta, "threshold": {"tau": -5.0, "tau_fr10": -9.0}}))
    return p


def test_matching_dev_file_gives_both_taus(tmp_path: Path) -> None:
    """Same config (question counts differ, as dev and test always do): both taus come back."""
    assert load_dev_tau(write_dev(tmp_path), BASE, "d") == (-5.0, -9.0)


@pytest.mark.parametrize("key, value", [("rerank_n", 20), ("reranker", "bge"), ("candidates", "union")])
def test_rerank_config_mismatch_is_refused(tmp_path: Path, key: str, value: object) -> None:
    """A dev file made with another N, model or candidate source cannot supply tau."""
    with pytest.raises(SystemExit):
        load_dev_tau(write_dev(tmp_path, **{key: value}), BASE, "d")


def test_pre_slice5_file_lacking_rerank_n_is_refused_for_rerank(tmp_path: Path) -> None:
    """A file without rerank_n defaults to None, which does not match a rerank run's N."""
    p = write_dev(tmp_path)
    data = json.loads(p.read_text())
    del data["meta"]["rerank_n"]
    p.write_text(json.dumps(data))
    with pytest.raises(SystemExit):
        load_dev_tau(p, BASE, "d")


def test_summarise_reports_fr_target_rates() -> None:
    """tau_frt (from --fr-target) adds its own correct/false refusal next to tau and tau_fr10."""
    from evals.retrieval.run_retrieval import summarise

    rows = [{"answerable": True, "top1_score": s} for s in (0.3, 0.7, 0.8, 0.9)]
    rows += [{"answerable": False, "top1_score": s} for s in (0.2, 0.75)]
    out = summarise([{**r, "answer_rank": 1, "ranks": [1], "relevant_total": 1, "group_first_ranks": [1],
                      "evidence_mode": "any"} if r["answerable"] else r for r in rows], 10, 0.72, None, 0.25)
    assert out["tau_frt"] == 0.25
    assert out["false_refusal_frt"]["value"] == 0.0 and out["correct_refusal_frt"]["value"] == 0.5
    assert "tau_fr10" not in out
