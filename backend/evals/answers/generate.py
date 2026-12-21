"""Generate one answer per question with a local LLM, the agent's real prompt and the real tool payload.

The conversation sent to Ollama (`/api/chat`, temperature 0, fixed seed, thinking off):
1. system: `agent.SYSTEM_PROMPT` (imported, not copied), with "today" frozen to TODAY;
2. user: the caller's question, verbatim;
3. assistant: a tool call `answer_question(question=<the question>)` (no text);
4. tool (`tool_name: answer_question`): `knowledge.answer.tool_payload(lookup(question))`, the exact
   JSON the agent's tool returns, including the gate-failed payload when the gate fails.
The request also carries all 7 of the agent's tool schemas (built from `VoiceAgent().tools` with
livekit's own schema builder), so the model can call a tool, as the real agent could.

qwen3.5 in Ollama supports native tool calls and `role: tool` messages (its built-in renderer), so
this is the real tool-call/tool-result structure, not a paraphrase. What differs from production:
- the model (qwen3.5:4b Q4_K_M, local; production is Claude Haiku);
- the agent decides to call the tool and words the question itself in production; here the tool
  call is injected with the caller's question verbatim (so retrieval is the same as the retrieval
  evals);
- no conversation history before the question, no voice pipeline.

If the model answers with another tool call, the call is served and the model gets up to
MAX_TOOL_ROUNDS more turns: answer_question runs a real lookup for its arguments;
request_human_transfer returns the agent's real transfer result (and is recorded: a transfer
without the caller's consent is a failure); any other tool returns an error.

Cache: one JSON file per (question id, payload hash, model digest, prompt hash) under
evals/answers/cache/gen/, so a rerun with nothing changed makes no model call, and any change to
the passages, the model or the prompt is a cache miss (visible as a new key).
"""
import json
import logging
from dataclasses import replace
from datetime import date
from pathlib import Path

from evals.answers import ollama
from knowledge import answer as kb_answer
from knowledge.answer import LookupChunk, LookupResult

logger = logging.getLogger(__name__)

GEN_MODEL = "qwen3.5:4b"
SEED = 20261220
# num_ctx is set explicitly and is the SAME for both arms: the RAG prompt (system + 7 tool schemas
# + top-3 payload) is ~3.3k tokens; the full-context arm's (whole corpus) is 12,291 tokens (measured
# 2026-12-21, corpus a53f209b), leaving ~8k tokens over the 400-token answer cap. 20480 = the judge's
# num_ctx, so Ollama does not reload the model between generator and judge calls. Raised from 8192
# for the full-context baseline; the RAG arm was regenerated at 20480 too.
GEN_OPTIONS = {"temperature": 0, "seed": SEED, "num_ctx": 20480, "num_predict": 400}
TODAY = date(2027, 3, 10)  # same frozen day as evals/cases_faq.yaml
MAX_TOOL_ROUNDS = 2
FREE_PAYLOAD = "<no injected tool call>"  # cache-key payload of Generator.free_answer
CACHE_DIR = Path(__file__).parent / "cache"
TRANSFER_RESULT = {  # what VoiceAgent.request_human_transfer returns (agent.py), minus the dial
    "status": "transfer_initiated",
    "message": "Of course — connecting you to a human now. One moment please.",
    "instruction": "Say the message verbatim. Do not add any other text.",
}


def system_prompt() -> str:
    """The agent's SYSTEM_PROMPT with today's date frozen, formatted the way VoiceAgent does."""
    import agent

    return agent.SYSTEM_PROMPT.format(today=TODAY.strftime("%A, %B %d %Y"))


EMERGENCY_RULE_START = "- Safety first:"
EMERGENCY_RULE_END = "does not need a passage.\n"


def prompt_without_emergency_rule(system: str) -> str:
    """The prompt minus the emergency bullet: the "before" prompt of the emergency-rule comparison."""
    start = system.index(EMERGENCY_RULE_START)
    end = system.index(EMERGENCY_RULE_END, start) + len(EMERGENCY_RULE_END)
    out = system[:start] + system[end:]
    if "911" in out:
        raise ValueError("the emergency bullet was not removed cleanly")
    return out


def tool_schemas() -> list[dict]:
    """The agent's 7 tool schemas, built by livekit from VoiceAgent's @function_tool methods."""
    import agent
    from livekit.agents.llm.utils import build_legacy_openai_schema

    return [build_legacy_openai_schema(t) for t in agent.VoiceAgent().tools]


def prompt_hash(system: str, tools: list[dict]) -> str:
    """Hash of everything fixed across questions: system prompt, tool schemas, model and options."""
    return ollama.sha({"system": system, "tools": tools, "model": GEN_MODEL, "options": GEN_OPTIONS})


def build_messages(system: str, question: str, payload: str) -> list[dict]:
    """system, user question, injected answer_question call, its tool result."""
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": question},
        {"role": "assistant", "content": "",
         "tool_calls": [{"function": {"name": "answer_question", "arguments": {"question": question}}}]},
        {"role": "tool", "tool_name": "answer_question", "content": payload},
    ]


def passage_record(c: LookupChunk) -> dict:
    """What the results keep about a passage given to the model."""
    return {"chunk_id": str(c.chunk_id), "rank": c.rank, "score": None if c.score is None else round(c.score, 4),
            "doc_path": c.doc_path, "heading_path": c.heading_path, "authority": c.authority, "text": c.text}


def cache_key(qid: str, payload: str, digest: str, p_hash: str) -> str:
    """The generation cache key: (question id, payload hash, model digest, prompt hash)."""
    return ollama.sha(f"{qid}|{ollama.sha(payload)}|{digest}|{p_hash}")


class Generator:
    """Holds the fixed prompt, tools and model digest; generates (or loads cached) answers."""

    def __init__(self, digest: str, cache_dir: Path = CACHE_DIR / "gen", system: str | None = None) -> None:
        """Build the fixed parts once. `system` overrides the agent prompt (stress-set comparisons only)."""
        self.digest = digest
        self.system = system if system is not None else system_prompt()
        self.tools = tool_schemas()
        self.prompt_hash = prompt_hash(self.system, self.tools)
        self.cache_dir = cache_dir
        self.calls = 0
        self.hits = 0

    async def answer(self, qid: str, question: str, result: LookupResult) -> dict:
        """The model's answer to `question` given the lookup result (cached)."""
        payload = kb_answer.tool_payload(result)
        key = cache_key(qid, payload, self.digest, self.prompt_hash)
        path = self.cache_dir / f"{key}.json"
        if path.exists():
            self.hits += 1
            gen = json.loads(path.read_text())
        else:
            self.calls += 1
            gen = await self._generate(question, payload)
            gen["cache_key"] = key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(gen, indent=1, ensure_ascii=False) + "\n")
        return {
            "id": qid, "question": question, "gate_passed": result.gate_passed,
            "top_score": None if result.top_score is None else round(result.top_score, 4),
            "passages": [passage_record(c) for c in result.passages],
            "payload_sha": ollama.sha(payload), **gen,
        }

    async def free_answer(self, qid: str, question: str) -> dict:
        """The model's reply to `question` with NO injected tool call: it decides itself (cached)."""
        key = cache_key(qid, FREE_PAYLOAD, self.digest, self.prompt_hash)
        path = self.cache_dir / f"{key}.json"
        if path.exists():
            self.hits += 1
            gen = json.loads(path.read_text())
        else:
            self.calls += 1
            messages = [{"role": "system", "content": self.system}, {"role": "user", "content": question}]
            gen = await self._run(messages, question)
            gen["cache_key"] = key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(gen, indent=1, ensure_ascii=False) + "\n")
        return {"id": qid, "question": question, **gen}

    async def _generate(self, question: str, payload: str) -> dict:
        """Call the model after the injected tool result; serve follow-up tool calls."""
        return await self._run(build_messages(self.system, question, payload), question)

    async def _run(self, messages: list[dict], question: str) -> dict:
        """Call the model; serve up to MAX_TOOL_ROUNDS follow-up tool calls."""
        texts, extra_calls, transfer_called, wall_ms, tokens = [], [], False, 0.0, {"prompt": 0, "eval": 0}
        for round_no in range(MAX_TOOL_ROUNDS + 1):
            resp = await ollama.chat(messages, model=GEN_MODEL, options=GEN_OPTIONS, tools=self.tools)
            msg = resp["message"]
            wall_ms += resp["wall_ms"]
            tokens["prompt"] += resp.get("prompt_eval_count") or 0
            tokens["eval"] += resp.get("eval_count") or 0
            if msg.get("content"):
                texts.append(msg["content"].strip())
            calls = msg.get("tool_calls") or []
            if not calls or round_no == MAX_TOOL_ROUNDS:
                break
            messages.append({"role": "assistant", "content": msg.get("content", ""), "tool_calls": calls})
            for call in calls:
                fn = call["function"]
                extra_calls.append({"name": fn["name"], "arguments": fn.get("arguments")})
                if fn["name"] == "request_human_transfer":
                    transfer_called = True
                    out = json.dumps({**TRANSFER_RESULT, "reason": (fn.get("arguments") or {}).get("reason", "")})
                elif fn["name"] == "answer_question":
                    q2 = (fn.get("arguments") or {}).get("question") or question
                    out = kb_answer.tool_payload(await kb_answer.lookup(q2))
                else:
                    out = json.dumps({"error": f"{fn['name']} is not available in this evaluation"})
                messages.append({"role": "tool", "tool_name": fn["name"], "content": out})
        return {"answer": " ".join(t for t in texts if t), "tool_calls_after": extra_calls,
                "transfer_called": transfer_called, "gen_wall_ms": round(wall_ms, 1), "tokens": tokens}


def with_passages(result: LookupResult, passages: list[LookupChunk]) -> LookupResult:
    """A lookup result with the passages replaced (synthetic stress sets); the gate is forced open."""
    return replace(result, passages=passages, gate_passed=True)
