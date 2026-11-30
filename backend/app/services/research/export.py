"""Report exports: Markdown, DOCX (python-docx) and PDF (reportlab)."""

from __future__ import annotations

import io
import re
from datetime import UTC, datetime

from docx import Document
from docx.shared import Pt
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.services.research.reports import render_markdown

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_PDF_REPLACEMENTS = {
    "↔": " vs ",
    "≥": ">=",
    "≤": "<=",
    "→": "->",
    "…": "...",
    "“": '"',
    "”": '"',
    "‘": "'",
    "’": "'",
    "•": "-",
}


def export_markdown(title: str, sections: list[dict], meta: dict) -> bytes:
    header = _meta_block(meta)
    return (header + render_markdown(title, sections)).encode("utf-8")


def export_docx(title: str, sections: list[dict], meta: dict) -> bytes:
    document = Document()
    style = document.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    document.add_heading(title, level=0)
    for line in _meta_lines(meta):
        paragraph = document.add_paragraph()
        paragraph.add_run(line).italic = True
    for section in sections:
        document.add_heading(section["title"], level=1)
        for line in section.get("paragraphs", []):
            _add_rich_paragraph(document, line)
        for bullet in section.get("bullets", []):
            paragraph = document.add_paragraph(style="List Bullet")
            _add_runs(paragraph, bullet)
        table = section.get("table")
        if table and table.get("headers"):
            doc_table = document.add_table(rows=1, cols=len(table["headers"]))
            doc_table.style = "Light Grid Accent 1"
            for index, header in enumerate(table["headers"]):
                cell = doc_table.rows[0].cells[index]
                cell.text = str(header)
                for run in cell.paragraphs[0].runs:
                    run.bold = True
            for row in table.get("rows", []):
                cells = doc_table.add_row().cells
                for index, value in enumerate(row):
                    cells[index].text = str(value)
            document.add_paragraph()
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def export_pdf(title: str, sections: list[dict], meta: dict) -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=title,
    )
    base = getSampleStyleSheet()
    body = ParagraphStyle("Body", parent=base["BodyText"], fontSize=9.5, leading=13.5, spaceAfter=5)
    small = ParagraphStyle("Small", parent=body, fontSize=8, textColor=colors.HexColor("#666666"))
    heading = ParagraphStyle(
        "H1", parent=base["Heading1"], fontSize=15, spaceBefore=10, spaceAfter=6
    )
    story: list = [Paragraph(_pdf_text(title), base["Title"]), Spacer(1, 6)]
    for line in _meta_lines(meta):
        story.append(Paragraph(_pdf_text(line), small))
    story.append(Spacer(1, 8))
    for section in sections:
        story.append(Paragraph(_pdf_text(section["title"]), heading))
        for line in section.get("paragraphs", []):
            story.append(Paragraph(_pdf_text(_bold_to_markup(line)), body))
        if section.get("bullets"):
            items = [
                ListItem(Paragraph(_pdf_text(_bold_to_markup(item)), body), leftIndent=10)
                for item in section["bullets"]
            ]
            story.append(ListFlowable(items, bulletType="bullet", start="•", leftIndent=12))
            story.append(Spacer(1, 4))
        table = section.get("table")
        if table and table.get("headers"):
            data = [[Paragraph(_pdf_text(str(h)), small) for h in table["headers"]]]
            for row in table.get("rows", []):
                data.append([Paragraph(_pdf_text(_bold_to_markup(str(c))), small) for c in row])
            pdf_table = Table(data, repeatRows=1, hAlign="LEFT")
            pdf_table.setStyle(
                TableStyle(
                    [
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#999999")),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            story.append(pdf_table)
            story.append(Spacer(1, 6))
    document.build(story)
    return buffer.getvalue()


def _meta_lines(meta: dict) -> list[str]:
    lines = []
    if meta.get("question"):
        lines.append(f"Research question: {meta['question']}")
    if meta.get("run_id"):
        lines.append(f"Run: {meta['run_id']}")
    lines.append(f"Generated: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}")
    if meta.get("coverage") is not None:
        lines.append(f"Subquestion coverage: {float(meta['coverage']):.0%}")
    audit = meta.get("citation_audit") or {}
    if audit:
        lines.append(
            "Citations: "
            f"{audit.get('markers_valid', 0)}/{audit.get('markers_total', 0)} verified, "
            f"{audit.get('claims_unsupported', 0)} unsupported claim(s)"
        )
    return lines


def _meta_block(meta: dict) -> str:
    return "\n".join(f"*{line}*" for line in _meta_lines(meta)) + "\n\n"


def _add_rich_paragraph(document, line: str) -> None:
    paragraph = document.add_paragraph()
    _add_runs(paragraph, line)


def _add_runs(paragraph, line: str) -> None:
    position = 0
    for match in _BOLD_RE.finditer(line):
        if match.start() > position:
            paragraph.add_run(line[position : match.start()])
        run = paragraph.add_run(match.group(1))
        run.bold = True
        position = match.end()
    if position < len(line):
        paragraph.add_run(line[position:])


def _bold_to_markup(line: str) -> str:
    return _BOLD_RE.sub(r"<b>\1</b>", line)


def _pdf_text(text: str) -> str:
    for source, target in _PDF_REPLACEMENTS.items():
        text = text.replace(source, target)
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("&amp;lt;", "&lt;")
        .replace("&amp;gt;", "&gt;")
        .replace("&amp;lt;b&amp;gt;", "<b>")
    )


__all__ = ["export_docx", "export_markdown", "export_pdf"]
