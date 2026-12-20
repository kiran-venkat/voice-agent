"""
Application configuration — all env vars loaded here, nowhere else.
Import `settings` from this module wherever config is needed.
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed settings loaded from .env / environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # LiveKit
    livekit_url: str
    livekit_api_key: str
    livekit_api_secret: str
    # Outbound SIP trunk id (from scripts/setup_sip_trunk.py). Used to dial the
    # human agent into the LiveKit room for a real warm-transfer audio bridge.
    livekit_sip_trunk_id: str = ""

    # LLM
    # Anthropic (Claude) is preferred when ANTHROPIC_API_KEY is set — reliable
    # tool-calling and low latency on Haiku. Falls back to Groq/OpenAI otherwise.
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-4-5"
    groq_api_key: str = ""
    openai_api_key: str = ""
    llm_model: str = "llama-3.3-70b-versatile"
    llm_base_url: str = "https://api.groq.com/openai/v1"

    @property
    def use_anthropic(self) -> bool:
        """True when a Claude (Anthropic) key is configured — preferred LLM path."""
        return bool(self.anthropic_api_key)

    # Deepgram — this project's key only has aura-1 access (aura-2 → 403)
    deepgram_api_key: str
    deepgram_stt_model: str = "nova-2"
    deepgram_tts_voice: str = "aura-asteria-en"
    # Set to https://api.eu.deepgram.com/v1/speak when the US endpoint is slow.
    deepgram_tts_base_url: str = "https://api.deepgram.com/v1/speak"

    # Database
    database_url: str = "postgresql+asyncpg://voice_agent:voice_agent_dev@localhost:5432/voice_agent"

    # Twilio (REST — outbound PSTN call + TwiML accept/decline)
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_phone_number: str = ""
    twilio_human_agent_number: str = ""

    # Twilio Elastic SIP Trunk (termination) — used to register the LiveKit
    # outbound trunk so LiveKit can dial the human into the room over SIP.
    twilio_sip_termination_uri: str = ""   # e.g. your-trunk.pstn.twilio.com
    twilio_sip_username: str = ""          # SIP credential-list username
    twilio_sip_password: str = ""          # SIP credential-list password

    # Knowledge base (RAG)
    # Corpus root; empty means backend/knowledge/corpus (resolved in knowledge.ingest).
    knowledge_corpus_dir: str = ""
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    # Where fastembed keeps downloaded ONNX models (its own default is the OS temp dir).
    embedding_cache_dir: str = "~/.cache/fastembed"
    chunk_max_tokens: int = 350
    # Strategies ingest builds and keeps current (knowledge.chunking.STRATEGIES); a changed doc
    # is re-chunked for all of them in one transaction. CHUNK_STRATEGIES='["section","fixed"]'.
    chunk_strategies: list[str] = ["section", "section_min", "fixed", "fixed_titled"]
    # Strategy that retrieval searches by default. Slice 3's rule picked "fixed"; the planner
    # amended it to "section_min" (the only better-MRR strategy within the ~600-token top-3
    # budget on dev); see the slice 3 review in docs/plans/rag.md.
    retrieval_strategy: str = "section_min"
    retrieval_top_k: int = 5
    # Default retrieval (knowledge.retrieve.retrieve): "vector" | "hybrid" | "rerank". Slice 5's
    # pre-registered dev decision kept "vector": minilm rerank (vec, N=10) had RR +0.004 [-0.049,
    # +0.060] and AUROC +0.023 [-0.052, +0.096] vs vector, neither CI above 0 (docs/plans/rag.md).
    # The rerank fields below hold the config steps 1-3 chose; with retrieval_mode="rerank" set
    # refusal_tau to -5.292 (minilm dev logit tau).
    retrieval_mode: str = "vector"
    reranker: str = "minilm"            # knowledge.rerank.RERANKERS key: "minilm" | "bge"
    rerank_candidates: str = "vec"      # "vec" (vector top-N) | "union" (vector ∪ lexical top-N)
    rerank_n: int = 10                  # candidates per source
    # Refuse when the refusal score < tau. Units follow retrieval_mode: cosine (vector, hybrid) or
    # the reranker's raw logit (rerank; a tau belongs to one model). Tuned on dev.
    refusal_tau: float = 0.6543

    # App
    public_base_url: str = "http://localhost:8000"
    app_env: str = "development"
    port: int = 8000
    log_level: str = "INFO"

    @property
    def llm_api_key(self) -> str:
        """Return Groq key if set, otherwise fall back to OpenAI."""
        return self.groq_api_key or self.openai_api_key

    @property
    def is_development(self) -> bool:
        """True when running in local dev mode."""
        return self.app_env == "development"

    # Agent knowledge answers (slice 6, knowledge.answer / VoiceAgent.answer_question).
    # Two-stage refusal (slice 5 review, item 3): a permissive retrieval gate, then the LLM decides
    # from the passages. answer_gate_tau = the highest dev cosine tau whose dev false refusal <= 0.05
    # (vector, section_min, exact; results/dev_vector_exact_section_min_s6.json, after quarantine):
    # dev false refusal 0.035 (2/57), correct refusal 0.062 (1/16). Cosine units: re-derive it if
    # retrieval_mode or the embedding model changes. refusal_tau above is NOT used by the agent.
    answer_gate_tau: float = 0.5411
    answer_top_passages: int = 3     # passages handed to the LLM when the gate passes
    answer_snippet_chars: int = 300  # knowledge_lookup event snippet cap (contract)


settings = Settings()
