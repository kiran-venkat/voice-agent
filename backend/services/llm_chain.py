"""Which LLM the voice agent talks to, and in what fallback order.

- GOOGLE_API_KEY set (the public demo): Gemini first, then Claude (ANTHROPIC_API_KEY), else the
  Groq/OpenAI-compatible model, wrapped in livekit.agents.llm.FallbackAdapter. Gemini's free
  tier answers 429 under load; the adapter moves the turn to the next model.
- No Google key: unchanged from before: Claude when ANTHROPIC_API_KEY is set, else Groq/OpenAI.

`llm_chain()` is pure (tested in tests/test_demo_llm_chain.py); `build_llm()` turns it into
plugin objects. Plugins are imported lazily so a missing optional plugin never breaks the others.
"""
import logging
from dataclasses import dataclass
from typing import Literal

from config import Settings

logger = logging.getLogger(__name__)

# Gemini rejects any request deadline under 10 s ("Manually set deadline 5s is too short").
# Without an explicit timeout the plugin uses the caller's conn_options, and FallbackAdapter's
# default attempt_timeout is 5 s, so every Gemini call failed with 400. Pin it explicitly.
GEMINI_TIMEOUT_MS = 10_000

Provider = Literal["gemini", "anthropic", "openai_compat"]


@dataclass(frozen=True)
class ChainLink:
    """One model in the chain."""
    provider: Provider
    model: str


def llm_chain(s: Settings) -> list[ChainLink]:
    """The models to try, in order, for these settings."""
    chain: list[ChainLink] = []
    if s.google_api_key:
        chain.append(ChainLink("gemini", s.gemini_model))
    if s.use_anthropic:
        chain.append(ChainLink("anthropic", s.anthropic_model))
    elif s.llm_api_key or not chain:
        # Before Gemini existed this was the no-Anthropic path, and it stays the last resort.
        chain.append(ChainLink("openai_compat", s.llm_model))
    return chain


def describe_chain(chain: list[ChainLink]) -> str:
    """Human-readable chain for the startup log, e.g. 'gemini(gemini-3.5-flash-lite) -> anthropic(...)'."""
    return " -> ".join(f"{link.provider}({link.model})" for link in chain)


def _build_link(link: ChainLink, s: Settings) -> object:
    """Instantiate one plugin LLM."""
    if link.provider == "gemini":
        from livekit.plugins import google

        from google.genai import types

        kwargs: dict = {
            "model": link.model,
            "api_key": s.google_api_key,
            "http_options": types.HttpOptions(timeout=GEMINI_TIMEOUT_MS),
        }
        if s.gemini_thinking_budget >= 0:
            kwargs["thinking_config"] = {"thinking_budget": s.gemini_thinking_budget}
        return google.LLM(**kwargs)
    if link.provider == "anthropic":
        from livekit.plugins import anthropic

        return anthropic.LLM(model=link.model, api_key=s.anthropic_api_key)
    from livekit.plugins import openai as lk_openai

    return lk_openai.LLM(model=link.model, base_url=s.llm_base_url, api_key=s.llm_api_key)


def build_llm(s: Settings) -> object:
    """The agent's LLM: a single plugin, or a FallbackAdapter over the chain."""
    chain = llm_chain(s)
    logger.info("LLM chain: %s", describe_chain(chain))
    llms = [_build_link(link, s) for link in chain]
    if len(llms) == 1:
        return llms[0]
    from livekit.agents.llm import FallbackAdapter

    return FallbackAdapter(llms)
