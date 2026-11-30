"""Report templates built only from retrieved evidence, with numbered markers."""

from __future__ import annotations

import re

from app.models import ResearchEvidence
from app.services.research.evidence import location_label
from app.services.research.schemas import TEMPLATE_LABELS, template_outline
from app.services.research.text import short

MARKER_RE = re.compile(r"\[(\d+)\]")


def assign_markers(
    evidence: list[ResearchEvidence],
) -> tuple[dict[str, int], dict[int, ResearchEvidence]]:
    ordered = sorted(evidence, key=lambda e: (-e.score, e.subquestion, str(e.id)))
    by_id = {str(item.id): index + 1 for index, item in enumerate(ordered)}
    by_marker = {by_id[str(item.id)]: item for item in ordered}
    return by_id, by_marker


def _cite(markers: list[int]) -> str:
    return "".join(f"[{m}]" for m in markers)


def build_findings(
    plan: dict, evidence: list[ResearchEvidence], markers: dict[str, int]
) -> list[dict]:
    """One finding per subquestion, quoting the strongest accessible passages."""
    findings: list[dict] = []
    for question in plan.get("subquestions", []):
        prompt = question.get("question", "")
        items = sorted(
            [e for e in evidence if e.subquestion == prompt[:500]],
            key=lambda e: e.score,
            reverse=True,
        )[:2]
        if not items:
            findings.append(
                {
                    "question": prompt,
                    "text": "No accessible evidence was retrieved for this subquestion.",
                    "markers": [],
                    "evidence_ids": [],
                    "insufficient": True,
                }
            )
            continue
        pieces = []
        used: list[int] = []
        for item in items:
            marker = markers.get(str(item.id))
            if marker is None:
                continue
            quote = short(item.quote, 320)
            location = location_label(item)
            pieces.append(f'"{quote}" — {item.document_title} ({location}) {_cite([marker])}')
            used.append(marker)
        findings.append(
            {
                "question": prompt,
                "text": " ".join(pieces),
                "markers": used,
                "evidence_ids": [str(i.id) for i in items],
                "insufficient": False,
            }
        )
    return findings


def _code_location_lines(by_marker: dict[int, ResearchEvidence]) -> list[str]:
    """Passages that carry a code location (file line range)."""
    lines: list[str] = []
    for marker in sorted(by_marker):
        item = by_marker[marker]
        if item.line_from:
            lines.append(
                f"[{marker}] {item.document_title} ({location_label(item)}): "
                f'"{short(item.quote, 160)}"'
            )
    return lines


def _file_reference_lines(by_marker: dict[int, ResearchEvidence]) -> list[str]:
    """Every cited file with its title and locating heading."""
    seen: set[tuple[str, str]] = set()
    lines: list[str] = []
    for marker in sorted(by_marker):
        item = by_marker[marker]
        key = (item.document_title, location_label(item))
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"[{marker}] {item.document_title} — {location_label(item)}")
    return lines or ["No file references were cited."]


def _sources_section(sections_text: list[str], by_marker: dict[int, ResearchEvidence]) -> dict:
    used: list[int] = []
    for text in sections_text:
        for marker in MARKER_RE.findall(text or ""):
            number = int(marker)
            if number not in used and number in by_marker:
                used.append(number)
    used.sort()
    bullets = []
    for number in used:
        item = by_marker[number]
        bullets.append(
            f'[{number}] {item.document_title} — {location_label(item)}: "{short(item.quote, 220)}"'
        )
    return {
        "title": "Sources",
        "kind": "sources",
        "paragraphs": ["Every numbered marker above points to one of these retrieved passages."],
        "bullets": bullets or ["No source passages were cited."],
    }


def build_report(
    *,
    template: str,
    title: str,
    plan: dict,
    findings: list[dict],
    comparison: dict | None,
    contradictions: list[dict],
    gaps: list[dict],
    by_marker: dict[int, ResearchEvidence],
    coverage: dict,
) -> dict:
    """Assemble a report for one template from evidence-backed findings."""
    outline = template_outline(template)
    covered = coverage.get("coverage_ratio", 0.0)
    open_gaps = [g for g in gaps if g.get("status") == "open"]
    gap_lines = [
        f"{short(g.get('question', ''), 200)} ({g.get('severity', 'medium')})" for g in gaps
    ] or ["No gaps were identified."]
    contradiction_lines = [
        f"{c['kind'].title()} disagreement on {c['topic']}: "
        f"{short(c['statement_a'], 140)} ↔ {short(c['statement_b'], 140)}"
        for c in contradictions
    ] or ["No contradictions were detected among the retrieved passages."]

    summary = (
        f"{plan.get('objective', title)} Retrieval covered {covered:.0%} of the planned "
        f"subquestions with {coverage.get('relevant_total', 0)} relevant passage(s); "
        f"{len(open_gaps)} gap(s) remain open and "
        f"{len(contradictions)} contradiction(s) were found."
        if coverage.get("evidence_total")
        else "No accessible evidence was retrieved, so no factual conclusion is offered."
    )

    sections: list[dict] = []
    method = [
        f"Mode: {plan.get('mode', 'quick')}; "
        f"planned {len(plan.get('subquestions', []))} subquestion(s).",
        "Retrieval: hybrid keyword + vector search, permission-scoped, "
        "quoted with source locations.",
    ]
    finding_paras = [f"**{short(f['question'], 180)}** — {f['text']}" for f in findings] or [
        "No evidence-backed findings."
    ]
    recommendation = (
        "Proceed using the cited passages; unresolved gaps are listed above "
        "and must not be treated as answered."
        if covered >= 0.5
        else "Do not act on this question yet: the evidence base is too thin. "
        "Index more sources first."
    )
    limitations = list(gap_lines)
    if covered < 1:
        limitations.append(
            "Coverage below 100%: conclusions are limited to the covered subquestions."
        )
    docs_by_marker = {m: e.document_title for m, e in by_marker.items()}
    agreement = []
    for finding in findings:
        titles = {
            docs_by_marker.get(marker)
            for marker in finding.get("markers", [])
            if docs_by_marker.get(marker)
        }
        if len(titles) >= 2:
            agreement.append(
                f"{short(finding['question'], 140)} is corroborated by {len(titles)} documents."
            )
    code_items = _code_location_lines(by_marker)
    marker_of = {str(item.id): marker for marker, item in by_marker.items()}

    if template == "technical_report":
        sections.append(
            {"title": outline[0], "kind": "text", "paragraphs": [summary], "bullets": []}
        )
        sections.append({"title": outline[1], "kind": "text", "paragraphs": method, "bullets": []})
        sections.append(
            {"title": outline[2], "kind": "findings", "paragraphs": finding_paras, "bullets": []}
        )
        sections.append(
            {
                "title": outline[3],
                "kind": "text",
                "paragraphs": [],
                "bullets": code_items or ["No code-located passages were retrieved."],
            }
        )
        sections.append(
            {
                "title": outline[4],
                "kind": "text",
                "paragraphs": [
                    "Disagreements are listed, not resolved, unless a source resolves them."
                ],
                "bullets": contradiction_lines,
            }
        )
        sections.append(
            {"title": outline[5], "kind": "limitations", "paragraphs": [], "bullets": limitations}
        )
        sections.append(
            {"title": outline[6], "kind": "text", "paragraphs": [recommendation], "bullets": []}
        )
    elif template == "comparative_analysis":
        sections.append(
            {"title": outline[0], "kind": "text", "paragraphs": [summary], "bullets": []}
        )
        sections.append(_comparison_section(outline[1], comparison, marker_of))
        notes = []
        if comparison:
            for cell in comparison.get("matrix", []):
                if cell.get("value"):
                    cited = [marker_of[i] for i in cell.get("evidence_ids", []) if i in marker_of]
                    suffix = f" {_cite(cited)}" if cited else ""
                    notes.append(
                        f"**{cell['entity']} · {cell['criterion']}** — {short(cell['value'], 180)} "
                        f"({cell.get('source') or 'source'}){suffix}"
                    )
                else:
                    notes.append(
                        f"**{cell['entity']} · {cell['criterion']}** — no supporting evidence."
                    )
        sections.append(
            {
                "title": outline[2],
                "kind": "text",
                "paragraphs": [],
                "bullets": notes or ["No comparable entities were identified."],
            }
        )
        sections.append(
            {"title": outline[3], "kind": "text", "paragraphs": [], "bullets": contradiction_lines}
        )
        sections.append(
            {"title": outline[4], "kind": "text", "paragraphs": [recommendation], "bullets": []}
        )
    elif template == "codebase_architecture":
        sections.append(
            {"title": outline[0], "kind": "text", "paragraphs": [summary], "bullets": []}
        )
        sections.append(
            {"title": outline[1], "kind": "findings", "paragraphs": finding_paras, "bullets": []}
        )
        sections.append(
            {
                "title": outline[2],
                "kind": "text",
                "paragraphs": [],
                "bullets": code_items or ["No dependency passages were retrieved."],
            }
        )
        sections.append(
            {"title": outline[3], "kind": "text", "paragraphs": method, "bullets": agreement}
        )
        sections.append(
            {
                "title": outline[4],
                "kind": "text",
                "paragraphs": [],
                "bullets": agreement or ["No observation is corroborated by two or more sources."],
            }
        )
        sections.append(
            {"title": outline[5], "kind": "limitations", "paragraphs": [], "bullets": limitations}
        )
        sections.append(
            {"title": outline[6], "kind": "text", "paragraphs": [recommendation], "bullets": []}
        )
        sections.append(
            {
                "title": outline[7],
                "kind": "text",
                "paragraphs": [],
                "bullets": _file_reference_lines(by_marker),
            }
        )
    else:  # literature_review
        sections.append(
            {"title": outline[0], "kind": "text", "paragraphs": [summary], "bullets": []}
        )
        themes = [
            f"**{short(f['question'], 160)}** — {f['text']}"
            for f in findings
            if not f["insufficient"]
        ]
        sections.append(
            {
                "title": outline[1],
                "kind": "findings",
                "paragraphs": themes or ["No themes could be supported."],
                "bullets": [],
            }
        )
        sections.append(
            {
                "title": outline[2],
                "kind": "text",
                "paragraphs": [],
                "bullets": agreement or ["No claim is corroborated by two or more documents."],
            }
        )
        sections.append(
            {"title": outline[3], "kind": "text", "paragraphs": [], "bullets": contradiction_lines}
        )
        sections.append(
            {"title": outline[4], "kind": "limitations", "paragraphs": [], "bullets": gap_lines}
        )

    marker_of = {str(item.id): marker for marker, item in by_marker.items()}
    sources_text = [
        part
        for section in sections
        for part in [
            *section.get("paragraphs", []),
            *section.get("bullets", []),
            *(cell for row in (section.get("table") or {}).get("rows", []) for cell in row),
        ]
    ]
    sections.append(_sources_section(sources_text, by_marker))
    markdown = render_markdown(title, sections)
    return {
        "title": title,
        "template": template,
        "template_label": TEMPLATE_LABELS.get(template, template),
        "sections": sections,
        "markdown": markdown,
        "word_count": len(markdown.split()),
    }


def _comparison_section(
    title: str, comparison: dict | None, marker_of: dict[str, int] | None = None
) -> dict:
    marker_of = marker_of or {}
    if not comparison or not comparison.get("entities"):
        return {
            "title": title,
            "kind": "text",
            "paragraphs": ["This run did not build a comparison matrix."],
            "bullets": [],
        }
    entities = comparison.get("entities", [])
    criteria = comparison.get("criteria", [])
    cells = {(c["entity"], c["criterion"]): c for c in comparison.get("matrix", [])}
    rows = []
    for entity in entities:
        row = [entity]
        for criterion in criteria:
            cell = cells.get((entity, criterion))
            if cell and cell.get("value"):
                cited = [marker_of[i] for i in cell.get("evidence_ids", []) if i in marker_of]
                suffix = f" [{', '.join(str(m) for m in cited)}]" if cited else ""
                row.append(short(cell["value"], 120) + suffix)
            else:
                row.append("—")
        rows.append(row)
    return {
        "title": title,
        "kind": "table",
        "paragraphs": ["Each filled cell is backed by the passages in the Sources section."],
        "bullets": [],
        "table": {"headers": ["Entity", *criteria], "rows": rows},
    }


def render_markdown(title: str, sections: list[dict]) -> str:
    lines = [f"# {title}", ""]
    for section in sections:
        lines.append(f"## {section['title']}")
        lines.append("")
        for paragraph in section.get("paragraphs", []):
            lines.append(paragraph)
            lines.append("")
        for bullet in section.get("bullets", []):
            lines.append(f"- {bullet}")
        if section.get("bullets") or section.get("table"):
            lines.append("")
        table = section.get("table")
        if table and table.get("headers"):
            lines.append("| " + " | ".join(table["headers"]) + " |")
            lines.append("|" + "|".join([" --- "] * len(table["headers"])) + "|")
            for row in table.get("rows", []):
                cells = [str(cell).replace("|", "\\|") for cell in row]
                lines.append("| " + " | ".join(cells) + " |")
            lines.append("")
    return "\n".join(lines).strip() + "\n"


__all__ = [
    "MARKER_RE",
    "assign_markers",
    "build_findings",
    "build_report",
    "render_markdown",
]
