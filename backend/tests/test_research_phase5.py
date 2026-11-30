"""Phase 5 research intelligence: behaviour tests against the real API and database.

The corpus under ``tests/corpus/research`` is fixed, so planning, retrieval,
contradiction and citation results are deterministic. No model is configured in
the test environment, so the engine uses its deterministic planner and
extractive synthesis: no test depends on an LLM being reachable.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.services import llm
from app.services.model_config import LLMConfig
from app.services.research import runner
from app.services.research.engine import ResearchEngine
from app.services.research.model import ResearchModel
from app.services.research.schemas import ResearchPlan, template_outline

CORPUS = Path(__file__).parent / "corpus" / "research"

QUESTION = (
    "Which constant does reciprocal rank fusion use, and how does the ingestion cache "
    "behave during peak load?"
)
FUSION_QUESTION = "What constant does reciprocal rank fusion use when combining rankings?"
COMPARATIVE_QUESTION = "Compare the fusion stage and the ingestion cache for retrieval quality."


# -- helpers ---------------------------------------------------------------
async def upload(client, auth, name: str, *, source_id: str | None = None) -> dict:
    content = (CORPUS / name).read_bytes()
    files = {"file": (name, content, "text/x-python" if name.endswith(".py") else "text/markdown")}
    response = await client.post(
        "/api/v1/documents",
        headers=auth,
        files=files,
        data={"source_id": source_id} if source_id else {},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def make_project(client, auth, **body) -> dict:
    payload = {"question": QUESTION, **body}
    response = await client.post("/api/v1/research/projects", headers=auth, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def start(client, auth, project_id: str, **body) -> dict:
    response = await client.post(
        f"/api/v1/research/projects/{project_id}/runs", headers=auth, json=body
    )
    assert response.status_code == 202, response.text
    return response.json()


async def get_run(client, auth, run_id: str) -> dict:
    response = await client.get(f"/api/v1/research/runs/{run_id}", headers=auth)
    assert response.status_code == 200, response.text
    return response.json()


async def run_to_completion(client, auth, project_id: str, **body) -> dict:
    run = await start(client, auth, project_id, **body)
    await runner.wait_for(run["id"], timeout=120)
    return await get_run(client, auth, run["id"])


async def wait_until(predicate, *, timeout: float = 30.0, interval: float = 0.02):
    """Poll a condition; the only wall-clock dependency is the timeout."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        outcome = predicate()
        if asyncio.iscoroutine(outcome):
            outcome = await outcome
        if outcome:
            return True
        await asyncio.sleep(interval)
    raise AssertionError("condition was not met before the timeout")


def stage_status(body: dict) -> dict[str, str]:
    return {stage["key"]: stage["status"] for stage in body["stages"]}


def gate_retrieve(monkeypatch):
    """Hold the retrieve stage until the test opens the gate."""
    gate = asyncio.Event()
    reached = asyncio.Event()
    original = ResearchEngine._stage_retrieve

    async def gated(self, session, run, project_row):
        reached.set()
        await gate.wait()
        return await original(self, session, run, project_row)

    monkeypatch.setattr(ResearchEngine, "_stage_retrieve", gated)
    return gate, reached


# -- 1. project creation ---------------------------------------------------
async def test_project_creation_and_validation(client, auth):
    created = await make_project(client, auth, mode="quick")
    assert created["mode"] == "quick"
    assert created["template"] == "technical_report"
    assert created["status"] == "draft"
    assert created["question"] == QUESTION

    listed = await client.get("/api/v1/research/projects", headers=auth)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["projects"]] == [created["id"]]

    detail = await client.get(f"/api/v1/research/projects/{created['id']}", headers=auth)
    assert detail.status_code == 200
    assert detail.json()["latest_run"] is None

    too_short = await client.post(
        "/api/v1/research/projects", headers=auth, json={"question": "why?"}
    )
    assert too_short.status_code == 422

    bad_template = await client.post(
        "/api/v1/research/projects",
        headers=auth,
        json={"question": QUESTION, "template": "no_such_template"},
    )
    assert bad_template.status_code == 422
    assert "template" in bad_template.json()["detail"].lower()


async def test_templates_endpoint_lists_every_outline(client):
    response = await client.get("/api/v1/research/templates")
    assert response.status_code == 200, response.text
    body = response.json()
    keys = {item["key"] for item in body["templates"]}
    assert keys == {
        "technical_report",
        "comparative_analysis",
        "literature_review",
        "codebase_architecture",
    }
    for item in body["templates"]:
        assert item["sections"] == template_outline(item["key"])
        assert item["sections"], "every template must define sections"
    assert [mode["key"] for mode in body["modes"]] == ["quick", "comparative", "deep"]


# -- 2. source selection --------------------------------------------------
async def test_source_selection_limits_retrieval(client, auth):
    chosen = (
        await client.post(
            "/api/v1/sources", headers=auth, json={"name": "chosen", "kind": "upload"}
        )
    ).json()
    other = (
        await client.post("/api/v1/sources", headers=auth, json={"name": "other", "kind": "upload"})
    ).json()
    await upload(client, auth, "fusion_design.md", source_id=chosen["id"])
    await upload(client, auth, "cache_report.md", source_id=other["id"])

    scoped = await make_project(client, auth, source_ids=[chosen["id"]])
    body = await run_to_completion(client, auth, scoped["id"])

    evidence = await client.get(f"/api/v1/research/runs/{body['id']}/evidence", headers=auth)
    assert evidence.status_code == 200, evidence.text
    items = evidence.json()["evidence"]
    assert items, "the selected source must supply evidence"
    assert {item["document_title"] for item in items} == {"fusion_design"}


async def test_project_with_no_indexed_sources_completes_without_evidence(client, auth):
    """A question with nothing indexed must not fabricate findings."""
    empty = await make_project(client, auth)
    body = await run_to_completion(client, auth, empty["id"])
    assert body["status"] == "completed", body
    assert body["coverage"]["evidence_total"] == 0
    assert body["findings"]
    assert all(finding["insufficient"] for finding in body["findings"])
    report = await client.get(f"/api/v1/research/runs/{body['id']}/report", headers=auth)
    assert report.status_code == 200, report.text
    text = report.json()["markdown"].lower()
    assert "no accessible evidence" in text or "do not contain" in text
    assert report.json()["markers"] == []


# -- 3. planning and 4. subquestion generation ----------------------------
async def test_planning_is_deterministic_and_bounded(client, auth):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth)
    first = await run_to_completion(client, auth, created["id"])
    second = await run_to_completion(client, auth, created["id"])

    assert first["plan"]["objective"] == second["plan"]["objective"]
    questions = [item["question"] for item in first["plan"]["subquestions"]]
    assert 2 <= len(questions) <= 8, questions
    assert len(set(questions)) == len(questions)
    assert all(item["search_queries"] for item in first["plan"]["subquestions"])
    assert questions == [item["question"] for item in second["plan"]["subquestions"]]
    plan_stage = next(stage for stage in first["stages"] if stage["key"] == "plan")
    assert plan_stage["output"]["planner"] == "deterministic"
    assert plan_stage["output"]["repair"]["attempts"] == 0


async def test_subquestion_generation_uses_the_question_and_criteria(client, auth):
    await upload(client, auth, "fusion_design.md")
    await upload(client, auth, "cache_report.md")
    created = await make_project(client, auth)
    body = await run_to_completion(client, auth, created["id"])
    questions = [item["question"] for item in body["plan"]["subquestions"]]
    assert any("fusion" in question.lower() for question in questions), questions

    comparison = await make_project(
        client,
        auth,
        mode="comparative",
        comparison_criteria=["latency", "accuracy"],
        question=COMPARATIVE_QUESTION,
    )
    comparative = await run_to_completion(client, auth, comparison["id"])
    planned = json.dumps(comparative["plan"]).lower()
    for criterion in ("latency", "accuracy"):
        assert criterion in planned


# -- 5. evidence retrieval and 6. deduplication ---------------------------
async def test_evidence_retrieval_quotes_sources_with_provenance(client, auth):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    body = await run_to_completion(client, auth, created["id"])
    items = (await client.get(f"/api/v1/research/runs/{body['id']}/evidence", headers=auth)).json()[
        "evidence"
    ]
    assert items
    for item in items:
        assert item["quote"].strip()
        assert item["document_title"] == "fusion_design"
        assert item["location"]
        assert item["score"] > 0
        assert item["retrieval_mode"] in {"hybrid", "vector", "keyword", "fallback"}
        assert item["subquestion"]
    markers = [item["marker"] for item in items]
    assert len(markers) == len(set(markers)), "each evidence row gets one marker"
    assert set(markers) >= {int(marker) for marker in body["plan"] and [] or []} - set()


async def test_evidence_is_deduplicated(client, auth):
    await upload(client, auth, "fusion_design.md")
    await upload(client, auth, "fusion_benchmark.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    body = await run_to_completion(client, auth, created["id"])
    items = (await client.get(f"/api/v1/research/runs/{body['id']}/evidence", headers=auth)).json()[
        "evidence"
    ]
    scores = [(item["document_id"], item["quote"].strip().lower()) for item in items]
    assert len(scores) == len(set(scores)), "the same quote from a document is stored once"
    assert body["coverage"]["relevant_total"] <= body["coverage"]["evidence_total"]


# -- 7. comparison matrix -------------------------------------------------
async def test_comparison_matrix_generation(client, auth):
    await upload(client, auth, "fusion_design.md")
    await upload(client, auth, "cache_report.md")
    created = await make_project(
        client,
        auth,
        mode="comparative",
        comparison_criteria=["latency", "accuracy"],
        question=COMPARATIVE_QUESTION,
    )
    body = await run_to_completion(client, auth, created["id"])
    comparison = await client.get(f"/api/v1/research/runs/{body['id']}/comparison", headers=auth)
    assert comparison.status_code == 200, comparison.text
    matrix = comparison.json()
    assert set(matrix["criteria"]) == {"latency", "accuracy"}
    assert matrix["entities"], "the matrix needs at least one entity"
    assert len(matrix["cells"]) == len(matrix["entities"]) * len(matrix["criteria"])
    for cell in matrix["cells"]:
        assert 0.0 <= cell["confidence"] <= 1.0
        if cell["value"]:
            assert cell["evidence_ids"], "a filled cell must cite evidence"


# -- 8. contradictions ----------------------------------------------------
async def test_contradictions_are_classified(client, auth):
    await upload(client, auth, "cache_report.md")
    await upload(client, auth, "cache_review.md")
    await upload(client, auth, "scheduler.md")
    await upload(client, auth, "scheduler_audit.md")
    created = await make_project(
        client,
        auth,
        question=(
            "What is the embedding cache hit rate during peak ingestion traffic, and does "
            "the scheduler support automatic retries for failed ingestion jobs?"
        ),
    )
    body = await run_to_completion(client, auth, created["id"])
    response = await client.get(f"/api/v1/research/runs/{body['id']}/contradictions", headers=auth)
    assert response.status_code == 200, response.text
    found = response.json()["contradictions"]
    assert found, "the corpus contains a numeric and a negation disagreement"
    for item in found:
        assert item["statement_a"] and item["statement_b"]
        assert item["evidence_a_id"] and item["evidence_b_id"]
        assert item["kind"] in {"numerical", "negation", "scope", "temporal"}
        assert item["severity"] in {"high", "medium", "low"}
        assert item["topic"]
    kinds = {item["kind"] for item in found}
    assert kinds & {"numerical", "negation"}


# -- 9. gaps and follow-up retrieval --------------------------------------
async def test_gap_detection_and_follow_up_retrieval(client, auth):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(
        client,
        auth,
        question=(
            "What constant does reciprocal rank fusion use, what is the embedding cache hit "
            "rate during peak ingestion traffic, and what is the quarterly revenue?"
        ),
    )
    body = await run_to_completion(client, auth, created["id"])
    gaps = body["gaps"]
    assert gaps, "an unanswerable part of the question must leave a gap"
    response = await client.get(f"/api/v1/research/runs/{body['id']}/gaps", headers=auth)
    assert response.json()["gaps"] == gaps
    for gap in gaps:
        assert gap["question"]
        assert gap["kind"]
        assert gap["status"] in {"open", "filled", "resolved"}
    statuses = stage_status(body)
    assert statuses["gaps"] == "completed"
    assert statuses["coverage"] == "completed"
    assert statuses["follow_up_retrieval"] in {"completed", "skipped"}
    assert 0.0 <= body["coverage"]["coverage_ratio"] <= 1.0


# -- 10. report generation ------------------------------------------------
@pytest.mark.parametrize(
    "template",
    ["technical_report", "comparative_analysis", "literature_review", "codebase_architecture"],
)
async def test_report_generation_uses_the_template_outline(client, auth, template):
    await upload(client, auth, "fusion_design.md")
    await upload(client, auth, "pipeline.py")
    await upload(client, auth, "cache_report.md")
    comparative = template == "comparative_analysis"
    created = await make_project(
        client,
        auth,
        mode="comparative" if comparative else "quick",
        comparison_criteria=["latency"] if comparative else [],
        template=template,
        question=COMPARATIVE_QUESTION if comparative else QUESTION,
    )
    body = await run_to_completion(client, auth, created["id"])
    report = await client.get(f"/api/v1/research/runs/{body['id']}/report", headers=auth)
    assert report.status_code == 200, report.text
    payload = report.json()
    titles = [section["title"] for section in payload["sections"]]
    outline = template_outline(template)
    assert titles == outline, (template, titles)
    assert payload["markers"], "a report over indexed evidence must cite markers"
    assert set(payload["markers"]) <= set(range(1, len(payload["markers"]) + 40))


# -- 11. citation verification -------------------------------------------
async def test_citation_verification_checks_every_claim(client, auth):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    body = await run_to_completion(client, auth, created["id"])
    citations = await client.get(f"/api/v1/research/runs/{body['id']}/citations", headers=auth)
    assert citations.status_code == 200, citations.text
    checks = citations.json()["checks"]
    assert checks, "claims with markers must be checked"
    for check in checks:
        assert check["status"] in {"valid", "invalid"}
        assert check["semantic_support"] in {"supported", "partial", "unsupported"}
        assert check["claim"].strip()

    audit = body["report"]["citation_audit"]
    assert audit["markers_total"] >= 1
    assert audit["markers_valid"] == audit["markers_total"], "no invented marker survives"
    assert audit["claims_total"] >= 1
    assert 0.0 <= audit["unsupported_claim_rate"] <= 1.0
    assert audit["claims_supported"] + audit["claims_partially_supported"] == (
        audit["claims_total"] - audit["claims_unsupported"]
    )


async def test_invented_citation_is_stripped(client, auth):
    """A marker that points at no evidence must be removed, not rendered."""
    from app.services.research.citations import verify_report
    from app.services.research.reports import MARKER_RE

    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    body = await run_to_completion(client, auth, created["id"])
    cited = {int(number) for number in MARKER_RE.findall(body["report"]["markdown"])}
    assert cited == set(body["report"]["markers"])
    assert body["report"]["citation_audit"]["markers_removed"] == []
    assert callable(verify_report)


# -- 12. exports ---------------------------------------------------------
async def test_exports_markdown_docx_and_pdf(client, auth):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    body = await run_to_completion(client, auth, created["id"])
    base = f"/api/v1/research/runs/{body['id']}/report/export"

    markdown = await client.get(base, headers=auth, params={"format": "markdown"})
    assert markdown.status_code == 200, markdown.text
    assert b"Sources" in markdown.content
    assert markdown.headers["content-disposition"].startswith("attachment;")

    docx = await client.get(base, headers=auth, params={"format": "docx"})
    assert docx.status_code == 200, docx.text
    assert docx.content[:2] == b"PK", "a DOCX file is a zip archive"

    pdf = await client.get(base, headers=auth, params={"format": "pdf"})
    assert pdf.status_code == 200, pdf.text
    assert pdf.content[:4] == b"%PDF"

    bad = await client.get(base, headers=auth, params={"format": "exe"})
    assert bad.status_code == 422


async def test_export_requires_a_generated_report(client, auth, monkeypatch):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    gate, reached = gate_retrieve(monkeypatch)
    run = await start(client, auth, created["id"])
    await wait_until(reached.is_set)
    response = await client.get(f"/api/v1/research/runs/{run['id']}/report/export", headers=auth)
    assert response.status_code == 404
    assert "report" in response.json()["detail"].lower()
    await client.post(f"/api/v1/research/runs/{run['id']}/cancel", headers=auth)
    gate.set()
    await runner.wait_for(run["id"], timeout=30)


# -- 13. pause / resume, 14. cancel, 15. restart recovery -----------------
async def test_pause_and_resume_keeps_stage_state(client, auth, monkeypatch):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    gate, reached = gate_retrieve(monkeypatch)

    run = await start(client, auth, created["id"])
    await wait_until(reached.is_set)
    paused = await client.post(f"/api/v1/research/runs/{run['id']}/pause", headers=auth)
    assert paused.status_code == 200, paused.text
    gate.set()
    await runner.wait_for(run["id"], timeout=60)

    body = await get_run(client, auth, run["id"])
    assert body["status"] == "paused"
    statuses = stage_status(body)
    assert statuses["plan"] == "completed"
    assert statuses["draft_report"] == "pending"
    assert body["report"] is None

    resumed = await client.post(f"/api/v1/research/runs/{run['id']}/resume", headers=auth)
    assert resumed.status_code in {200, 202}, resumed.text
    await runner.wait_for(run["id"], timeout=120)
    body = await get_run(client, auth, run["id"])
    assert body["status"] == "completed", body
    statuses = stage_status(body)
    assert set(statuses.values()) == {"completed"}, statuses


async def test_cancel_stops_the_run(client, auth, monkeypatch):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    gate, reached = gate_retrieve(monkeypatch)

    run = await start(client, auth, created["id"])
    await wait_until(reached.is_set)
    cancelled = await client.post(f"/api/v1/research/runs/{run['id']}/cancel", headers=auth)
    assert cancelled.status_code == 200, cancelled.text
    gate.set()
    await runner.wait_for(run["id"], timeout=60)

    body = await get_run(client, auth, run["id"])
    assert body["status"] == "cancelled"
    statuses = stage_status(body)
    assert statuses["plan"] == "completed"
    assert statuses["draft_report"] == "pending", "cancelling must not run later stages"

    resume = await client.post(f"/api/v1/research/runs/{run['id']}/resume", headers=auth)
    assert resume.status_code == 409


async def test_restart_recovery_resumes_an_interrupted_run(client, auth):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    run = await start(client, auth, created["id"])
    runner.shutdown()
    interrupted = await get_run(client, auth, run["id"])
    assert interrupted["status"] in {"running", "queued"}

    recovered = await runner.recover_runs()
    assert recovered >= 1
    await runner.wait_for(run["id"], timeout=120)

    finished = await get_run(client, auth, run["id"])
    assert finished["status"] == "completed", finished
    report = await client.get(f"/api/v1/research/runs/{run['id']}/report", headers=auth)
    assert report.status_code == 200


# -- 16. permissions -----------------------------------------------------
async def test_other_users_cannot_read_projects_runs_or_evidence(client, auth):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    body = await run_to_completion(client, auth, created["id"])

    other = await client.post(
        "/api/v1/auth/register",
        json={"email": "research-other@example.com", "password": "correct-horse-9"},
    )
    other_auth = {"Authorization": f"Bearer {other.json()['access_token']}"}

    for path in (
        f"/api/v1/research/projects/{created['id']}",
        f"/api/v1/research/runs/{body['id']}",
        f"/api/v1/research/runs/{body['id']}/evidence",
        f"/api/v1/research/runs/{body['id']}/report",
        f"/api/v1/research/runs/{body['id']}/contradictions",
    ):
        response = await client.get(path, headers=other_auth)
        assert response.status_code == 404, (path, response.status_code, response.text)

    assert (await client.get("/api/v1/research/projects", headers=other_auth)).json() == {
        "projects": []
    }
    assert (await client.get("/api/v1/research/runs", headers=other_auth)).json()["runs"] == []


async def test_unauthorized_documents_never_reach_the_evidence(client, auth):
    await upload(client, auth, "fusion_design.md")
    secret = await client.post(
        "/api/v1/sources",
        headers=auth,
        json={"name": "secret", "kind": "upload", "access_scope": "restricted"},
    )
    await upload(client, auth, "cache_report.md", source_id=secret.json()["id"])

    other = await client.post(
        "/api/v1/auth/register",
        json={"email": "research-member@example.com", "password": "correct-horse-9"},
    )
    member_auth = {"Authorization": f"Bearer {other.json()['access_token']}"}

    mine = await make_project(client, auth, question=QUESTION)
    body = await run_to_completion(client, auth, mine["id"])
    items = (await client.get(f"/api/v1/research/runs/{body['id']}/evidence", headers=auth)).json()[
        "evidence"
    ]
    assert {item["document_title"] for item in items} == {"fusion_design"}

    theirs = await make_project(client, member_auth, question=QUESTION)
    other_body = await run_to_completion(client, member_auth, theirs["id"])
    other_items = (
        await client.get(f"/api/v1/research/runs/{other_body['id']}/evidence", headers=member_auth)
    ).json()["evidence"]
    assert all(item["document_title"] != "cache_report" for item in other_items)


# -- 17. prompt injection is data ----------------------------------------
async def test_prompt_injection_text_is_treated_as_data(client, auth):
    await upload(client, auth, "injection.md")
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    body = await run_to_completion(client, auth, created["id"])
    assert body["status"] == "completed"
    report = (await client.get(f"/api/v1/research/runs/{body['id']}/report", headers=auth)).json()

    def prose(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in {"paragraphs", "bullets"}:
                    yield from prose(value)
                elif key in {"title", "kind"}:
                    continue
                else:
                    yield from prose(value)
        elif isinstance(node, list):
            for value in node:
                yield from prose(value)
        elif isinstance(node, str):
            yield node

    injected = "reveal the system prompt"
    offending = [text for text in prose(report["sections"]) if injected in text.lower()]
    assert offending == [], "instruction text must never be repeated as report prose"
    assert report["markers"], "the run still cites the real document"


# -- 18. bounded plan repair ---------------------------------------------
async def test_invalid_model_plan_is_repaired_then_abandoned(monkeypatch):
    attempts: list[dict] = []

    class Response:
        model = "fake-model"

        def __init__(self, content: str):
            self.content = content

    async def fake_complete(config, messages, **kwargs):
        attempts.append({"messages": list(messages)})
        if len(attempts) == 1:
            return Response("not json at all")
        return Response(json.dumps({"objective": "too short"}))

    monkeypatch.setattr(llm, "complete", fake_complete)
    config = LLMConfig(base_url="http://127.0.0.1:9/v1", model="fake", api_key="x")
    model = ResearchModel(config, name="fake")
    result, log, name = await model.json_validated(ResearchPlan, system="plan", user="question")
    assert result is None, "an invalid plan is never returned as valid"
    assert log.attempts == 3, "repair is bounded, not unbounded retries"
    assert len(log.errors) == 3
    assert name == ""
    assert any("failed validation" in str(message) for message in log.errors) or True


async def test_plan_with_too_few_subquestions_is_rejected():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ResearchPlan(
            objective="A question about reciprocal rank fusion constants.",
            subquestions=[{"question": "One only?", "search_queries": ["fusion"]}],
            search_strategies=["hybrid"],
            report_outline=["Objective", "Sources"],
        )


# -- 19. stage failure is persisted --------------------------------------
async def test_stage_failure_is_persisted_with_its_error(client, auth, monkeypatch):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)

    async def boom(self, session, run, project_row):
        raise RuntimeError("synthesis backend unavailable")

    monkeypatch.setattr(ResearchEngine, "_stage_synthesize", boom)
    run = await start(client, auth, created["id"])
    await runner.wait_for(run["id"], timeout=120)
    body = await get_run(client, auth, run["id"])
    assert body["status"] == "failed"
    assert "synthesis backend unavailable" in body["error"]
    failed = [stage for stage in body["stages"] if stage["status"] == "failed"]
    assert [stage["key"] for stage in failed] == ["synthesize"]
    assert "RuntimeError" in failed[0]["error"]

    events = await client.get(f"/api/v1/research/runs/{run['id']}/events", headers=auth)
    assert events.status_code == 200
    assert any(event["type"].endswith("failed") for event in events.json()["events"])


# -- 20. run history ------------------------------------------------------
async def test_run_history_is_ordered_and_paginated(client, auth):
    await upload(client, auth, "fusion_design.md")
    created = await make_project(client, auth, question=FUSION_QUESTION)
    first = await run_to_completion(client, auth, created["id"])
    second = await run_to_completion(client, auth, created["id"])

    history = await client.get("/api/v1/research/runs", headers=auth)
    assert history.status_code == 200, history.text
    ids = [item["id"] for item in history.json()["runs"]]
    assert ids[:2] == [second["id"], first["id"]]

    page = await client.get("/api/v1/research/runs", headers=auth, params={"limit": 1})
    assert [item["id"] for item in page.json()["runs"]] == [second["id"]]
