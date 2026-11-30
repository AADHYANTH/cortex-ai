"""Source sync engine: connectors, incremental indexing, deletion propagation.

Connectors enumerate items (files, git blobs) as ``(item_key, bytes, meta)``
triples; the engine diffs them against :class:`SyncItemState` by content hash
so unchanged content is never re-parsed or re-embedded. Every completed run
records a :class:`SourceSnapshot`; every deletion writes a
:class:`DeletionTombstone` so a stale queued job cannot resurrect content.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import (
    DeletionTombstone,
    Document,
    DocumentVersion,
    Source,
    SourceSnapshot,
    SyncItemState,
    SyncJob,
    SyncSource,
    Workspace,
)
from app.services.ingestion import (
    DuplicateDocument,
    IngestRejected,
    delete_document,
    ensure_default_space,
    ingest_upload,
)

_TEXT_SUFFIXES = {
    ".md",
    ".markdown",
    ".txt",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".sql",
    ".html",
    ".css",
    ".rst",
    ".csv",
    ".log",
}

_SENSITIVE_NAMES = (".env", ".env.local", "id_rsa", "credentials", ".git-credentials")

DEFAULT_MAX_FILE_MB = 20


class SyncError(Exception):
    pass


@dataclass
class Item:
    key: str
    data: bytes
    revision: str = ""
    metadata: dict | None = None


class Connector:
    """Base for connectors: enumerate items as (key, bytes, meta) triples."""

    def __init__(self, source: SyncSource) -> None:
        self.source = source
        self.config = source.config or {}

    def list_items(self) -> tuple[list[Item], dict]:
        # Unknown connector kinds are rejected at registration; reaching this
        # means a new connector subclass forgot to override list_items.
        raise SyncError(f"connector {self.source.connector} cannot list items")

    def cleanup(self) -> None:  # temp dirs etc.
        return None


def _hidden(name: str) -> bool:
    return name.startswith(".")


def _sensitive(rel: str) -> bool:
    parts = Path(rel).parts
    return any(p in _SENSITIVE_NAMES for p in parts) or _hidden(Path(rel).name)


def _require_allowed_root(root: Path) -> None:
    """Folder sync may only read the storage tree, the system temp dir (tests,
    ad-hoc archives) or roots explicitly allow-listed via SYNC_FOLDER_ROOTS."""
    cfg = get_settings()
    allowed = [cfg.storage_dir.resolve(), Path(tempfile.gettempdir()).resolve()]
    allowed += [
        Path(p).expanduser().resolve() for p in cfg.sync_folder_roots.split(",") if p.strip()
    ]
    if not any(root == base or base in root.parents for base in allowed):
        raise SyncError(f"folder root is outside the allowed sync roots: {root}")


class FolderConnector(Connector):
    """Syncs a server-side folder. On a cloud deployment the folder lives on
    the server (mounted volume or uploaded archive) — never the user's own
    machine, which we cannot reach."""

    def list_items(self) -> tuple[list[Item], dict]:
        root = Path(self.config.get("root", "")).expanduser().resolve()
        _require_allowed_root(root)
        if not root.is_dir():
            raise SyncError(f"folder not found: {root}")
        max_mb = float(self.config.get("max_file_mb", DEFAULT_MAX_FILE_MB))
        include = set(self.config.get("include", []) or [])
        exclude = set(self.config.get("exclude", []) or [])
        follow = bool(self.config.get("follow_symlinks", False))
        allow_hidden = bool(self.config.get("allow_hidden", False))

        items: list[Item] = []
        scanned = 0
        for path in sorted(root.rglob("*")):
            scanned += 1
            rel = path.relative_to(root).as_posix()
            if path.is_symlink() and not follow:
                continue
            if not path.is_file():
                continue
            if any(seg in exclude for seg in path.parts):
                continue
            if _hidden(path.name) and not allow_hidden:
                continue
            if _sensitive(rel):
                continue
            if path.suffix.lower() not in _TEXT_SUFFIXES and (
                not include or f"*{path.suffix}" not in include
            ):
                continue
            try:
                if path.stat().st_size > max_mb * 1024 * 1024:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            items.append(Item(key=rel, data=data, metadata={"path": rel}))
        return items, {"root": str(root), "scanned": scanned}


class GitConnector(Connector):
    """Shallow-clones a repository (over https) and syncs its text files."""

    def __init__(self, source: SyncSource) -> None:
        super().__init__(source)
        self._tmp: str | None = None

    def _clone(self) -> Path:
        url = self.config.get("repo_url", "")
        if not url.startswith("https://"):
            raise SyncError("only https git URLs are supported")
        branch = self.config.get("branch") or None
        self._tmp = tempfile.mkdtemp(prefix="cortex-git-")
        cmd = ["git", "clone", "--depth", "1"]
        if branch:
            cmd += ["--branch", branch]
        cmd += [url, self._tmp]
        result = subprocess.run(cmd, capture_output=True, timeout=600, check=False)  # noqa: S603 - fixed argv, no shell
        if result.returncode != 0:
            raise SyncError(f"git clone failed: {result.stderr.decode(errors='ignore')[:300]}")
        head = subprocess.run(
            ["git", "-C", self._tmp, "rev-parse", "HEAD"],
            capture_output=True,
            check=False,
        )
        self.revision = head.stdout.decode().strip()
        return Path(self._tmp)

    revision: str = ""

    def list_items(self) -> tuple[list[Item], dict]:
        root = self._clone()
        items: list[Item] = []
        allow_hidden = bool(self.config.get("allow_hidden", False))
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if rel.startswith(".git/"):
                continue
            if path.is_symlink():
                continue
            if not path.is_file():
                continue
            if _hidden(path.name) and not allow_hidden:
                continue
            if _sensitive(rel):
                continue
            if path.suffix.lower() not in _TEXT_SUFFIXES:
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if len(data) > DEFAULT_MAX_FILE_MB * 1024 * 1024:
                continue
            items.append(Item(key=rel, data=data, revision=self.revision, metadata={"path": rel}))
        return items, {"repo": self.config.get("repo_url", ""), "revision": self.revision}

    def cleanup(self) -> None:
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None


def connector_for(source: SyncSource) -> Connector:
    if source.connector == "folder":
        return FolderConnector(source)
    if source.connector == "git":
        return GitConnector(source)
    raise SyncError(f"unknown connector: {source.connector}")


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def _ensure_source(session: AsyncSession, workspace: Workspace, source: SyncSource) -> Source:
    """Each SyncSource maps onto a normal approved Source for retrieval."""
    if source_id := getattr(source, "_cortex_source_id", None):
        existing = await session.get(Source, source_id)
        if existing is not None:
            return existing
    name = f"sync:{source.connector}:{source.name}"[:200]
    existing = (
        await session.execute(
            select(Source).where(
                Source.workspace_id == workspace.id,
                Source.kind == "connector",
                Source.name == name,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = Source(
            workspace_id=workspace.id,
            kind="connector",
            name=name,
            config={"sync_source_id": str(source.id)},
            is_approved=True,
        )
        session.add(existing)
        await session.flush()
    source._cortex_source_id = existing.id  # noqa: SLF001 - in-process cache
    return existing


async def _index_item(
    session: AsyncSession,
    workspace: Workspace,
    source: SyncSource,
    src: Source,
    space_id,
    item: Item,
) -> tuple[Document, str]:
    """Create or version one document from an item. Returns (document, action)."""
    digest = content_hash(item.data)
    state = (
        await session.execute(
            select(SyncItemState).where(
                SyncItemState.source_id == source.id,
                SyncItemState.item_key == item.key,
            )
        )
    ).scalar_one_or_none()

    if state is not None and state.content_hash == digest and state.state == "synced":
        document = await session.get(Document, state.document_id)
        if document is not None and document.deleted_at is None:
            return document, "unchanged"

    if state is not None and state.document_id:
        old_doc = await session.get(Document, state.document_id)
        if old_doc is not None and old_doc.deleted_at is None:
            await _retire_version(old_doc, digest, item.revision)
            await delete_document(session, old_doc, workspace.owner_id, ip="sync")

    try:
        document = await ingest_upload(
            session,
            workspace.id,
            source.user_id,
            filename=Path(item.key).name,
            content_type="text/plain",
            data=item.data,
            title=Path(item.key).stem,
            source_id=src.id,
            space_id=space_id,
            ip="sync",
            metadata=dict(item.metadata or {}),
        )
    except DuplicateDocument:
        document = (
            await session.execute(
                select(Document).where(
                    Document.workspace_id == workspace.id,
                    Document.content_hash == digest,
                    Document.deleted_at.is_(None),
                )
            )
        ).scalar_one()
    except IngestRejected as exc:
        raise SyncError(f"{item.key}: {exc}") from exc

    is_new = state is None
    await _record_version(document, digest, item.revision)
    if state is None:
        state = SyncItemState(source_id=source.id, item_key=item.key)
        session.add(state)
    state.content_hash = digest
    state.document_id = document.id
    state.last_seen_commit = item.revision
    state.size = len(item.data)
    state.state = "synced"
    state.updated_at = datetime.now(UTC)
    return document, ("added" if is_new else "changed")


async def _record_version(document: Document, digest: str, revision: str) -> None:
    session_rows = (
        (
            await _current_session.execute(
                select(DocumentVersion).where(DocumentVersion.document_id == document.id)
            )
        )
        .scalars()
        .all()
        if _current_session is not None
        else []
    )
    next_version = max((v.version for v in session_rows), default=0) + 1
    for row in session_rows:
        row.is_current = False
    _current_session.add(
        DocumentVersion(
            document_id=document.id,
            version=next_version,
            content_hash=digest,
            revision=revision,
            summary=document.title[:400],
            byte_size=document.byte_size or 0,
            is_current=True,
        )
    )


# The version helpers need the request-scoped session; the sync engine stores
# it while a run is active so the ingestion callbacks can use it.
_current_session: AsyncSession | None = None


async def _retire_version(document: Document, digest: str, revision: str) -> None:
    if _current_session is None:
        return
    rows = (
        (
            await _current_session.execute(
                select(DocumentVersion).where(DocumentVersion.document_id == document.id)
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.is_current = False


async def run_sync(
    session: AsyncSession,
    workspace: Workspace,
    source: SyncSource,
    job: SyncJob,
) -> dict:
    """One sync pass. Locking is enforced by the caller (job runner)."""
    global _current_session
    _current_session = session
    connector = connector_for(source)
    stats = {"added": 0, "changed": 0, "unchanged": 0, "deleted": 0, "renamed": 0, "errors": []}
    try:
        items, meta = connector.list_items()
    except SyncError:
        connector.cleanup()
        raise
    revision = getattr(connector, "revision", "") or str(
        content_hash(b"".join(i.data[:4096] for i in items))[:12]
    )

    space = await ensure_default_space(session, workspace.id)
    src = await _ensure_source(session, workspace, source)
    await session.flush()

    seen_keys: set[str] = set()
    total = len(items)
    for n, item in enumerate(items):
        if job.cancel_requested:
            job.status = "cancelled"
            job.finished_at = datetime.now(UTC)
            await session.commit()
            return stats | {"cancelled": True}
        if item.key in seen_keys:
            continue
        seen_keys.add(item.key)
        try:
            _doc, action = await _index_item(session, workspace, source, src, space.id, item)
            stats[action if action in ("added", "changed", "unchanged") else "added"] += 1
        except SyncError as exc:
            stats["errors"].append(str(exc)[:300])
        job.progress = int((n + 1) / max(total, 1) * 100)

    # deletions: items previously synced but no longer present
    states = (
        (
            await session.execute(
                select(SyncItemState).where(
                    SyncItemState.source_id == source.id,
                    SyncItemState.state == "synced",
                )
            )
        )
        .scalars()
        .all()
    )
    for state in states:
        if state.item_key not in seen_keys:
            state.state = "deleted"
            stats["deleted"] += 1
            document = await session.get(Document, state.document_id) if state.document_id else None
            if document is not None and document.deleted_at is None:
                await delete_document(session, document, workspace.owner_id, ip="sync")
                session.add(
                    DeletionTombstone(
                        workspace_id=workspace.id,
                        resource_type="document",
                        resource_id=document.id,
                        reason=f"sync:{source.id}",
                    )
                )

    session.add(
        SourceSnapshot(
            source_id=source.id,
            job_id=job.id,
            revision=revision[:64],
            added=stats["added"],
            changed=stats["changed"],
            deleted=stats["deleted"],
            renamed=stats["renamed"],
            summary=meta | {"errors": stats["errors"][:10]},
        )
    )
    source.checkpoint = {"revision": revision[:64], "at": datetime.now(UTC).isoformat()}
    source.last_synced_at = datetime.now(UTC)
    source.status = "active" if not stats["errors"] else "error"
    source.status_detail = "; ".join(stats["errors"][:3])
    await session.commit()
    return stats
