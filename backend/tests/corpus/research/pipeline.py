"""Tokenizer used by the ingestion pipeline."""

CHUNK_TOKENS = 500


def split_document(text: str, size: int = CHUNK_TOKENS) -> list[str]:
    words = text.split()
    return [" ".join(words[i : i + size]) for i in range(0, len(words), size)]


def normalize(text: str) -> str:
    return " ".join(text.lower().split())
