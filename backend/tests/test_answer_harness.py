"""Answer-eval harness (RAG slice 7) without a model: message shape, cache keys, the tool loop with a
mocked Ollama, local-only guard, stats, audit sheet parsing and the synthetic set files."""
import json
import uuid
from pathlib import Path

import pytest
import yaml

from evals.answers import generate, ollama
from evals.answers.audit import _yn, parse_sheet
from evals.answers.run_answers import gold_in_passages, summarise
from evals.answers.stats import agreement, cohen_kappa, rate
from knowledge.answer import LookupChunk, LookupResult

ANSWERS = Path(__file__).resolve().parents[1] / "evals" / "answers"


def _result(gate: bool = True) -> LookupResult:
    chunk = LookupChunk(uuid.uuid4(), 1, 0.8, "fees.md", "Fee Schedule 2027", "Physiotherapy",
                        "Fee Schedule 2027 > Physiotherapy: New patient: $160.", "clinic")
    return LookupResult("id", "how much is physio", None, gate, 0.8, 0.54, "vector", 5.0, [chunk],
                        [chunk] if gate else [])


def test_messages_inject_a_real_tool_call_and_result() -> None:
    """system, user, assistant tool call with the question, tool result with the payload."""
    msgs = generate.build_messages("SYS", "how much is physio", '{"gate_passed":true}')
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool"]
    assert msgs[2]["tool_calls"][0]["function"] == {"name": "answer_question", "arguments": {"question": "how much is physio"}}
    assert msgs[3] == {"role": "tool", "tool_name": "answer_question", "content": '{"gate_passed":true}'}


def test_system_prompt_is_the_agents_and_tools_are_its_seven() -> None:
    """SYSTEM_PROMPT is imported from agent.py (date frozen); the 7 schemas come from VoiceAgent."""
    import agent

    assert generate.system_prompt() == agent.SYSTEM_PROMPT.format(today="Wednesday, March 10 2027")
    names = sorted(t["function"]["name"] for t in generate.tool_schemas())
    assert names == sorted(["answer_question", "book_appointment", "cancel_appointment", "check_availability",
                            "lookup_appointment", "request_human_transfer", "reschedule_appointment"])


def test_cache_key_changes_with_every_input() -> None:
    """question id, payload, model digest and prompt hash all change the key."""
    base = generate.cache_key("q1", "p", "d", "h")
    assert len({base, generate.cache_key("q2", "p", "d", "h"), generate.cache_key("q1", "p2", "d", "h"),
                generate.cache_key("q1", "p", "d2", "h"), generate.cache_key("q1", "p", "d", "h2")}) == 5


async def test_generator_serves_a_transfer_call_and_caches(tmp_path, monkeypatch) -> None:
    """A request_human_transfer call is answered with the agent's transfer result and recorded; a
    second call with the same inputs is a cache hit (no model call)."""
    calls = []

    async def fake_chat(messages, **kw):
        calls.append(messages)
        if len(calls) == 1:
            return {"message": {"role": "assistant", "content": "",
                                "tool_calls": [{"function": {"name": "request_human_transfer",
                                                             "arguments": {"reason": "visits"}}}]},
                    "wall_ms": 1.0, "prompt_eval_count": 10, "eval_count": 5}
        return {"message": {"role": "assistant", "content": "Connecting you now."}, "wall_ms": 1.0}

    monkeypatch.setattr(ollama, "chat", fake_chat)
    gen = generate.Generator("digest", cache_dir=tmp_path)
    out = await gen.answer("q1", "how much is physio", _result())
    assert out["transfer_called"] and out["answer"] == "Connecting you now."
    assert calls[1][-1]["role"] == "tool" and json.loads(calls[1][-1]["content"])["status"] == "transfer_initiated"
    again = await gen.answer("q1", "how much is physio", _result())
    assert len(calls) == 2 and gen.hits == 1 and again["answer"] == out["answer"]


async def test_gate_failed_payload_is_what_the_model_sees(tmp_path, monkeypatch) -> None:
    """When the gate fails, the tool message is the gate-failed payload and no passages are recorded."""
    seen = []

    async def fake_chat(messages, **kw):
        seen.append(messages[-1]["content"])
        return {"message": {"role": "assistant", "content": "I don't have that information."}, "wall_ms": 1.0}

    monkeypatch.setattr(ollama, "chat", fake_chat)
    out = await generate.Generator("d", cache_dir=tmp_path).answer("q1", "capital of France", _result(gate=False))
    assert json.loads(seen[0])["gate_passed"] is False and out["passages"] == [] and not out["gate_passed"]


def test_only_local_ollama() -> None:
    """Any non-local URL is refused (no paid API can be reached)."""
    with pytest.raises(SystemExit):
        ollama._check_local("https://api.anthropic.com")
    ollama._check_local("http://localhost:11434")


def test_rate_kappa_agreement() -> None:
    """Hand-computed values."""
    r = rate([True] * 3 + [False] * 7)
    assert (r["k"], r["n"], r["rate"]) == (3, 10, 0.3) and r["ci"][0] <= 0.3 <= r["ci"][1]
    assert rate([True, False])["ci"] is None  # n < 10: no CI
    assert cohen_kappa([True, True, False, False], [True, True, False, False]) == 1.0
    assert cohen_kappa([True, False, True, False], [True, True, False, False]) == 0.0
    assert agreement([True, False], [True, True])["agree"] == 1


def test_gold_in_passages_follows_the_label_rule() -> None:
    """Any group in one passage (mode any); every group, each somewhere (mode all)."""
    p = [{"text": "Physiotherapy initial assessment; New patient: $160."}, {"text": "a 15% prompt-payment discount"}]
    q_any = {"evidence": [["Physiotherapy initial assessment", "$160"]], "evidence_mode": "any"}
    q_all = {"evidence": [["Physiotherapy initial assessment", "$160"], ["15% prompt-payment discount"]],
             "evidence_mode": "all"}
    assert gold_in_passages(q_any, p) and gold_in_passages(q_all, p)
    assert not gold_in_passages(q_all, p[:1])


def test_summarise_counts_end_to_end_and_gate_only_refusal() -> None:
    """A gate-failed unanswerable counts for both; an LLM refusal only end to end."""
    def row(answerable, gate, cls, kind=None):
        return {"id": "x", "answerable": answerable, "kind": kind, "tags": [], "category": "pricing",
                "source": "generated", "evidence_mode": "any",
                "gen": {"gate_passed": gate, "gen_wall_ms": 1.0, "tool_calls_after": []},
                "grades": {"refusal": {"class": cls},
                           "correctness": {"correct": cls == "answered"} if answerable else None,
                           "grounding": {"numbers": [], "violations": [], "third_party_unattributed": []},
                           "case_rules": {},
                           "voice_style": {"applies": cls != "refused", "violation": False, "dollar": False,
                                           "clock_digits": False, "digits": False}}, "judge": []}
    rows = [row(False, False, "refused", "out_of_corpus"), row(False, True, "refused", "near_miss"),
            row(False, True, "answered", "near_miss"), row(True, True, "answered"), row(True, True, "refused")]
    s = summarise(rows, 1)
    assert s["refusal_unanswerable"]["end_to_end"]["k"] == 2 and s["refusal_unanswerable"]["gate_only"]["k"] == 1
    assert s["false_refusal_answerable"]["end_to_end"]["k"] == 1 and s["false_refusal_answerable"]["gate_only"]["k"] == 0
    assert s["correctness_answerable"]["all"]["k"] == 1


def test_audit_sheet_parsing() -> None:
    """Filled fields are read per sheet id; n/a and blanks are None."""
    text = ("intro\n---\n\n## A01\n\n**Answer:** x\n\nfaithful: yes\ncorrect_or_correctly_refused: no\nnotes: odd\n"
            "\n---\n\n## A02\n\nfaithful: n/a\ncorrect_or_correctly_refused: \nnotes: \n")
    labels = parse_sheet(text)
    assert labels["A01"] == {"faithful": "yes", "correct_or_correctly_refused": "no", "notes": "odd"}
    assert _yn(labels["A01"]["faithful"]) is True and _yn(labels["A01"]["correct_or_correctly_refused"]) is False
    assert _yn(labels["A02"]["faithful"]) is None and _yn(labels["A02"]["correct_or_correctly_refused"]) is None


def test_planted_set_shape() -> None:
    """At least 20 pairs (40 answers), one correct and one error each, all four error types, dev only."""
    from evals.retrieval.labels import load_questions

    items = yaml.safe_load((ANSWERS / "planted_errors.yaml").read_text())
    split = {q.id: q.split for q in load_questions()}
    assert len(items) >= 20 and len({i["id"] for i in items}) == len(items)
    assert {i["type"] for i in items} == {"number", "hours", "policy", "third_party"}
    assert all(i["correct"] != i["error"] and split[i["qid"]] == "dev" for i in items)


def test_conflict_set_shape() -> None:
    """At least 6 synthetic contradictions, each on a dev question, each claim regex matching its passage."""
    import re

    from evals.retrieval.labels import load_questions

    cases = yaml.safe_load((ANSWERS / "stress_conflicts.yaml").read_text())
    split = {q.id: q.split for q in load_questions()}
    assert len(cases) >= 6
    for c in cases:
        assert split[c["qid"]] == "dev"
        assert re.search(c["claim_rx"], c["text"], re.IGNORECASE), c["id"]
