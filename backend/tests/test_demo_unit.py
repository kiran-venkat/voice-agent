"""Public demo, pure parts: URL normalisation, IP hashing, session tokens, LLM chain, call limit.

No database, network or API keys: runs anywhere (`python -m pytest tests/test_demo_unit.py`).
"""
import asyncio

import pytest

from config import Settings
from database.url import normalise_database_url
from services import demo
from services.call_limit import call_limit_seconds, end_call_after, goodbye_text
from services.llm_chain import ChainLink, build_llm, describe_chain, llm_chain


def make_settings(**overrides: object) -> Settings:
    """Settings that ignore the environment and .env for the fields these tests read."""
    base: dict = {
        "livekit_url": "ws://test", "livekit_api_key": "k", "livekit_api_secret": "s",
        "google_api_key": "", "anthropic_api_key": "", "groq_api_key": "", "openai_api_key": "",
        "demo_mode": False, "demo_max_call_seconds": 180,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


# ── Neon URL normalisation ────────────────────────────────────────────────────

def test_neon_url_becomes_asyncpg_with_ssl() -> None:
    """Neon's libpq URL: asyncpg scheme, sslmode -> ssl, channel_binding dropped."""
    url, args = normalise_database_url(
        "postgresql://u:p%40ss@ep-cool-1.eu-central-1.aws.neon.tech/neondb"
        "?sslmode=require&channel_binding=require"
    )
    assert url == "postgresql+asyncpg://u:p%40ss@ep-cool-1.eu-central-1.aws.neon.tech/neondb?ssl=require"
    assert args == {}


def test_postgres_scheme_alias_is_rewritten() -> None:
    """Heroku-style postgres:// is accepted too."""
    url, _ = normalise_database_url("postgres://u:p@host:5432/db")
    assert url == "postgresql+asyncpg://u:p@host:5432/db"


def test_local_asyncpg_url_is_unchanged() -> None:
    """The existing local DSN passes through untouched."""
    local = "postgresql+asyncpg://voice_agent:voice_agent_dev@localhost:5432/voice_agent"
    assert normalise_database_url(local) == (local, {})


def test_neon_pooler_turns_off_statement_caches() -> None:
    """PgBouncer (transaction mode) can't keep asyncpg's prepared statements."""
    url, args = normalise_database_url(
        "postgresql://u:p@ep-cool-1-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require"
    )
    assert "ssl=require" in url and "prepared_statement_cache_size=0" in url
    assert args == {"statement_cache_size": 0}


# ── IP hashing and client IP ──────────────────────────────────────────────────

def test_hash_ip_is_salted_and_stable() -> None:
    """Same IP and salt hash the same; another salt differs; the raw IP never appears."""
    h = demo.hash_ip("203.0.113.7", "salt-a")
    assert h == demo.hash_ip("203.0.113.7", "salt-a")
    assert h != demo.hash_ip("203.0.113.7", "salt-b")
    assert h != demo.hash_ip("203.0.113.8", "salt-a")
    assert len(h) == 64 and "203.0.113.7" not in h


def test_client_ip_prefers_first_forwarded_hop() -> None:
    """x-forwarded-for first hop, then x-real-ip, then the socket address."""
    assert demo.client_ip({"x-forwarded-for": "203.0.113.7, 10.0.0.1", "x-real-ip": "9.9.9.9"}) == "203.0.113.7"
    assert demo.client_ip({"x-real-ip": "198.51.100.2"}) == "198.51.100.2"
    assert demo.client_ip({}, "127.0.0.1") == "127.0.0.1"
    assert demo.client_ip({}) == "unknown"


def test_room_names_are_unique_and_prefixed() -> None:
    """Server-chosen rooms: demo-<16 hex>, never repeated."""
    names = {demo.new_room_name() for _ in range(50)}
    assert len(names) == 50 and all(n.startswith("demo-") and len(n) == 21 for n in names)


# ── Demo session tokens ───────────────────────────────────────────────────────

def test_session_round_trip_and_expiry() -> None:
    """A token names its room until it expires."""
    token = demo.issue_session("demo-abc", "secret", 60, now=1_000)
    assert demo.verify_session(token, "secret", now=1_059) == "demo-abc"
    assert demo.verify_session(token, "secret", now=1_060) is None


def test_session_rejects_tampering_and_wrong_secret() -> None:
    """Changing the payload or the key invalidates the token."""
    token = demo.issue_session("demo-abc", "secret", 60, now=1_000)
    other = demo.issue_session("demo-xyz", "secret", 60, now=1_000)
    forged = other.split(".")[0] + "." + token.split(".")[1]
    assert demo.verify_session(forged, "secret", now=1_001) is None
    assert demo.verify_session(token, "other-secret", now=1_001) is None
    for junk in (None, "", "abc", "a.b.c", "!!!.???"):
        assert demo.verify_session(junk, "secret", now=1_001) is None


def test_session_needs_a_secret() -> None:
    """No DEMO_SESSION_SECRET: issuing fails loudly and nothing verifies."""
    with pytest.raises(RuntimeError):
        demo.issue_session("demo-abc", "", 60)
    assert demo.verify_session("x.y", "") is None


def test_admin_header() -> None:
    """Bearer <ADMIN_SECRET> only; an empty admin secret disables admin."""
    assert demo.is_admin("Bearer s3cret", "s3cret")
    assert demo.is_admin("bearer s3cret", "s3cret")
    assert not demo.is_admin("Bearer wrong", "s3cret")
    assert not demo.is_admin("s3cret", "s3cret")
    assert not demo.is_admin("Bearer ", "")
    assert not demo.is_admin(None, "s3cret")


# ── LLM chain selection ───────────────────────────────────────────────────────

def test_chain_without_google_key_is_unchanged() -> None:
    """No Google key: Claude when its key is set, else Groq/OpenAI (the pre-demo behaviour)."""
    assert llm_chain(make_settings(anthropic_api_key="a")) == [ChainLink("anthropic", "claude-haiku-4-5")]
    assert llm_chain(make_settings(groq_api_key="g")) == [
        ChainLink("openai_compat", "llama-3.3-70b-versatile")
    ]
    assert llm_chain(make_settings()) == [ChainLink("openai_compat", "llama-3.3-70b-versatile")]


def test_chain_with_google_key_puts_gemini_first() -> None:
    """Google key: Gemini, then Claude; Groq only when there's no Claude key."""
    s = make_settings(google_api_key="gk", anthropic_api_key="a", groq_api_key="g")
    assert llm_chain(s) == [ChainLink("gemini", "gemini-3.5-flash-lite"), ChainLink("anthropic", "claude-haiku-4-5")]
    s = make_settings(google_api_key="gk", groq_api_key="g", gemini_model="gemini-x")
    assert llm_chain(s) == [ChainLink("gemini", "gemini-x"), ChainLink("openai_compat", "llama-3.3-70b-versatile")]
    assert llm_chain(make_settings(google_api_key="gk")) == [ChainLink("gemini", "gemini-3.5-flash-lite")]


def test_describe_chain() -> None:
    """The startup log line names each provider and model in order."""
    chain = [ChainLink("gemini", "gemini-3.5-flash-lite"), ChainLink("anthropic", "claude-haiku-4-5")]
    assert describe_chain(chain) == "gemini(gemini-3.5-flash-lite) -> anthropic(claude-haiku-4-5)"


def test_build_llm_wraps_chain_in_fallback_adapter() -> None:
    """Two links -> FallbackAdapter over [google.LLM, anthropic.LLM]; one link -> the plugin itself.

    Constructing the plugins makes no network call, so fake keys are fine.
    """
    from livekit.agents.llm import FallbackAdapter
    from livekit.plugins import anthropic, google

    adapter = build_llm(make_settings(google_api_key="fake-g", anthropic_api_key="fake-a"))
    assert isinstance(adapter, FallbackAdapter)
    assert [type(x) for x in adapter._llm_instances] == [google.LLM, anthropic.LLM]
    single = build_llm(make_settings(anthropic_api_key="fake-a"))
    assert isinstance(single, anthropic.LLM)


def test_gemini_timeout_meets_googles_minimum() -> None:
    """Gemini answers 400 to any deadline under 10 s; FallbackAdapter's default is 5 s.

    The plugin only falls back to conn_options.timeout when http_options.timeout is unset,
    so it must be set explicitly, and to at least 10 s.
    """
    from livekit.plugins import google

    adapter = build_llm(make_settings(google_api_key="fake-g", anthropic_api_key="fake-a"))
    gemini = adapter._llm_instances[0]
    assert isinstance(gemini, google.LLM)
    assert gemini._opts.http_options.timeout >= 10_000


# ── Call length limit ─────────────────────────────────────────────────────────

def test_call_limit_only_in_demo_mode() -> None:
    """No limit outside demo mode or when set to 0."""
    assert call_limit_seconds(make_settings()) is None
    assert call_limit_seconds(make_settings(demo_mode=True)) == 180
    assert call_limit_seconds(make_settings(demo_mode=True, demo_max_call_seconds=0)) is None


def test_goodbye_text() -> None:
    """Whole minutes are spoken as words."""
    assert goodbye_text(180) == "This demo call is limited to three minutes — thanks for trying it!"
    assert goodbye_text(60) == "This demo call is limited to one minute — thanks for trying it!"
    assert goodbye_text(90) == "This demo call is limited to 90 seconds — thanks for trying it!"


async def test_end_call_after_runs_callback_after_the_limit() -> None:
    """The callback runs once, after sleeping exactly the limit."""
    slept: list[float] = []
    ran: list[bool] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    async def on_expire() -> None:
        ran.append(True)

    assert await end_call_after(180, on_expire, sleep=fake_sleep) is True
    assert slept == [180] and ran == [True]


async def test_end_call_after_cancelled_before_limit_does_nothing() -> None:
    """A call that ends first cancels the timer; the callback never runs."""
    ran: list[bool] = []

    async def on_expire() -> None:
        ran.append(True)

    task = asyncio.create_task(end_call_after(60, on_expire))
    await asyncio.sleep(0)
    task.cancel()
    assert await task is False
    assert ran == []
