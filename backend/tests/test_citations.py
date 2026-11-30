import pytest

from app.services.citations import (
    audit_answer,
    extract_markers,
    is_refusal,
    split_sentences,
    strip_invalid_markers,
    used_citations,
)


def test_extract_markers_supports_lists_and_repeats():
    assert extract_markers("Fact one [1]. Fact two [2, 3].") == [1, 2, 3]
    assert extract_markers("Only [4][4] twice") == [4, 4]
    assert extract_markers("No citations here.") == []


def test_invalid_markers_are_removed_not_kept():
    cleaned, invalid = strip_invalid_markers("Supported [1]. Invented [9].", 2)
    assert cleaned == "Supported [1]. Invented."
    assert invalid == [9]


def test_mixed_marker_list_keeps_valid_and_drops_invalid():
    cleaned, invalid = strip_invalid_markers("Claim [1, 7].", 2)
    assert cleaned == "Claim [1]."
    assert invalid == [7]


def test_audit_flags_uncited_sentences():
    evidence = {
        1: "Reciprocal rank fusion uses the constant sixty in the retrieval design.",
        2: "Access tokens expire after 720 minutes according to the security model.",
    }
    answer = (
        "Reciprocal rank fusion uses a constant of sixty [1]. "
        "Access tokens expire after 720 minutes [2]. "
        "The cluster runs in three regions with automatic sharding enabled everywhere."
    )
    audit = audit_answer(answer, evidence)
    assert audit.claims_total == 3
    assert audit.claims_cited == 2
    assert audit.unsupported_rate == pytest.approx(1 / 3)
    assert len(audit.unsupported_sentences) == 1
    assert "three regions" in audit.unsupported_sentences[0]


def test_audit_counts_invalid_markers_separately():
    audit = audit_answer(
        "The first sentence cites evidence [1]. Another claim invents a page number [42].",
        {1: "The first sentence cites evidence from the design document."},
    )
    assert audit.valid_markers == [1]
    assert audit.invalid_markers == [42]
    assert audit.claims_total == 2
    assert audit.claims_cited == 1
    assert audit.unsupported_rate == pytest.approx(0.5)


def test_audit_does_not_count_refusals_as_claims():
    audit = audit_answer(
        "The indexed documents do not contain enough information to answer this question.",
        {1: "unrelated passage"},
    )
    assert is_refusal("The indexed documents do not contain enough information.")
    assert audit.claims_total == 0
    assert audit.unsupported_rate == 0.0


def test_audit_support_rate_detects_unrelated_citation():
    evidence = {1: "Backups start at 02:00 UTC and are retained for thirty days."}
    answer = "The kubernetes cluster autoscaler adds nodes during peak traffic [1]."
    audit = audit_answer(answer, evidence)
    assert audit.claims_cited == 1
    assert audit.claims_supported == 0
    assert audit.weak_citations


def test_refusal_has_no_claims():
    audit = audit_answer(
        "The indexed documents do not contain enough information to answer this question.",
        {1: "unrelated passage"},
    )
    assert audit.claims_total == 0
    assert audit.unsupported_rate == 0.0


def test_sentence_splitter_keeps_abbreviations_together():
    sentences = split_sentences("Use tools, e.g. pgvector, for search. Then measure it.")
    assert len(sentences) == 2
    assert sentences[0].startswith("Use tools")


def test_used_citations_keep_only_referenced_passages():
    citations = [
        {"marker": 1, "document_title": "Hybrid Retrieval Architecture"},
        {"marker": 2, "document_title": "RAG Pipeline and Citation Rules"},
        {"marker": 3, "document_title": "Incident Registry"},
    ]
    kept = used_citations(
        citations, "Fusion uses the constant sixty [1]. Gate drops weak matches [3, 2]."
    )
    assert [c["marker"] for c in kept] == [1, 2, 3]


def test_used_citations_returns_empty_for_uncited_answer():
    citations = [{"marker": 1, "document_title": "Security Model"}]
    assert used_citations(citations, "No sources are cited here.") == []


def test_sentence_split_keeps_trailing_marker_with_its_sentence():
    sentences = split_sentences("Fusion uses sixty. [1] Keyword ranking is separate. [2]")
    assert len(sentences) == 2
    assert sentences[0].endswith("[1]")
    assert sentences[1].endswith("[2]")
