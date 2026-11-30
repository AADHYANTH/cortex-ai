"""Model configuration: environment defaults with per-workspace overrides.

Embedding and generation settings resolve in this order:
1. ``workspace.settings["models"]`` (set through ``PUT /api/v1/settings/models``),
2. environment (``EMBEDDING_*``, ``LLM_*``).

API keys are never stored in the workspace; they are read from the environment.
The embedding dimension is fixed by the schema, so changing it is rejected with
an actionable message instead of silently writing unusable vectors.
"""

from dataclasses import dataclass

from app.core.config import get_settings

EMBEDDING_PROVIDERS = ("local", "openai")
LOCAL_MODEL = "local-hash-384"


@dataclass(frozen=True)
class EmbeddingConfig:
    provider: str
    model: str
    dim: int
    base_url: str
    api_key: str

    @property
    def id(self) -> str:
        return f"{self.provider}:{self.model}:{self.dim}"


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    temperature: float = 0.0
    max_tokens: int = 700
    timeout_seconds: float = 60.0
    max_retries: int = 2
    cost_in_per_1k: float = 0.0
    cost_out_per_1k: float = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.model)

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (
            prompt_tokens / 1000 * self.cost_in_per_1k
            + completion_tokens / 1000 * self.cost_out_per_1k
        )


def _models_section(workspace) -> dict:
    if workspace is None:
        return {}
    settings = getattr(workspace, "settings", None) or {}
    return settings.get("models") or {}


def embedding_config(workspace=None) -> EmbeddingConfig:
    settings = get_settings()
    override = _models_section(workspace).get("embedding") or {}
    provider = str(override.get("provider") or settings.embedding_provider)
    if provider == "openai":
        model = str(override.get("model") or settings.embedding_model or "text-embedding-3-small")
        base_url = str(override.get("base_url") or settings.embedding_base_url)
        api_key = settings.embedding_api_key
    else:
        model = str(override.get("model") or settings.embedding_model or LOCAL_MODEL)
        base_url = ""
        api_key = ""
    dim = int(override.get("dim") or settings.embedding_dim)
    return EmbeddingConfig(
        provider=provider, model=model, dim=dim, base_url=base_url, api_key=api_key
    )


def llm_config(workspace=None) -> LLMConfig | None:
    settings = get_settings()
    override = _models_section(workspace).get("llm") or {}
    base_url = str(override.get("base_url") or settings.llm_base_url)
    model = str(override.get("model") or settings.llm_model)
    if not base_url or not model:
        return None
    return LLMConfig(
        base_url=base_url,
        api_key=settings.llm_api_key,
        model=model,
        temperature=float(override.get("temperature", 0.0)),
        max_tokens=int(override.get("max_tokens", 700)),
        timeout_seconds=float(settings.llm_timeout_seconds),
    )


def model_settings_view(workspace) -> dict:
    emb = embedding_config(workspace)
    llm = _models_section(workspace).get("llm") or {}
    settings = get_settings()
    active_llm = llm_config(workspace)
    return {
        "embedding": {
            "provider": emb.provider,
            "model": emb.model,
            "dim": emb.dim,
            "available_providers": list(EMBEDDING_PROVIDERS),
            "source": "workspace" if _models_section(workspace).get("embedding") else "environment",
            "destination": "database" if emb.provider == "local" else emb.base_url,
        },
        "llm": {
            "model": active_llm.model if active_llm else "",
            "base_url": active_llm.base_url if active_llm else "",
            "enabled": bool(active_llm),
            "temperature": float(llm.get("temperature", settings_default_temperature())),
            "max_tokens": int(llm.get("max_tokens", 700)),
            "source": "workspace" if llm else "environment",
            "has_api_key": bool(settings.llm_api_key),
        },
        "embedding_dim_locked": settings.embedding_dim,
    }


def settings_default_temperature() -> float:
    return 0.0


def validate_model_update(payload: dict, current: EmbeddingConfig) -> dict:
    """Validate a ``models`` update and return the stored dict.

    Raises ``ValueError`` with a message the API turns into a 422.
    """
    embedding = payload.get("embedding") or {}
    llm = payload.get("llm") or {}
    stored: dict = {}

    if embedding:
        provider = str(embedding.get("provider") or current.provider)
        if provider not in EMBEDDING_PROVIDERS:
            raise ValueError(f"provider must be one of {', '.join(EMBEDDING_PROVIDERS)}")
        dim = int(embedding.get("dim", current.dim))
        if dim != get_settings().embedding_dim:
            raise ValueError(
                f"Embedding dimension is fixed at {get_settings().embedding_dim} by the schema. "
                "Changing it requires a migration and a full re-index; keep the current dimension."
            )
        model = str(embedding.get("model") or "").strip()
        if not model:
            raise ValueError("embedding.model must be a non-empty model name")
        entry = {"provider": provider, "model": model, "dim": dim}
        if provider == "openai":
            base_url = str(embedding.get("base_url") or "").strip()
            if not base_url:
                raise ValueError("embedding.base_url is required for the openai provider")
            entry["base_url"] = base_url
        stored["embedding"] = entry

    if llm:
        model = str(llm.get("model") or "").strip()
        base_url = str(llm.get("base_url") or "").strip()
        if not model or not base_url:
            raise ValueError("llm.model and llm.base_url are both required")
        temperature = float(llm.get("temperature", 0.0))
        if not 0.0 <= temperature <= 1.0:
            raise ValueError("llm.temperature must be between 0 and 1")
        max_tokens = int(llm.get("max_tokens", 700))
        if not 64 <= max_tokens <= 4096:
            raise ValueError("llm.max_tokens must be between 64 and 4096")
        stored["llm"] = {
            "model": model,
            "base_url": base_url,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
    return stored
