from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_SECRET = "dev-only-change-me-32-characters-minimum"
_PRODUCTION_ENVS = {"production", "prod"}


class Settings(BaseSettings):
    """Runtime configuration. Every value has a safe local default."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    app_name: str = "Cortex AI"
    app_env: str = "development"
    api_prefix: str = "/api/v1"
    secret_key: str = _DEV_SECRET
    access_token_minutes: int = 60 * 12
    allow_registration: bool = True
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    hsts_enabled: bool = False

    # Cache and distributed rate limiting. Empty means in-process fallbacks,
    # which is correct for a single instance and documented for scale-out.
    redis_url: str = ""
    rate_limit_auth_per_minute: int = 20
    login_max_failures: int = 5
    login_lockout_seconds: int = 900

    # Per-user budgets for the endpoints that spend model tokens. Counted with
    # the same fixed-window store as auth limits (Redis when configured).
    rate_limit_ai_per_minute: int = 30
    ai_daily_request_limit: int = 500

    # Observability. JSON lines are the production default; set LOG_JSON=false
    # for readable local output.
    log_json: bool = True
    log_level: str = "INFO"
    metrics_enabled: bool = True
    # Error tracking is off until a DSN is configured; no code path needs it to run.
    sentry_dsn: str = ""
    sentry_traces_sample_rate: float = 0.0
    sentry_environment: str = ""

    # Background work. When WORKER_EXTERNAL is true the API only enqueues and a
    # separate worker process (scripts/worker.py) executes jobs.
    worker_external: bool = False
    require_worker: bool = False
    worker_heartbeat_seconds: int = 60

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/cortex"
    storage_dir: Path = Path("storage")
    sync_folder_roots: str = ""
    max_upload_bytes: int = 25 * 1024 * 1024

    # Embeddings: "local" is a deterministic offline hash embedding used for
    # development and tests. "openai" targets any OpenAI-compatible endpoint.
    embedding_provider: str = "local"
    embedding_model: str = "local-hash-384"
    embedding_dim: int = 384
    embedding_base_url: str = "https://api.openai.com/v1"
    embedding_api_key: str = ""
    embedding_batch_size: int = 32

    # Generation: when no gateway is configured the answerer runs in
    # extractive mode and only quotes retrieved evidence.
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_seconds: float = 60.0

    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    chunk_chars: int = 1200
    chunk_overlap: int = 150
    retrieval_top_k: int = 8
    retrieval_candidates: int = 40
    hybrid_vector_weight: float = 0.6
    hybrid_keyword_weight: float = 0.4

    # RAG: context budget and the evidence-sufficiency gate. Below these
    # thresholds the assistant refuses instead of guessing.
    rag_context_tokens: int = 2400
    rag_history_turns: int = 6
    rag_min_coverage: float = 0.34
    rag_min_vector_similarity: float = 0.12
    rag_min_keyword_score: float = 0.015
    rag_max_citation_sentences: int = 40

    @property
    def sync_database_url(self) -> str:
        return self.database_url.replace("+asyncpg", "+psycopg2")

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in _PRODUCTION_ENVS

    @model_validator(mode="after")
    def _validate_production(self) -> "Settings":
        if self.is_production:
            if self.secret_key == _DEV_SECRET or len(self.secret_key) < 32:
                raise ValueError(
                    "SECRET_KEY must be set to a random value of at least 32 characters in "
                    'production (python -c "import secrets; print(secrets.token_urlsafe(48))")'
                )
            if not self.cors_origin_list:
                raise ValueError("CORS_ORIGINS must list the deployed frontend origin")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_base_url and self.llm_model)

    @property
    def storage_path(self) -> Path:
        path = self.storage_dir
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[2] / path
        path.mkdir(parents=True, exist_ok=True)
        return path


@lru_cache
def get_settings() -> Settings:
    return Settings()
