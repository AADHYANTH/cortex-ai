"""Content extraction and untrusted-input screening."""

import io
import re
from dataclasses import dataclass
from pathlib import Path

BLOCKED_FILENAMES = {
    ".env",
    ".env.local",
    ".env.production",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "credentials",
    "credentials.json",
    "secrets.json",
    ".netrc",
    ".npmrc",
    ".pypirc",
}
BLOCKED_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    (
        "assigned secret literal",
        re.compile(
            r"(?i)\b(api[_-]?key|secret[_-]?key|access[_-]?token|password)\b\s*[:=]\s*"
            r"['\"][^'\"\s]{16,}['\"]"
        ),
    ),
]

TEXT_SUFFIXES = {
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    ".log",
    ".csv",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".sql",
    ".html",
    ".css",
}
CODE_SUFFIXES = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".rb",
    ".php",
    ".sh",
    ".c",
    ".h",
    ".cpp",
    ".cs",
    ".swift",
    ".scala",
    ".vue",
    ".svelte",
}


@dataclass
class ParsedDocument:
    title: str
    text: str
    pages: list[tuple[int, str]]
    kind: str
    page_count: int


def filename_blocked(filename: str) -> str | None:
    name = Path(filename).name.lower()
    if name in BLOCKED_FILENAMES or name.startswith(".env"):
        return f"Filename '{name}' is on the secrets exclusion list"
    if Path(name).suffix in BLOCKED_SUFFIXES:
        return f"File type '{Path(name).suffix}' is treated as secret material"
    return None


def scan_for_secrets(text: str) -> str | None:
    sample = text[:2_000_000]
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(sample):
            return f"Possible secret detected ({label}); file rejected and not indexed"
    return None


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse_document(filename: str, data: bytes, content_type: str = "") -> ParsedDocument:
    suffix = Path(filename).suffix.lower()
    title = Path(filename).stem.replace("_", " ").replace("-", " ").strip() or "Untitled"

    if suffix == ".pdf" or content_type == "application/pdf":
        import pymupdf

        doc = pymupdf.open(stream=data, filetype="pdf")
        pages = [(i + 1, page.get_text("text")) for i, page in enumerate(doc)]
        text = "\n\n".join(p[1] for p in pages)
        meta_title = (doc.metadata or {}).get("title") or ""
        if meta_title.strip():
            title = meta_title.strip()[:300]
        return ParsedDocument(title, text, pages, "pdf", len(pages))

    if suffix == ".docx" or "wordprocessingml" in content_type:
        import docx

        document = docx.Document(io.BytesIO(data))
        paragraphs = [p.text for p in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                paragraphs.append(" | ".join(cell.text.strip() for cell in row.cells))
        text = "\n\n".join(p for p in paragraphs if p.strip())
        return ParsedDocument(title, text, [(1, text)], "docx", 1)

    text = _decode(data)
    if suffix in CODE_SUFFIXES:
        return ParsedDocument(title, text, [(1, text)], "code", 1)
    if suffix in {".md", ".markdown"}:
        return ParsedDocument(title, text, [(1, text)], "markdown", 1)
    return ParsedDocument(title, text, [(1, text)], "text", 1)
