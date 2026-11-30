"""Validated contracts for research planning and reports."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_SUBQUESTIONS = 8
MIN_SUBQUESTIONS = 2

ResearchMode = Literal["quick", "comparative", "deep"]


def as_research_mode(value: str) -> ResearchMode:
    """Narrow a stored or user-supplied string to a valid research mode."""
    if value == "comparative":
        return "comparative"
    if value == "deep":
        return "deep"
    return "quick"


class PlannedSubquestion(BaseModel):
    question: str = Field(min_length=8, max_length=400)
    rationale: str = Field(default="", max_length=600)
    evidence_categories: list[str] = Field(default_factory=list, max_length=8)
    search_queries: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("search_queries")
    @classmethod
    def _clean_queries(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for query in value:
            text = query.strip()
            if text and text.lower() not in {q.lower() for q in cleaned}:
                cleaned.append(text[:300])
        return cleaned


class ResearchPlan(BaseModel):
    """The planner's contract. Anything else is rejected and repaired."""

    objective: str = Field(min_length=10, max_length=1200)
    mode: ResearchMode = "quick"
    subquestions: list[PlannedSubquestion] = Field(
        min_length=MIN_SUBQUESTIONS, max_length=MAX_SUBQUESTIONS
    )
    collections: list[str] = Field(default_factory=list, max_length=10)
    search_strategies: list[str] = Field(min_length=1, max_length=8)
    expected_evidence_categories: list[str] = Field(default_factory=list, max_length=10)
    comparison_criteria: list[str] = Field(default_factory=list, max_length=8)
    comparison_entities: list[str] = Field(default_factory=list, max_length=8)
    report_outline: list[str] = Field(min_length=2, max_length=12)

    @field_validator("subquestions")
    @classmethod
    def _unique_questions(cls, value: list[PlannedSubquestion]) -> list[PlannedSubquestion]:
        seen: set[str] = set()
        unique: list[PlannedSubquestion] = []
        for item in value:
            key = item.question.strip().lower()
            if key not in seen:
                seen.add(key)
                unique.append(item)
        if len(unique) < MIN_SUBQUESTIONS:
            raise ValueError("at least two distinct subquestions are required")
        return unique

    @model_validator(mode="after")
    def _comparative_needs_criteria(self) -> ResearchPlan:
        if self.mode == "comparative":
            if not self.comparison_criteria:
                raise ValueError("comparative plans require comparison_criteria")
            if len(self.comparison_entities) < 2:
                raise ValueError("comparative plans require at least two comparison_entities")
        return self


class PlanRepairLog(BaseModel):
    attempts: int = 0
    errors: list[str] = Field(default_factory=list)
    recovered: bool = False


class ReportSection(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    paragraphs: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    table: dict | None = None
    kind: Literal["text", "findings", "table", "sources", "limitations"] = "text"


class ComparisonMatrix(BaseModel):
    entities: list[str] = Field(default_factory=list)
    criteria: list[str] = Field(default_factory=list)
    cells: list[dict] = Field(default_factory=list)


TEMPLATE_LABELS = {
    "technical_report": "Technical research report",
    "comparative_analysis": "Comparative analysis report",
    "literature_review": "Literature review",
    "codebase_architecture": "Codebase architecture report",
}


def template_outline(template: str) -> list[str]:
    """Section titles each report template must produce, in order."""
    return {
        "technical_report": [
            "Objective",
            "Approach",
            "Key findings",
            "Technical details",
            "Contradictions and risks",
            "Gaps and limitations",
            "Recommendations",
            "Sources",
        ],
        "comparative_analysis": [
            "Objective",
            "Comparison matrix",
            "Criterion notes",
            "Contradictions",
            "Recommendation",
            "Sources",
        ],
        "literature_review": [
            "Objective",
            "Themes",
            "Agreement across sources",
            "Disagreements",
            "Gaps",
            "Sources",
        ],
        "codebase_architecture": [
            "Repository overview",
            "Architecture components",
            "Dependencies",
            "Implementation patterns",
            "Code quality observations",
            "Technical debt",
            "Recommendations",
            "File references",
            "Sources",
        ],
    }.get(template, ["Executive summary", "Key findings", "Sources"])
