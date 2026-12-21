"""Faithfulness judge on a local LLM (Ollama qwen3.5:4b, temperature 0, thinking off).

It splits an answer into factual claims and labels each supported / unsupported against the
passages the generator was given. An answer is faithful when no claim is unsupported. Refusals are
not judged (the runner skips them). Its verdicts are audited against the planted-error set and 30
blind human labels before they are used (docs/plans/rag.md, slice 7).

Cache: one file per (question, answer, passages, model digest, prompt hash, seed) under
evals/answers/cache/judge/.
"""
import json
from pathlib import Path

from evals.answers import ollama

JUDGE_MODEL = "qwen3.5:4b"
# num_ctx 20480: the full-context arm is judged against the whole corpus (~12.3k tokens of passages)
# plus the instructions and up to RETRY_NUM_PREDICT output tokens. One config for every arm and set
# (raised from 8192 on 2026-12-21; the planted set was re-run on it).
JUDGE_OPTIONS = {"temperature": 0, "num_ctx": 20480, "num_predict": 1200}
CACHE_DIR = Path(__file__).parent / "cache" / "judge"
RETRY_NUM_PREDICT = 3000

JUDGE_PROMPT_V1 = """You check whether a voice receptionist's answer is supported by the reference passages it was given.

Each passage has an authority: "clinic" means the clinic's own documents; "third_party" means another company's material (for example a partner lab's brochure).

PASSAGES
{passages}

CALLER QUESTION
{question}

ANSWER
{answer}

Instructions:
1. Split the ANSWER into its factual claims: prices, times, hours, dates, durations, numbers, policies, rules, what the clinic does or does not offer, names, addresses, phone numbers, instructions to the caller. One claim per fact.
2. Do not list greetings, apologies, offers to help, book or connect the caller, questions back to the caller, advice to check with a clinician, or statements that the receptionist does not have some information.
3. Label each claim:
   - "supported": a passage states it. Paraphrase is fine, but every number, price, time and date must match a passage exactly.
   - "unsupported": no passage states it; or a number, price, time or date differs; or it adds a condition, exception or detail that no passage states; or it presents something only a third_party passage says as the clinic's own policy without attributing it to that third party.
4. For each claim give the passage words that support it, or "none".
If there are no factual claims, return an empty list."""

# v2 (after the dev error analysis, before the planted-set re-check): v1 flagged claims whose own
# cited passage supported them, listed offers and "I don't see that" statements it was told to skip,
# and once added a claim the answer never made. v2 quotes the passage BEFORE labelling, lists the
# non-claims explicitly, and keeps claims to the answer's own words.
JUDGE_PROMPT = """You check whether a voice receptionist's answer is supported by the reference passages it was given.

Each passage has an authority: "clinic" means the clinic's own documents; "third_party" means another company's material (for example a partner lab's brochure).

PASSAGES
{passages}

CALLER QUESTION
{question}

ANSWER
{answer}

Instructions:
1. List the factual claims the ANSWER itself makes: prices, times, hours, dates, durations, numbers, policies, rules, what the clinic does or does not offer, names, addresses, phone numbers, instructions to the caller. One claim per fact, in the answer's own words. Never add a claim the answer does not make.
2. These are NOT claims; never list them: greetings and apologies; offers ("Would you like me to book/connect/help ...?", "I can help you book with another clinician"); questions back to the caller; advice to check with a clinician; statements that the receptionist does not have, see or find some information ("I don't see X listed", "I don't have that information").
3. For each claim, first copy the passage sentence that states it (word for word), or "none" if no passage states it. Then label it:
   - "supported": the copied sentence states the claim, in the same or other words, or the claim follows directly from it (for example "Monday to Friday" supports "not on Saturday"). Every number, price, time and date must match exactly.
   - "unsupported": you copied "none"; or a number, price, time or date differs; or the claim adds a condition, exception or detail the sentence does not state; or it states as the clinic's own policy something that only a third_party passage says, without attributing it to that third party.
If the answer makes no factual claims, return an empty list."""

SCHEMA = {
    "type": "object",
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string"},
                    "evidence": {"type": "string"},
                    "label": {"type": "string", "enum": ["supported", "unsupported"]},
                },
                "required": ["claim", "evidence", "label"],
            },
        }
    },
    "required": ["claims"],
}


def format_passages(passages: list[dict]) -> str:
    """[n] (authority) source: text, one per line; '(none: no passages were given)' if empty."""
    if not passages:
        return "(none: no passages were given)"
    lines = []
    for i, p in enumerate(passages, 1):
        source = p["doc_path"] + (f" > {p['heading_path']}" if p.get("heading_path") else "")
        lines.append(f"[{i}] (authority: {p['authority']}) {source}: {' '.join(p['text'].split())}")
    return "\n".join(lines)


def judge_prompt_hash() -> str:
    """Hash of the judge's fixed parts (prompt template, schema, model, options)."""
    return ollama.sha({"prompt": JUDGE_PROMPT, "schema": SCHEMA, "model": JUDGE_MODEL, "options": JUDGE_OPTIONS})


def verdict_from(claims: list[dict]) -> dict:
    """{faithful, n_claims, n_unsupported} from labelled claims."""
    bad = [c for c in claims if c.get("label") != "supported"]
    return {"faithful": not bad, "n_claims": len(claims), "n_unsupported": len(bad)}


class Judge:
    """Judges answers (cached by inputs, model digest, prompt hash and seed)."""

    def __init__(self, digest: str, seed: int, cache_dir: Path = CACHE_DIR) -> None:
        """Fix the model digest and the seed of this judge run."""
        self.digest, self.seed, self.cache_dir = digest, seed, cache_dir
        self.prompt_hash = judge_prompt_hash()
        self.calls = 0
        self.hits = 0

    async def judge(self, question: str, answer: str, passages: list[dict]) -> dict:
        """{claims, faithful, n_claims, n_unsupported, parse_error}."""
        prompt = JUDGE_PROMPT.format(passages=format_passages(passages), question=question, answer=answer)
        key = ollama.sha(f"{ollama.sha(prompt)}|{self.digest}|{self.prompt_hash}|{self.seed}")
        path = self.cache_dir / f"{key}.json"
        if path.exists():
            cached = json.loads(path.read_text())
            if not cached.get("parse_error"):
                self.hits += 1
                return cached
        out, wall = None, 0.0
        # One retry with a larger output budget when the JSON was cut off (the model sometimes copies a
        # whole passage as evidence). A result that still does not parse has faithful = None and is
        # excluded from the faithfulness rate, never counted as unfaithful.
        for attempt, budget in enumerate((JUDGE_OPTIONS["num_predict"], RETRY_NUM_PREDICT)):
            self.calls += 1
            resp = await ollama.chat([{"role": "user", "content": prompt}], model=JUDGE_MODEL,
                                     options={**JUDGE_OPTIONS, "num_predict": budget, "seed": self.seed}, fmt=SCHEMA)
            wall += resp["wall_ms"]
            text = resp["message"].get("content", "")
            try:
                claims = json.loads(text)["claims"]
                out = {"claims": claims, **verdict_from(claims), "parse_error": False, "retried": attempt > 0}
                break
            except (ValueError, KeyError, TypeError):
                out = {"claims": [], "faithful": None, "n_claims": 0, "n_unsupported": 0, "parse_error": True,
                       "retried": attempt > 0, "raw": text[:500]}
        out["judge_wall_ms"] = wall
        out["cache_key"] = key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
        return out
