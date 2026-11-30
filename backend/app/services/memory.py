"""Structured memory pipeline: extract, classify, dedup, guard, store.

The pipeline deliberately does not memorise everything a user says: candidates
arrive through :func:`record_memory` and only pass when they are non-trivial,
policy-clean and not duplicates. Sensitive content is never stored; it is
rejected with a reason the caller can show.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MemoryActivity, MemoryConflict, MemoryRecord, MemoryVersion
from app.services.embeddings import embed_texts

CATEGORIES = ("explicit", "project", "conversation", "research", "procedural")
ORIGINS = ("explicit", "chat", "research", "sync", "upload")
STATUSES = ("active", "superseded", "archived", "deleted")

MIN_CONTENT = 8
MAX_CONTENT = 20_000

# Patterns that must never be stored as memory.
_SENSITIVE_PATTERNS = (
    (re.compile(r"\b(?:sk|pk)[-_][A-Za-z0-9]*[-_]?[A-Za-z0-9-]{8,}\b"), "API key"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"), "GitHub token"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\b"), "JWT"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "Card number"),
    (re.compile(r"password\s*[:=]\s*\S+", re.IGNORECASE), "Password"),
    (re.compile(r"\b[A-Fa-f0-9]{32,}\b"), "Hex credential"),
    (
        re.compile(r"\b\d{3}-?\d{2}-?\d{4}\b"),
        "SSN",
    ),
    (
        re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b.*(?:secret|password|token)", re.IGNORECASE),
        "Credential email",
    ),
)

_TRIVIAL = re.compile(r"^(ok|okay|yes|no|thanks|thank you|hi|hello|sure|done)[.!]?$", re.IGNORECASE)


class SensitiveContentError(ValueError):
    """Raised when proposed memory content fails the sensitivity policy."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(f"content rejected: {kind}")


@dataclass
class Candidate:
    content: str
    title: str = ""
    category: str = "explicit"
    origin: str = "explicit"
    project_entity_id: UUID | None = None
    source_document_id: UUID | None = None
    source_run_id: UUID | None = None
    conversation_id: UUID | None = None
    provenance: dict = field(default_factory=dict)
    confidence: float = 1.0
    importance: int = 3
    expires_at: datetime | None = None


def check_sensitive(content: str) -> str | None:
    """Return the sensitivity kind if content must not be stored, else None."""
    for pattern, kind in _SENSITIVE_PATTERNS:
        if pattern.search(content):
            return kind
    return None


def classify(content: str, origin: str = "explicit") -> str:
    """Best-effort category for a candidate from its content and origin."""
    lowered = content.lower()
    procedural = (
        "always",
        "never",
        "prefer",
        "convention",
        "when writing",
        "make sure",
        "remember to",
        "use the following",
        "style",
    )
    if origin == "research":
        return "research"
    if origin == "sync":
        return "project"
    if any(hint in lowered for hint in procedural):
        return "procedural"
    if re.search(r"\b(project|repo|codebase|pipeline|service)\b", lowered):
        return "project"
    if origin == "chat":
        return "conversation"
    return "explicit"


def _title_from(content: str) -> str:
    first_line = content.strip().splitlines()[0].strip()
    return (first_line[:120] + "…") if len(first_line) > 120 else first_line


def _subject_of(content: str) -> str:
    lowered = content.lower()
    for marker in ("uses", "is", "was", "now", "moved to", "switched to", "prefers"):
        idx = lowered.find(marker)
        if idx > 4:
            return content[:idx].strip().rstrip(" ,.")
    return _title_from(content)


async def _find_similar(
    session: AsyncSession,
    workspace_id: UUID,
    content: str,
    embedding: list[float],
    candidate_conflict: bool = False,
) -> MemoryRecord | None:
    """Duplicate detection: lexical normalisation then cosine on candidates."""
    needle = re.sub(r"\s+", " ", content.strip().lower())
    rows = (
        (
            await session.execute(
                select(MemoryRecord).where(
                    MemoryRecord.workspace_id == workspace_id,
                    MemoryRecord.status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    best, best_score = None, 0.0
    for row in rows:
        hay = re.sub(r"\s+", " ", row.content.strip().lower())
        if hay == needle:
            return row
        lexical = _jaccard(set(needle.split()), set(hay.split()))
        cos = _cosine(embedding, row.embedding or [])
        # High lexical overlap means the same fact restated; conflicting
        # statements share most words, so they must NOT be treated as
        # duplicates of each other — they are candidates for a conflict.
        score = max(lexical, cos)
        if score >= 0.92 and score > best_score:
            best, best_score = row, score
        elif (
            best is None
            and candidate_conflict
            and _shares_subject(needle, hay)
            and _values_differ(row.content, content)
        ):
            best, best_score = row, score
    return best


_SUBJECT_SPLIT = re.compile(
    r"\b(?:uses|is|was|now|moved to|switched to|prefers|warms|go|goes|runs|defaults|deploys)\b"
)


def _shares_subject(a: str, b: str) -> bool:
    """Two statements can conflict only if they talk about the same thing.

    Falls back to the opening words when no subject/verb marker matches, so
    plain declarative pairs ("Alerts go to X" / "Alerts go to Y") still count.
    """
    head_a = _SUBJECT_SPLIT.split(a, maxsplit=1)[0].strip()
    head_b = _SUBJECT_SPLIT.split(b, maxsplit=1)[0].strip()
    if not head_a or not head_b:
        return False
    if _jaccard(set(head_a.split()), set(head_b.split())) >= 0.6:
        return True
    opening_a = " ".join(a.split()[:3])
    opening_b = " ".join(b.split()[:3])
    return _jaccard(set(opening_a.split()), set(opening_b.split())) >= 0.66


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


def _values_differ(old: str, new: str) -> bool:
    """A conflict needs genuinely different values, not phrasing noise."""
    o = re.sub(r"\s+", " ", old.strip().lower())
    n = re.sub(r"\s+", " ", new.strip().lower())
    return o != n and _jaccard(set(o.split()), set(n.split())) < 0.9


async def record_memory(
    session: AsyncSession,
    workspace_id: UUID,
    candidate: Candidate,
    *,
    actor_id: UUID | None = None,
    detect_conflicts: bool = True,
) -> tuple[MemoryRecord | None, MemoryConflict | None, str | None]:
    """Run the full ingest pipeline for one candidate.

    Returns ``(record, conflict, rejection_reason)``. On a duplicate the
    existing record's confirmation is bumped instead of storing a copy.
    """
    content = candidate.content.strip()
    if len(content) < MIN_CONTENT:
        return None, None, "too_short"
    if len(content) > MAX_CONTENT:
        return None, None, "too_long"
    if _TRIVIAL.match(content.strip()):
        return None, None, "trivial"
    sensitive = check_sensitive(content)
    if sensitive:
        raise SensitiveContentError(sensitive)

    category = candidate.category
    if category is None or category not in CATEGORIES:
        category = classify(content, candidate.origin)
    (embedding,) = embed_texts([f"{candidate.title}\n{content}"])

    duplicate = await _find_similar(
        session,
        workspace_id,
        content,
        embedding,
        candidate_conflict=detect_conflicts and candidate.origin in ("chat", "explicit"),
    )
    if duplicate is not None:
        if (
            detect_conflicts
            and candidate.origin in ("chat", "explicit")
            and _values_differ(duplicate.content, content)
        ):
            conflict = MemoryConflict(
                workspace_id=workspace_id,
                memory_id=duplicate.id,
                existing_memory_id=duplicate.id,
                subject=_subject_of(content),
                old_value=duplicate.content,
                new_value=content,
                kind="contradiction",
            )
            session.add(conflict)
            session.add(
                MemoryActivity(
                    workspace_id=workspace_id,
                    memory_id=duplicate.id,
                    action="conflict_detected",
                    detail={"new_value": content[:400]},
                    actor_id=actor_id,
                )
            )
            return duplicate, conflict, None
        duplicate.confirmed_count += 1
        duplicate.last_confirmed_at = datetime.now(UTC)
        session.add(
            MemoryActivity(
                workspace_id=workspace_id,
                memory_id=duplicate.id,
                action="confirmed_duplicate",
                detail={},
                actor_id=actor_id,
            )
        )
        return duplicate, None, "duplicate"

    record = MemoryRecord(
        workspace_id=workspace_id,
        user_id=actor_id,
        category=category,
        title=candidate.title or _title_from(content),
        content=content,
        origin=candidate.origin,
        project_entity_id=candidate.project_entity_id,
        source_document_id=candidate.source_document_id,
        source_run_id=candidate.source_run_id,
        conversation_id=candidate.conversation_id,
        provenance=candidate.provenance,
        confidence=candidate.confidence,
        importance=candidate.importance,
        expires_at=candidate.expires_at or _default_expiry(category),
        embedding=embedding,
        confirmed_count=1,
        last_confirmed_at=datetime.now(UTC),
    )
    session.add(record)
    await session.flush()
    session.add(
        MemoryVersion(
            memory_id=record.id,
            version=1,
            content=content,
            summary=_title_from(content),
            provenance=candidate.provenance,
            created_by=actor_id,
        )
    )
    session.add(
        MemoryActivity(
            workspace_id=workspace_id,
            memory_id=record.id,
            action="created",
            detail={"category": category, "origin": candidate.origin},
            actor_id=actor_id,
        )
    )
    return record, None, None


def _default_expiry(category: str) -> datetime | None:
    if category in ("conversation",):
        return datetime.now(UTC) + timedelta(days=180)
    return None


async def update_memory(
    session: AsyncSession,
    record: MemoryRecord,
    *,
    content: str,
    title: str | None = None,
    actor_id: UUID | None = None,
) -> MemoryRecord:
    """Correct a memory in place, snapshotting the previous version."""
    sensitive = check_sensitive(content)
    if sensitive:
        raise SensitiveContentError(sensitive)
    old_version = record.version
    existing = (
        await session.execute(
            select(MemoryVersion).where(
                MemoryVersion.memory_id == record.id,
                MemoryVersion.version == old_version,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.superseded = True
    else:
        session.add(
            MemoryVersion(
                memory_id=record.id,
                version=old_version,
                content=record.content,
                summary=record.title,
                provenance=record.provenance,
                superseded=True,
                created_by=actor_id,
            )
        )
    (embedding,) = embed_texts([f"{title or record.title}\n{content}"])
    record.content = content.strip()
    if title:
        record.title = title
    record.version = old_version + 1
    record.embedding = embedding
    session.add(
        MemoryVersion(
            memory_id=record.id,
            version=record.version,
            content=record.content,
            summary=record.title,
            provenance=record.provenance,
            created_by=actor_id,
        )
    )
    session.add(
        MemoryActivity(
            workspace_id=record.workspace_id,
            memory_id=record.id,
            action="corrected",
            detail={"from_version": old_version, "to_version": record.version},
            actor_id=actor_id,
        )
    )
    return record


async def supersede_memory(
    session: AsyncSession, old: MemoryRecord, new: MemoryRecord, *, actor_id: UUID | None = None
) -> None:
    old.status = "superseded"
    old.superseded_by_id = new.id
    session.add(
        MemoryActivity(
            workspace_id=old.workspace_id,
            memory_id=old.id,
            action="superseded",
            detail={"by": str(new.id)},
            actor_id=actor_id,
        )
    )


async def soft_delete_memory(
    session: AsyncSession, record: MemoryRecord, *, reason: str, actor_id: UUID | None = None
) -> None:
    record.status = "deleted"
    record.deleted_at = datetime.now(UTC)
    session.add(
        MemoryActivity(
            workspace_id=record.workspace_id,
            memory_id=record.id,
            action="deleted",
            detail={"reason": reason},
            actor_id=actor_id,
        )
    )


async def workspace_memory_stats(session: AsyncSession, workspace_id: UUID) -> dict:
    rows = (
        await session.execute(
            select(MemoryRecord.category, func.count())
            .where(MemoryRecord.workspace_id == workspace_id, MemoryRecord.status != "deleted")
            .group_by(MemoryRecord.category)
        )
    ).all()
    by_category = {category: count for category, count in rows}
    pending = (
        await session.execute(
            select(func.count())
            .select_from(MemoryConflict)
            .where(MemoryConflict.workspace_id == workspace_id, MemoryConflict.status == "pending")
        )
    ).scalar()
    return {
        "total": sum(by_category.values()),
        "by_category": by_category,
        "pending_conflicts": int(pending or 0),
    }


async def search_workspace(
    session: AsyncSession, workspace_id: UUID, query: str, *, limit: int = 20
) -> list[MemoryRecord]:
    pattern = f"%{query.strip()}%"
    return list(
        (
            await session.execute(
                select(MemoryRecord)
                .where(
                    MemoryRecord.workspace_id == workspace_id,
                    MemoryRecord.status == "active",
                    or_(MemoryRecord.content.ilike(pattern), MemoryRecord.title.ilike(pattern)),
                )
                .order_by(MemoryRecord.updated_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
