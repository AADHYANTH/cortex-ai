"""Retrieval and answer metrics used by the benchmark harness and the API.

All functions are pure so they are unit-tested directly (see
``tests/test_evaluation.py``) and reused by ``scripts/run_phase3_eval.py``.
"""

import math


def _documents(retrieved: list[str], k: int) -> list[str]:
    """Unique document titles in rank order (chunks of one document collapse).

    Retrieval ranks chunks; relevance is judged per document, so metrics are
    computed over the first occurrence of each title.
    """
    seen: dict[str, None] = {}
    for title in retrieved:
        seen.setdefault(title, None)
    return list(seen)[:k]


def recall_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    return 1.0 if any(doc in relevant for doc in _documents(retrieved, k)) else 0.0


def precision_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    if k <= 0:
        return 0.0
    top = _documents(retrieved, k)
    return sum(1 for doc in top if doc in relevant) / k


def reciprocal_rank(retrieved: list[str], relevant: set[str]) -> float:
    for rank, doc in enumerate(_documents(retrieved, len(retrieved)), start=1):
        if doc in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    top = _documents(retrieved, k)
    dcg = 0.0
    for rank, doc in enumerate(top, start=1):
        if doc in relevant:
            dcg += 1.0 / math.log2(rank + 1)
    ideal = sum(1.0 / math.log2(rank + 1) for rank in range(1, min(len(relevant), k) + 1))
    return dcg / ideal if ideal else 0.0


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((pct / 100) * (len(ordered) - 1))))
    return ordered[index]


def retrieval_metrics(rows: list[dict], k: int) -> dict:
    """Aggregate per-question retrieval rows.

    Each row: ``retrieved_titles``, ``relevant_titles``, ``forbidden_titles``,
    ``latency_ms``, ``answerable``.
    """
    answerable = [r for r in rows if r.get("answerable", True)]
    unanswerable = [r for r in rows if not r.get("answerable", True)]
    return {
        f"recall@{k}": round(
            mean(
                [
                    recall_at_k(r["retrieved_titles"], set(r["relevant_titles"]), k)
                    for r in answerable
                ]
            ),
            4,
        ),
        f"precision@{k}": round(
            mean(
                [
                    precision_at_k(r["retrieved_titles"], set(r["relevant_titles"]), k)
                    for r in answerable
                ]
            ),
            4,
        ),
        "mrr": round(
            mean(
                [
                    reciprocal_rank(r["retrieved_titles"], set(r["relevant_titles"]))
                    for r in answerable
                ]
            ),
            4,
        ),
        f"ndcg@{k}": round(
            mean(
                [ndcg_at_k(r["retrieved_titles"], set(r["relevant_titles"]), k) for r in answerable]
            ),
            4,
        ),
        "questions": len(rows),
        "answerable_questions": len(answerable),
        "unanswerable_questions": len(unanswerable),
        "permission_leaks": sum(
            1
            for r in rows
            if set(r.get("retrieved_titles", [])) & set(r.get("forbidden_titles", []))
        ),
        "latency_p50_ms": round(percentile([r["latency_ms"] for r in rows], 50), 1),
        "latency_p95_ms": round(percentile([r["latency_ms"] for r in rows], 95), 1),
    }
