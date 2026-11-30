import re
from dataclasses import dataclass, field


@dataclass
class ChunkDraft:
    ordinal: int
    content: str
    heading_path: str = ""
    page_from: int | None = None
    page_to: int | None = None
    line_from: int | None = None
    line_to: int | None = None
    metadata: dict = field(default_factory=dict)


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def _blocks(text: str) -> list[str]:
    parts = re.split(r"\n\s*\n", text)
    return [p.strip() for p in parts if p.strip()]


def _split_long(block: str, max_chars: int, overlap: int) -> list[str]:
    if len(block) <= max_chars:
        return [block]
    pieces: list[str] = []
    start = 0
    while start < len(block):
        end = min(start + max_chars, len(block))
        if end < len(block):
            window = block[start:end]
            cut = max(window.rfind("\n"), window.rfind(". "), window.rfind(" "))
            if cut > max_chars * 0.6:
                end = start + cut + 1
        pieces.append(block[start:end].strip())
        if end >= len(block):
            break
        start = max(end - overlap, start + 1)
    return [p for p in pieces if p]


def chunk_markdown(text: str, max_chars: int = 1200, overlap: int = 150) -> list[ChunkDraft]:
    """Heading-aware chunking that keeps a section's heading path with its text."""
    drafts: list[ChunkDraft] = []
    heading_stack: list[tuple[int, str]] = []
    sections: list[tuple[str, str]] = []
    current_lines: list[str] = []

    def flush() -> None:
        body = "\n".join(current_lines).strip()
        path = " > ".join(title for _, title in heading_stack)
        if body:
            sections.append((path, body))
        current_lines.clear()

    for line in text.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, match.group(2).strip()))
            continue
        current_lines.append(line)
    flush()

    ordinal = 0
    for path, body in sections:
        for block in _blocks(body):
            for piece in _split_long(block, max_chars, overlap):
                drafts.append(ChunkDraft(ordinal=ordinal, content=piece, heading_path=path))
                ordinal += 1
    return drafts


def chunk_pages(
    pages: list[tuple[int, str]], max_chars: int = 1200, overlap: int = 150
) -> list[ChunkDraft]:
    """Chunk page by page so every chunk has an exact page range."""
    drafts: list[ChunkDraft] = []
    ordinal = 0
    for page_no, page_text in pages:
        for block in _blocks(page_text):
            for piece in _split_long(block, max_chars, overlap):
                drafts.append(
                    ChunkDraft(
                        ordinal=ordinal,
                        content=piece,
                        page_from=page_no,
                        page_to=page_no,
                    )
                )
                ordinal += 1
    return drafts


def chunk_code(text: str, max_lines: int = 120, overlap_lines: int = 15) -> list[ChunkDraft]:
    lines = text.splitlines()
    drafts: list[ChunkDraft] = []
    ordinal = 0
    start = 0
    while start < len(lines):
        end = min(start + max_lines, len(lines))
        body = "\n".join(lines[start:end]).strip()
        if body:
            drafts.append(
                ChunkDraft(
                    ordinal=ordinal,
                    content=body,
                    line_from=start + 1,
                    line_to=end,
                )
            )
            ordinal += 1
        if end >= len(lines):
            break
        start = max(end - overlap_lines, start + 1)
    return drafts


def chunk_text(text: str, max_chars: int = 1200, overlap: int = 150) -> list[ChunkDraft]:
    return chunk_markdown(text, max_chars, overlap)


def approx_tokens(text: str) -> int:
    return max(1, len(text) // 4)
