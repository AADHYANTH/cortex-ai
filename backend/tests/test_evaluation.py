from app.services.evaluation import (
    ndcg_at_k,
    percentile,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
    retrieval_metrics,
)


def test_metrics_dedupe_document_chunks():
    retrieved = ["Alpha", "Alpha", "Beta", "Gamma"]
    relevant = {"Beta"}
    assert recall_at_k(retrieved, relevant, 3) == 1.0
    assert recall_at_k(retrieved, relevant, 2) == 1.0
    assert precision_at_k(retrieved, relevant, 3) == 1 / 3
    assert reciprocal_rank(retrieved, relevant) == 0.5
    # Beta is second unique document: dcg = 1/log2(3), ideal = 1.
    assert abs(ndcg_at_k(retrieved, relevant, 3) - 0.6309) < 0.001


def test_metrics_missing_document_scores_zero():
    assert recall_at_k(["Alpha", "Beta"], {"Zeta"}, 10) == 0.0
    assert reciprocal_rank(["Alpha", "Beta"], {"Zeta"}) == 0.0
    assert ndcg_at_k(["Alpha", "Beta"], {"Zeta"}, 10) == 0.0


def test_ndcg_never_exceeds_one_with_duplicates():
    retrieved = ["Alpha"] * 5
    assert ndcg_at_k(retrieved, {"Alpha"}, 10) <= 1.0
    assert precision_at_k(retrieved, {"Alpha"}, 5) == 1 / 5


def test_retrieval_metrics_report_leaks_and_latency():
    rows = [
        {
            "retrieved_titles": ["A", "B"],
            "relevant_titles": ["A"],
            "forbidden_titles": [],
            "latency_ms": 10,
            "answerable": True,
        },
        {
            "retrieved_titles": ["Secret"],
            "relevant_titles": [],
            "forbidden_titles": ["Secret"],
            "latency_ms": 30,
            "answerable": True,
        },
        {
            "retrieved_titles": [],
            "relevant_titles": [],
            "forbidden_titles": [],
            "latency_ms": 20,
            "answerable": False,
        },
    ]
    metrics = retrieval_metrics(rows, 5)
    assert metrics["permission_leaks"] == 1
    assert metrics["answerable_questions"] == 2
    assert metrics["unanswerable_questions"] == 1
    assert metrics["latency_p50_ms"] == 20
    assert metrics["recall@5"] == 0.5


def test_percentile_bounds():
    values = [5, 10, 15, 20]
    assert percentile(values, 50) == 15
    assert percentile(values, 95) == 20
    assert percentile([], 95) == 0.0
