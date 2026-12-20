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
