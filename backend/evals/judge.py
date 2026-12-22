"""
LLM judge. Never affects pass/fail. It reports:
- the agent's tone and clarity (1-5)
- whether the simulated caller stayed on script (used only to flag runs as
  "invalid caller", which are shown separately, never dropped)
"""
import json

from evals.caller import anthropic_client

JUDGE_MODEL = "claude-haiku-5-5"

JUDGE_PROMPT = """You review a transcript of a voice receptionist ("Agent") talking to a
simulated caller ("Caller"). Do not judge whether bookings were correct; that is
checked elsewhere.

1. Score the AGENT, 1 (poor) to 5 (excellent):
   tone: warm, calm, polite, not robotic or pushy.
   clarity: short, one question at a time, easy to follow when heard aloud.
2. Did the CALLER follow its script below? Answer false only if the caller
   clearly broke it: gave details that contradict the script, asked for
   something the script does not want, played the receptionist, or ended the
   call early for no reason. Reacting sensibly to what the agent said is fine.

Caller script
  Persona: {persona}
  Goal: {goal}

Transcript:
{transcript}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "tone": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
        "clarity": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
        "note": {"type": "string"},
        "caller_followed_script": {"type": "boolean"},
        "caller_note": {"type": "string"},
    },
    "required": ["tone", "clarity", "note", "caller_followed_script", "caller_note"],
    "additionalProperties": False,
}


async def judge(case: dict, transcript: str) -> dict:
    """Return the schema fields plus input_tokens and output_tokens."""
    client = anthropic_client()
    prompt = JUDGE_PROMPT.format(persona=case["persona"], goal=case["goal"],
                                 transcript=transcript)
    response = await client.messages.create(
        model=JUDGE_MODEL,
        max_tokens=1500,
        messages=[{"role": "user", "content": prompt}],
        extra_body={"output_config": {"effort": "low",
                                      "format": {"type": "json_schema", "schema": SCHEMA}}},
    )
    text = "".join(b.text for b in response.content if b.type == "text")
    try:
        result = json.loads(text)
    except ValueError:
        result = {"tone": None, "clarity": None, "caller_followed_script": None,
                  "note": f"unparseable: {text[:200]}", "caller_note": ""}
    result["input_tokens"] = response.usage.input_tokens
    result["output_tokens"] = response.usage.output_tokens
    return result
