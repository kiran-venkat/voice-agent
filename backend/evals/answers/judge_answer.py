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
JUDGE_OPTIONS = {"temperature": 0, "num_ctx": 8192, "num_predict": 1200}
CACHE_DIR = Path(__file__).parent / "cache" / "judge"

JUDGE_PROMPT = """You check whether a voice receptionist's answer is supported by the reference passages it was given.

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

SCHEMA = {
    "type": "object",
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string"},
                    "label": {"type": "string", "enum": ["supported", "unsupported"]},
                    "evidence": {"type": "string"},
                },
                "required": ["claim", "label", "evidence"],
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
            self.hits += 1
            return json.loads(path.read_text())
        self.calls += 1
        resp = await ollama.chat([{"role": "user", "content": prompt}], model=JUDGE_MODEL,
                                 options={**JUDGE_OPTIONS, "seed": self.seed}, fmt=SCHEMA)
        text = resp["message"].get("content", "")
        try:
            claims = json.loads(text)["claims"]
            out = {"claims": claims, **verdict_from(claims), "parse_error": False}
        except (ValueError, KeyError, TypeError):
            out = {"claims": [], "faithful": None, "n_claims": 0, "n_unsupported": 0, "parse_error": True,
                   "raw": text[:500]}
        out["judge_wall_ms"] = resp["wall_ms"]
        out["cache_key"] = key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
        return out
