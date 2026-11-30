"""Embedding providers.

``local`` is a deterministic, dependency-free hashing embedder (unigram +
bigram features, L2 normalised). It gives real, reproducible vectors offline so
the whole ingestion and hybrid-search pipeline can be tested and used without
an API key. It is lexical, not semantic: configure ``openai`` (or any
OpenAI-compatible embeddings endpoint) for semantic quality in production.

Both providers are selected per workspace through
:func:`app.services.model_config.embedding_config`; the embedder id is recorded
on every chunk so a model change can be detected instead of silently mixing
incompatible vectors.
"""

import hashlib
import math
import re
from collections import Counter

import httpx

from app.core.config import get_settings
from app.services.model_config import EmbeddingConfig, embedding_config

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+")
_STOP = {
    "the",
    "a",
    "an",
    "and",
    "or",
    "of",
    "to",
    "in",
    "on",
    "for",
    "with",
    "is",
    "are",
    "was",
    "were",
    "be",
    "this",
    "that",
    "it",
    "as",
    "at",
    "by",
    "from",
}


def _tokens(text: str) -> list[str]:
    words = [w.lower() for w in _TOKEN_RE.findall(text)]
    words = [w for w in words if w not in _STOP]
    bigrams = [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]
    return words + bigrams


class LocalHashEmbedder:
    provider = "local"

    def __init__(self, dim: int, model: str = "local-hash-384") -> None:
        self.dim = dim
        self.model = model
        self.id = f"local:{model}:{dim}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        counts = Counter(_tokens(text))
        for token, count in counts.items():
            digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[idx] += sign * (1.0 + math.log(count))
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]


class OpenAICompatibleEmbedder:
    provider = "openai"

    def __init__(self, base_url: str, api_key: str, model: str, dim: int) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.dim = dim
        self.id = f"openai:{model}:{dim}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        settings = get_settings()
        vectors: list[list[float]] = []
        with httpx.Client(timeout=60) as client:
            for start in range(0, len(texts), settings.embedding_batch_size):
                batch = texts[start : start + settings.embedding_batch_size]
                response = client.post(
                    f"{self.base_url}/embeddings",
                    headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
                    json={"model": self.model, "input": batch},
                )
                response.raise_for_status()
                data = response.json()
                for item in sorted(data["data"], key=lambda d: d["index"]):
                    vec = item["embedding"]
                    if len(vec) != self.dim:
                        raise ValueError(
                            f"Embedding dimension mismatch: provider returned {len(vec)}, "
                            f"schema expects {self.dim}. Set EMBEDDING_DIM and re-run migrations."
                        )
                    vectors.append(vec)
        return vectors


_cache: dict[str, LocalHashEmbedder | OpenAICompatibleEmbedder] = {}


def build_embedder(config: EmbeddingConfig):
    if config.provider == "openai":
        if not config.api_key:
            raise RuntimeError(
                "EMBEDDING_API_KEY is required when the embedding provider is openai"
            )
        return OpenAICompatibleEmbedder(config.base_url, config.api_key, config.model, config.dim)
    return LocalHashEmbedder(config.dim, config.model)


def get_embedder(config: EmbeddingConfig | None = None):
    resolved = config or embedding_config(None)
    if resolved.id not in _cache:
        _cache[resolved.id] = build_embedder(resolved)
    return _cache[resolved.id]


def embed_texts(texts: list[str], config: EmbeddingConfig | None = None) -> list[list[float]]:
    return get_embedder(config).embed(texts)
