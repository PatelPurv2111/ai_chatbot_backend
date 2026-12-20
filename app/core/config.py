from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LENGTH = 32
DEVELOPMENT_SIGNING_KEY = "development-only-signing-key-never-use-in-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI Service Assistant API"
    app_env: str = "development"
    app_debug: bool = False
    api_v1_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ]
    )
    database_url: str = (
        "postgresql+asyncpg://ai_assistant:change-me@127.0.0.1:5433/ai_assistant"
    )
    redis_url: str = "redis://127.0.0.1:6379/0"
    qdrant_url: str = "http://127.0.0.1:6333"
    ollama_url: str = "http://127.0.0.1:11434"

    # Signs sign-in tokens. Required outside development: at least 32 random
    # characters, e.g. `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
    # Changing it signs everybody out.
    auth_secret_key: SecretStr | None = None
    # How long a sign-in lasts before the user must sign in again.
    auth_token_minutes: int = 480
    # Wrong passwords in a row before the account is locked for a while.
    auth_max_failed_logins: int = 5
    auth_lockout_minutes: int = 15

    llm_provider: str = "ollama"
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_model: str = "qwen2.5:3b"
    # Only for a hosted OpenAI-compatible provider; Ollama needs no key.
    llm_api_key: str | None = None
    # CPU inference of a 3B model can take tens of seconds per turn.
    llm_timeout_seconds: float = 120.0
    llm_context_tokens: int = 8192
    llm_temperature: float = 0.1
    # Hard cap on one reply. Without it a small model that starts repeating
    # itself keeps going until the context window is full.
    llm_max_output_tokens: int = 1024
    # Ollama only: above 1.0 discourages the model from looping on the same lines.
    llm_repeat_penalty: float = 1.1
    # Ollama keep_alive -1 keeps the model loaded, avoiding cold starts.
    llm_keep_alive: str = "-1"
    # Enables prefix prompt caching headers and deterministic prefix structure.
    llm_prompt_caching: bool = True
    # Model rounds that may request tools before a final answer is forced.
    chat_max_tool_rounds: int = 4
    chat_tool_timeout_seconds: float = 20.0
    # Earlier user/assistant turns sent to the model with each new question.
    chat_retrieval_first: bool = False
    chat_evidence_validation: bool = False
    knowledge_ranking_policy: Literal["hybrid", "rerank", "protected"] = "hybrid"
    chat_history_turns: int = 6
    embedding_model: str = "BAAI/bge-m3"
    embedding_device: str = "cpu"
    embedding_batch_size: int = 16
    # Load models from the local Hugging Face cache only; never download at runtime.
    embedding_local_files_only: bool = True
    # Optional cross-encoder (e.g. "BAAI/bge-reranker-v2-m3"); None keeps RRF order.
    reranker_model: str | None = None

    reranker_revision: str | None = None
    reranker_device: str = "cpu"
    reranker_top_k: int = Field(default=12, ge=1, le=40)
    reranker_batch_size: int = Field(default=4, ge=1)
    reranker_max_length: int = Field(default=512, ge=32)
    reranker_timeout_seconds: float = Field(default=2.0, gt=0)
    reranker_warmup: bool = True
    reranker_max_concurrent: int = Field(default=1, ge=1)

    # Folder the import reads from; previews serve the indexed PDFs from here.
    knowledge_base_dir: Path = Path("knowledge_base")
    knowledge_collection: str = "knowledge_chunks"
    knowledge_summaries_collection: str = "knowledge_summaries"
    knowledge_hierarchical_search: bool = True
    knowledge_chunk_size: int = 900
    knowledge_chunk_overlap: int = 150
    # Maximum chunks retrieved before reranking, independent of final UI limit.
    knowledge_candidate_count: int = Field(default=50, ge=1, le=200)
    # Minimum BGE-M3 cosine similarity for the meaning-based half of hybrid search.
    # Provisional live-sweep cutoff: all 7 supported and neither of 2 unsupported
    # queries returned an empty result at 0.54; validate against more documents.
    knowledge_min_similarity: float = 0.54
    # Load the embedding model in the background at startup so the first search
    # does not wait ~20 s.
    embedding_warmup: bool = True
    # Phase 3 Action Item: Optional query expansion / alternate search query generation
    knowledge_query_expansion: bool = True

    ticket_provider: str = "development"

    # Phase 11: controlled ticket changes. Switch off to make every ticket read-only.
    ticket_writes_enabled: bool = True
    # A change waiting for approval expires after this long and must be drafted again.
    ticket_change_approval_hours: int = 72
    # Applying a change is retried by hand at most this many times.
    ticket_change_max_attempts: int = 3

    similar_collection: str = "ticket_similarity"
    # BGE-M3 cosine similarity between two tickets' text. Below the minimum a
    # ticket is not suggested at all; the other two set the confidence label.
    similar_min_score: float = 0.5
    similar_medium_score: float = 0.62
    similar_high_score: float = 0.75
    # Build or refresh the index in the background at startup (development data).
    similar_index_on_startup: bool = True

    # --- Phase 12: hardening -----------------------------------------------------
    # Per-user request limits. Counters are shared through Redis; if Redis is down
    # each worker falls back to its own counter and the limit becomes per-worker.
    rate_limit_enabled: bool = True
    # Answering a question runs the model and its tools: the most expensive call.
    rate_limit_chat_per_hour: int = 60
    # Drafting, confirming, approving: anything that can end in a ticket write.
    rate_limit_changes_per_hour: int = 60
    # Searching and reading tickets, knowledge and changes.
    rate_limit_reads_per_minute: int = 120
    # Sign-in attempts, counted per client address rather than per user.
    rate_limit_login_per_minute: int = 20
    # Sent only over HTTPS, so local HTTP development is unaffected. Two years.
    hsts_seconds: int = 63072000

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def token_signing_key(self) -> str | None:
        """The key that signs sign-in tokens; ``None`` when sign-in is unusable."""
        key = self.auth_secret_key.get_secret_value() if self.auth_secret_key else ""
        # An empty AUTH_SECRET_KEY= in .env means "not set".
        if key:
            return key if len(key) >= MIN_SECRET_LENGTH else None
        # A fixed key keeps local sessions alive across reloads. Never in production.
        return DEVELOPMENT_SIGNING_KEY if self.is_development else None


@lru_cache
def get_settings() -> Settings:
    return Settings()
