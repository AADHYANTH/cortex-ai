from app.services.embeddings import LocalHashEmbedder


def test_local_embeddings_are_deterministic_and_normalised():
    embedder = LocalHashEmbedder(64)
    first = embedder.embed(["pgvector stores embeddings in PostgreSQL"])[0]
    second = embedder.embed(["pgvector stores embeddings in PostgreSQL"])[0]
    assert first == second
    assert abs(sum(v * v for v in first) ** 0.5 - 1.0) < 1e-6


def test_local_embeddings_rank_related_text_higher():
    embedder = LocalHashEmbedder(256)
    query, related, unrelated = embedder.embed(
        [
            "hybrid search with pgvector and postgres full text",
            "hybrid search fuses pgvector cosine distance with postgres full text ranking",
            "the office coffee machine is broken again",
        ]
    )
    dot = lambda a, b: sum(x * y for x, y in zip(a, b, strict=True))  # noqa: E731
    assert dot(query, related) > dot(query, unrelated)
