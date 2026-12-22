"""Simulated caller: an LLM that plays the case's persona against the agent."""
import anthropic
import httpx

CALLER_MODEL = "claude-haiku-5-5"
DONE = "[DONE]"


def ipv4_http_client(timeout: httpx.Timeout) -> httpx.AsyncClient:
    """HTTP client that only uses IPv4.

    On the dev machine IPv6 to api.anthropic.com hangs, so the plugin's 5 s
    connect timeout expires before IPv4 is tried. Forcing IPv4 changes only the
    network path, not the model, prompt or tools. Limits match the plugin's.
    """
    transport = httpx.AsyncHTTPTransport(
        local_address="0.0.0.0",
        limits=httpx.Limits(max_connections=1000, max_keepalive_connections=100,
                            keepalive_expiry=120),
    )
    return httpx.AsyncClient(timeout=timeout, follow_redirects=True, transport=transport)


def anthropic_client() -> anthropic.AsyncAnthropic:
    """Anthropic client for the caller and judge (reads ANTHROPIC_API_KEY)."""
    return anthropic.AsyncAnthropic(http_client=ipv4_http_client(httpx.Timeout(60.0)))

CALLER_PROMPT = """You are role-playing a person phoning a clinic's voice receptionist.
Stay in character. You are the CALLER, never the receptionist.

Who you are: {persona}
What you want: {goal}
Today is {today_long}.

Rules:
- Speak like a person on the phone: one or two short sentences per turn.
- Only give details (name, phone, dates) when asked, or when your persona would.
- Follow your persona's behaviour exactly, including changing your mind or
  pushing back if it says so.
- When the call is over (your goal is done, it clearly cannot be done, you are
  being transferred, or the receptionist says goodbye), reply with exactly {done}
  and nothing else."""


class SimulatedCaller:
    """Keeps the caller's side of the conversation and its token usage."""

    def __init__(self, persona: str, goal: str, today_long: str) -> None:
        self.client = anthropic_client()
        self.system = CALLER_PROMPT.format(
            persona=persona, goal=goal, today_long=today_long, done=DONE
        )
        self.messages: list[dict] = []  # agent lines are "user", caller lines are "assistant"
        self.input_tokens = 0
        self.output_tokens = 0

    async def reply(self, agent_text: str) -> str:
        """Hear the agent's line, return the caller's next line (or DONE)."""
        self.messages.append({"role": "user", "content": agent_text or "(silence)"})
        response = await self.client.messages.create(
            model=CALLER_MODEL,
            max_tokens=1000,
            system=self.system,
            messages=self.messages,
            extra_body={"output_config": {"effort": "low"}},  # SDK 0.112 has no named param
        )
        self.input_tokens += response.usage.input_tokens
        self.output_tokens += response.usage.output_tokens
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        self.messages.append({"role": "assistant", "content": text or DONE})
        return text or DONE
