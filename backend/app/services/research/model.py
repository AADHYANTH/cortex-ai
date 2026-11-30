"""Model access for research: validated JSON with a bounded repair attempt.

Every stage that needs a model goes through :class:`ResearchModel`. When no
model is configured the engine falls back to deterministic planning and
extractive synthesis, so a research run never fails just because an LLM is
absent; the stage output records which path was taken.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError

from app.services import llm
from app.services.model_config import LLMConfig, llm_config
from app.services.research.schemas import PlanRepairLog, ResearchMode, ResearchPlan

REPAIR_ATTEMPTS = 2


@dataclass
class JsonResult:
    data: dict | None
    repair: PlanRepairLog = field(default_factory=PlanRepairLog)
    raw: str = ""
    model: str = ""


class ResearchModel:
    """Thin wrapper over ``llm.complete`` that returns validated objects."""

    def __init__(self, config: LLMConfig | None = None, *, name: str = ""):
        self.config = config if config is not None else llm_config(None)
        self.name = name or (self.config.model if self.config else "deterministic")

    @property
    def enabled(self) -> bool:
        return bool(self.config and self.config.enabled)

    async def json_validated(
        self,
        model: type[BaseModel],
        *,
        system: str,
        user: str,
        max_tokens: int | None = None,
        temperature: float = 0.1,
    ) -> tuple[BaseModel | None, PlanRepairLog, str]:
        """Ask for JSON, validate it, and repair at most ``REPAIR_ATTEMPTS`` times.

        Returns ``(validated_or_none, log, model_name)``. A failure is recorded
        in the log rather than raised so the caller can fall back.
        """
        if not self.enabled:
            return None, PlanRepairLog(errors=["no model configured"]), ""
        log = PlanRepairLog()
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        last_raw = ""
        for attempt in range(REPAIR_ATTEMPTS + 1):
            log.attempts = attempt + 1
            try:
                response = await llm.complete(
                    self.config,
                    messages,
                    json_mode=True,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
                last_raw = response.content
                data = llm.parse_json_object(last_raw)
                result = model.model_validate(data)
                log.recovered = attempt > 0
                return result, log, response.model
            except (llm.LLMError, ValidationError, ValueError) as exc:
                detail = _short_error(exc)
                log.errors.append(detail)
                if attempt >= REPAIR_ATTEMPTS:
                    break
                messages.append({"role": "assistant", "content": last_raw[:4000]})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "That response failed validation: "
                            f"{detail}\nReturn ONLY a corrected JSON object that satisfies "
                            "the schema. Do not add commentary."
                        ),
                    }
                )
        return None, log, ""

    async def text(
        self, *, system: str, user: str, max_tokens: int | None = None
    ) -> tuple[str | None, str]:
        if not self.enabled:
            return None, ""
        try:
            response = await llm.complete(
                self.config,
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                max_tokens=max_tokens,
                temperature=0.2,
            )
            return response.content.strip(), response.model
        except llm.LLMError:
            return None, ""


def _short_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = []
        for error in exc.errors()[:6]:
            loc = ".".join(str(p) for p in error.get("loc", ()))
            parts.append(f"{loc}: {error.get('msg')}")
        return "; ".join(parts)[:600]
    return f"{type(exc).__name__}: {exc}"[:600]


PLANNER_SYSTEM = (
    "You are a research planner for an internal knowledge base. You never invent "
    "documents or findings. Produce a JSON object with keys: objective, mode, "
    "subquestions (2-6 objects with question, rationale, evidence_categories, "
    "search_queries), collections, search_strategies, expected_evidence_categories, "
    "comparison_criteria, comparison_entities, report_outline. Subquestions must be "
    "answerable from the user's indexed documents and must not presuppose an answer."
)


def planner_prompt(question: str, mode: str, template: str, depth: int, titles: list[str]) -> str:
    corpus = "\n".join(f"- {title}" for title in titles[:40]) or "- (no documents indexed yet)"
    return (
        f"Research question: {question}\n"
        f"Mode: {mode}\nReport template: {template}\nDepth (subquestions to target): {depth}\n"
        f"Indexed document titles:\n{corpus}\n\n"
        "Return the plan JSON now. For comparative mode include at least two "
        "comparison_entities and at least two comparison_criteria."
    )


def deterministic_plan(
    question: str, mode: ResearchMode, template: str, *, criteria: list[str] | None = None
) -> ResearchPlan:
    """Extractive fallback planner used when no LLM is configured."""
    terms = [t for t in re.findall(r"[A-Za-z][A-Za-z0-9_+-]{2,}", question)]
    seen: list[str] = []
    for term in terms:
        if term.lower() not in {s.lower() for s in seen} and term.lower() not in _STOP:
            seen.append(term)
    focus = " ".join(seen[:4]) or question[:60]
    base = [
        {
            "question": f"What does the knowledge base state about {focus}?",
            "rationale": "Direct coverage of the question.",
            "evidence_categories": ["definition", "facts"],
            "search_queries": [question[:300]] + ([focus] if focus != question else []),
        },
        {
            "question": f"What evidence supports or qualifies those statements about {focus}?",
            "rationale": "Checks support and caveats.",
            "evidence_categories": ["support", "limitations"],
            "search_queries": [f"{focus} evidence", f"{focus} limitation"],
        },
    ]
    if mode in {"comparative", "deep"}:
        base.append(
            {
                "question": f"How do the sources differ on {focus}?",
                "rationale": "Surfaces disagreements and trade-offs.",
                "evidence_categories": ["comparison", "trade-off"],
                "search_queries": [f"{focus} versus", f"{focus} compared"],
            }
        )
    entities = _capitalised(question)[:5]
    if mode == "comparative" and len(entities) < 2:
        entities = [focus, "alternative"][:2]
    return ResearchPlan(
        objective=f"Answer: {question.strip()[:1000]}",
        mode=mode,
        subquestions=base,
        collections=["all accessible spaces"],
        search_strategies=["hybrid retrieval per subquestion", "follow-up pass on gaps"],
        expected_evidence_categories=["definitions", "measurements", "comparisons"],
        comparison_criteria=criteria or (["approach", "trade-offs"] if mode != "quick" else []),
        comparison_entities=entities if mode != "quick" else [],
        report_outline=(
            ["Summary", "Findings", "Comparison", "Gaps", "Sources"]
            if mode != "quick"
            else ["Summary", "Findings", "Gaps", "Sources"]
        ),
    )


def _capitalised(text: str) -> list[str]:
    found: list[str] = []
    for token in re.findall(r"\b([A-Z][A-Za-z0-9.+#-]{1,30})\b", text):
        if token.lower() not in _STOP and token not in found:
            found.append(token)
    return found


_STOP = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "what",
    "which",
    "how",
    "why",
    "when",
    "where",
    "does",
    "are",
    "was",
    "were",
    "into",
    "about",
    "between",
    "compare",
    "explain",
    "please",
    "summarise",
    "summarize",
    "research",
}


def dump_plan(plan: ResearchPlan) -> dict:
    return json.loads(plan.model_dump_json())


__all__ = [
    "JsonResult",
    "PLANNER_SYSTEM",
    "ResearchModel",
    "deterministic_plan",
    "dump_plan",
    "planner_prompt",
]
