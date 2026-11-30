"""Repository intelligence: index approved GitHub repos through the sync pipeline
and extract real code symbols (functions, classes, imports) with line ranges."""

from __future__ import annotations

import ast
import re
import uuid as uuid_mod
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import decrypt_secret
from app.models import (
    CodeSymbol,
    Document,
    GithubConnection,
    GithubRepo,
    Source,
    SyncJob,
    SyncSource,
    Workspace,
)
from app.services import sync as sync_service
from app.services.github import GithubClient, authenticated_clone_url

CODE_SUFFIXES = (".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go")
MAX_SYMBOL_FILE_BYTES = 400_000

_SKIP_DIRS = {
    "node_modules",
    ".git",
    ".next",
    "dist",
    "build",
    "vendor",
    "__pycache__",
    ".venv",
    "target",
    ".cache",
    "coverage",
}


def language_for(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    return {
        ".py": "python",
        ".js": "javascript",
        ".jsx": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".java": "java",
        ".go": "go",
    }.get(suffix, "")


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def extract_symbols(path: str, content: str) -> list[dict[str, Any]]:
    """Language-aware symbol extraction with real line numbers."""
    language = language_for(path)
    if language == "python":
        return _python_symbols(content, language)
    if language in {"javascript", "typescript"}:
        return _js_symbols(content, language)
    if language in {"java", "go"}:
        return _brace_symbols(content, language)
    return []


def _py_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    try:
        return f"def {node.name}{ast.unparse(node.args)}:"
    except Exception:  # noqa: BLE001 - unparse can fail on exotic annotations
        return f"def {node.name}(...):"


def _end_line(node: ast.AST) -> int:
    end = getattr(node, "end_lineno", None)
    return int(end or getattr(node, "lineno", 0))


def _python_symbols(content: str, language: str) -> list[dict[str, Any]]:
    symbols: list[dict[str, Any]] = []
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return symbols
    imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)

    def func_entry(node: ast.FunctionDef | ast.AsyncFunctionDef, kind: str) -> dict[str, Any]:
        return {
            "name": node.name,
            "kind": kind,
            "line_start": node.lineno,
            "line_end": _end_line(node),
            "signature": _py_signature(node),
            "language": language,
            "imports": imports,
        }

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            symbols.append(
                {
                    "name": node.name,
                    "kind": "class",
                    "line_start": node.lineno,
                    "line_end": _end_line(node),
                    "signature": f"class {node.name}",
                    "language": language,
                    "imports": imports,
                }
            )
            for child in node.body:
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                    symbols.append(func_entry(child, "method"))
                elif isinstance(child, ast.ClassDef):
                    symbols.append(
                        {
                            "name": child.name,
                            "kind": "class",
                            "line_start": child.lineno,
                            "line_end": _end_line(child),
                            "signature": f"class {child.name}",
                            "language": language,
                            "imports": [],
                        }
                    )
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            symbols.append(func_entry(node, "function"))
    return symbols


_CLASS_RE = re.compile(
    r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)", re.MULTILINE
)
_FUNCTION_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(([^)]*)\)",
    re.MULTILINE,
)
_IMPORT_RE = re.compile(
    r"^\s*(?:import\s+.*?from\s+['\"]([^'\"]+)['\"]|import\s+['\"]([^'\"]+)['\"]|import\s+([\w.]+))",
    re.MULTILINE,
)


def _imports(content: str) -> list[str]:
    return [m for groups in _IMPORT_RE.findall(content) for m in groups if m]


def _js_symbols(content: str, language: str) -> list[dict[str, Any]]:
    symbols: list[dict[str, Any]] = []
    imports = _imports(content)
    for match in _CLASS_RE.finditer(content):
        start_line = _line_of(content, match.start())
        symbols.append(
            {
                "name": match.group(1),
                "kind": "class",
                "line_start": start_line,
                "line_end": start_line + content[match.start() :].count("{"),
                "signature": f"class {match.group(1)}",
                "language": language,
                "imports": imports,
            }
        )
    for match in _FUNCTION_RE.finditer(content):
        symbols.append(
            {
                "name": match.group(1),
                "kind": "function",
                "line_start": _line_of(content, match.start(1)),
                "line_end": _line_of(content, match.start(1)),
                "signature": f"function {match.group(1)}({match.group(2).strip()})",
                "language": language,
                "imports": imports,
            }
        )
    return symbols


_JAVA_METHOD_RE = re.compile(
    r"^\s*(?:public|private|protected|static|final|synchronized|native|\s)+"
    r"[\w<>\[\],\s]+\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*(?:throws\s+[\w,\s]+)?\{",
    re.MULTILINE,
)


def _brace_symbols(content: str, language: str) -> list[dict[str, Any]]:
    symbols: list[dict[str, Any]] = []
    imports = _imports(content)
    for match in re.finditer(
        r"^\s*(?:public\s+|final\s+|abstract\s+)*class\s+([A-Za-z_$][\w$]*)", content, re.MULTILINE
    ):
        start_line = _line_of(content, match.start())
        symbols.append(
            {
                "name": match.group(1),
                "kind": "class",
                "line_start": start_line,
                "line_end": start_line,
                "signature": f"class {match.group(1)}",
                "language": language,
                "imports": imports,
            }
        )
    if language == "go":
        for match in re.finditer(
            r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_][\w]*)\s*\(([^)]*)\)", content, re.MULTILINE
        ):
            start_line = _line_of(content, match.start())
            symbols.append(
                {
                    "name": match.group(1),
                    "kind": "function",
                    "line_start": start_line,
                    "line_end": start_line,
                    "signature": f"func {match.group(1)}({match.group(2).strip()})",
                    "language": language,
                    "imports": imports,
                }
            )
    else:
        for match in _JAVA_METHOD_RE.finditer(content):
            start_line = _line_of(content, match.start())
            symbols.append(
                {
                    "name": match.group(1),
                    "kind": "function",
                    "line_start": start_line,
                    "line_end": start_line,
                    "signature": f"{match.group(1)}({match.group(2).strip()})",
                    "language": language,
                    "imports": imports,
                }
            )
    return symbols


def _storage_file(workspace_id: uuid_mod.UUID, document: Document) -> Path | None:
    if not document.storage_path:
        return None
    suffix = PurePosixPath(document.storage_path).suffix or ""
    path = get_settings().storage_path / str(workspace_id) / f"{document.id}{suffix}"
    return path if path.exists() else None


async def _rebuild_symbols(
    session: AsyncSession, workspace: Workspace, repo: GithubRepo, source: Source
) -> int:
    await session.execute(
        delete(CodeSymbol).where(
            CodeSymbol.workspace_id == workspace.id,
            CodeSymbol.repo == repo.full_name,
            CodeSymbol.branch == repo.branch,
        )
    )
    documents = (
        (
            await session.execute(
                select(Document).where(
                    Document.workspace_id == workspace.id,
                    Document.source_id == source.id,
                    Document.deleted_at.is_(None),
                    Document.status == "ready",
                )
            )
        )
        .scalars()
        .all()
    )
    count = 0
    for document in documents:
        suffix = PurePosixPath(document.original_filename or document.title).suffix.lower()
        if suffix not in CODE_SUFFIXES:
            continue
        path = _storage_file(workspace.id, document)
        if path is None or path.stat().st_size > MAX_SYMBOL_FILE_BYTES:
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel_path = document.metadata_.get("path") or document.original_filename
        for symbol in extract_symbols(rel_path, content):
            session.add(
                CodeSymbol(
                    workspace_id=workspace.id,
                    document_id=document.id,
                    repo=repo.full_name,
                    branch=repo.branch,
                    commit=repo.head_commit,
                    path=rel_path,
                    name=symbol["name"],
                    kind=symbol["kind"],
                    line_start=symbol["line_start"],
                    line_end=symbol["line_end"],
                    signature=symbol["signature"],
                    language=symbol["language"],
                    imports=symbol["imports"],
                )
            )
            count += 1
    await session.flush()
    return count


async def _source_for_repo(
    session: AsyncSession, workspace: Workspace, repo: GithubRepo
) -> Source | None:
    name = f"sync:git:github:{repo.full_name}@{repo.branch}"[:200]
    return (
        await session.execute(
            select(Source).where(
                Source.workspace_id == workspace.id,
                Source.kind == "connector",
                Source.name == name,
            )
        )
    ).scalar_one_or_none()


async def index_repo(
    session: AsyncSession,
    workspace: Workspace,
    repo: GithubRepo,
    connection: GithubConnection,
    client: GithubClient | None = None,
) -> dict:
    """One incremental index pass: sync the repo, then rebuild its symbols."""
    token = decrypt_secret(connection.credential_encrypted)
    client = client or GithubClient(token)
    source_name = f"github:{repo.full_name}@{repo.branch}"[:200]
    source = (
        await session.execute(
            select(SyncSource).where(
                SyncSource.workspace_id == workspace.id,
                SyncSource.connector == "git",
                SyncSource.name == source_name,
            )
        )
    ).scalar_one_or_none()
    if source is None:
        source = SyncSource(
            workspace_id=workspace.id,
            user_id=connection.user_id,
            connector="git",
            name=source_name,
            config={
                "repo_url": authenticated_clone_url(repo.clone_url, token),
                "branch": repo.branch,
            },
            status="active",
        )
        session.add(source)
        await session.flush()

    job = SyncJob(
        workspace_id=workspace.id, source_id=source.id, kind="sync", status="running", attempt=1
    )
    session.add(job)
    await session.flush()

    repo.index_status = "running"
    await session.commit()
    try:
        stats = await sync_service.run_sync(session, workspace, source, job)
    except Exception as exc:  # noqa: BLE001 - surfaced to the caller via repo status
        job.status = "failed"
        job.error = str(exc)[:500]
        repo.index_status = "error"
        repo.index_detail = str(exc)[:500]
        await session.commit()
        raise

    job.status = "succeeded" if not stats.get("errors") else "succeeded"
    job.progress = 100
    job.detail = {key: value for key, value in stats.items() if key != "errors"}
    revision = str(await _head_commit(client, repo)) if client else ""
    if revision:
        repo.head_commit = revision
    repo.index_status = "indexed"
    repo.index_detail = ""
    repo.last_indexed_at = datetime.now(UTC)

    mapped = await _source_for_repo(session, workspace, repo)
    symbol_count = 0
    if mapped is not None:
        symbol_count = await _rebuild_symbols(session, workspace, repo, mapped)
    repo.index_stats = {
        **{key: value for key, value in stats.items() if key != "errors"},
        "symbols": symbol_count,
        "commit": repo.head_commit,
        "branch": repo.branch,
    }
    await session.commit()
    await session.refresh(source)
    if mapped is not None:
        repo.sync_source_id = source.id
    await session.commit()
    return {"stats": stats, "symbols": symbol_count, "commit": repo.head_commit}


async def _head_commit(client: GithubClient, repo: GithubRepo) -> str:
    try:
        branches = await client.list_branches(repo.full_name)
    except Exception:  # noqa: BLE001 - head commit is best-effort metadata
        return repo.head_commit
    for branch in branches:
        if branch.name == repo.branch:
            return branch.commit
    return repo.head_commit


async def search_symbols(
    session: AsyncSession,
    workspace_id: uuid_mod.UUID,
    query: str,
    *,
    repo: str | None = None,
    kind: str | None = None,
    limit: int = 20,
) -> list[CodeSymbol]:
    statement = select(CodeSymbol).where(CodeSymbol.workspace_id == workspace_id)
    if repo:
        statement = statement.where(CodeSymbol.repo == repo)
    if kind:
        statement = statement.where(CodeSymbol.kind == kind)
    if query.strip():
        statement = statement.where(CodeSymbol.name.ilike(f"%{query.strip()}%"))
    statement = statement.order_by(CodeSymbol.name).limit(min(limit, 100))
    return list((await session.execute(statement)).scalars().all())
