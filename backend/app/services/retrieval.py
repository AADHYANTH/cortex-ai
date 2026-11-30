"""Hybrid retrieval over PostgreSQL full-text search and pgvector.

Pipeline: query plan → permission-scoped keyword and/or vector candidate
generation → score fusion (RRF or weighted) → optional reranking → snippets
with highlights. Every branch joins the same :func:`accessible_document_ids`
subquery, so permissions are part of the SQL, not a post-filter.
"""

import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from uuid import UUID

from sqlalchemy import and_, case, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.metrics import incr, observe_duration
from app.models import Chunk, Document, Source, Space
from app.services.embeddings import embed_texts
from app.services.model_config import EmbeddingConfig, LLMConfig, embedding_config
from app.services.permissions import accessible_document_ids
from app.services.query import QueryPlan, build_plan, keyword_query_terms
from app.services.rerank import lexical_rerank, llm_rerank

RRF_K = 60
_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")
MAX_LIMIT = 50


@dataclass
class SearchFilters:
    document_ids: list[UUID] | None = None
    space_ids: list[UUID] | None = None
    source_ids: list[UUID] | None = None
    mime_types: list[str] | None = None
    heading: str | None = None
    tags: list[str] | None = None
    created_after: datetime | None = None
    created_before: datetime | None = None
    # Research sessions default to workspace-visible sources: a restricted
    # source only contributes when it was selected explicitly.
    include_restricted_sources: bool = True


@dataclass
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    document_title: str
    mime_type: str
    ordinal: int
    content: str
    heading_path: str
    page_from: int | None = None
    page_to: int | None = None
    line_from: int | None = None
    line_to: int | None = None
    score: float = 0.0
    vector_score: float | None = None
    keyword_score: float | None = None
    rerank_score: float | None = None
    snippet: str = ""
    highlights: list[str] = field(default_factory=list)
    space_id: UUID | None = None
    space_name: str | None = None
    source_id: UUID | None = None
    source_name: str | None = None
    matched_by: list[str] = field(default_factory=list)

    @property
    def location(self) -> str:
        if self.page_from:
            return f"p. {self.page_from}" + (
                f"-{self.page_to}" if self.page_to and self.page_to != self.page_from else ""
            )
        if self.line_from:
            return f"L{self.line_from}" + (f"-{self.line_to}" if self.line_to else "")
        return f"chunk {self.ordinal + 1}"


@dataclass
class RetrievalResult:
    results: list[RetrievedChunk]
    plan: QueryPlan
    mode: str
    fusion: str
    timings: dict
    candidates: int = 0
    stale_documents: int = 0
    note: str = ""


def citation_payload(result: RetrievedChunk, marker: int) -> dict:
    return {
        "marker": marker,
        "chunk_id": str(result.chunk_id),
        "document_id": str(result.document_id),
        "document_title": result.document_title,
        "heading_path": result.heading_path,
        "page": result.page_from,
        "page_to": result.page_to,
        "line_from": result.line_from,
        "line_to": result.line_to,
        "space": result.space_name,
        "source": result.source_name,
        "snippet": result.snippet,
        "score": round(result.score, 6),
    }


def _escaped_terms(text: str) -> list[str]:
    terms = {t.lower() for t in _WORD_RE.findall(text or "") if len(t) > 2}
    return sorted(terms, key=len, reverse=True)


def highlight_text(content: str, terms: list[str], max_len: int = 340) -> tuple[str, list[str]]:
    """Return a window around the densest match with ``<mark>`` tags and the
    matched fragments for the UI."""
    if not content:
        return "", []
    lowered = content.lower()
    best_pos, best_hits = 0, -1
    window = min(max_len, max(len(content), 1))
    step = max(window // 3, 1)
    if len(content) <= window:
        positions = [0]
    else:
        positions = list(range(0, max(1, len(content) - window + 1), step))
    for pos in positions:
        fragment = lowered[pos : pos + window]
        hits = sum(fragment.count(term) for term in terms)
        if hits > best_hits:
            best_hits, best_pos = hits, pos
    raw = content[best_pos : best_pos + window]
    prefix = "…" if best_pos > 0 else ""
    suffix = "…" if best_pos + window < len(content) else ""
    escaped = escape(raw)
    fragments: list[str] = []
    for term in terms:
        pattern = re.compile(rf"(?<![A-Za-z0-9])({re.escape(escape(term))})(?![A-Za-z0-9])", re.I)
        escaped = pattern.sub(r"<mark>\1</mark>", escaped)
        for match in pattern.finditer(escape(raw)):
            start = max(0, match.start() - 60)
            fragments.append(escape(raw)[start : match.end() + 80].strip())
    return f"{prefix}{escaped}{suffix}", fragments[:3]


def make_snippet(content: str, query: str, max_len: int = 320) -> str:
    snippet, _ = highlight_text(content, _escaped_terms(query), max_len)
    return snippet


def apply_filters(stmt, filters: SearchFilters):
    if filters.document_ids:
        stmt = stmt.where(Document.id.in_(filters.document_ids))
    if filters.space_ids:
        stmt = stmt.where(Document.space_id.in_(filters.space_ids))
    if filters.source_ids:
        stmt = stmt.where(Document.source_id.in_(filters.source_ids))
    if filters.mime_types:
        stmt = stmt.where(Document.mime_type.in_(filters.mime_types))
    if filters.heading:
        stmt = stmt.where(Chunk.heading_path.ilike(f"%{filters.heading}%"))
    if filters.created_after:
        stmt = stmt.where(Document.created_at >= filters.created_after)
    if filters.created_before:
        stmt = stmt.where(Document.created_at <= filters.created_before)
    for tag in filters.tags or []:
        stmt = stmt.where(Chunk.metadata_["tags"].contains([tag]))
    if not filters.include_restricted_sources:
        explicit = list(filters.source_ids or [])
        stmt = stmt.where(
            or_(
                Document.source_id.is_(None),
                Document.source_id.in_(explicit),
                and_(
                    Source.access_scope == "workspace",
                    Source.is_approved.is_(True),
                    Source.deleted_at.is_(None),
                ),
            )
        )
    return stmt


def _base_query(user_id: UUID, workspace_id: UUID, filters: SearchFilters):
    return apply_filters(
        select(
            Chunk,
            Document.title,
            Document.mime_type,
            Document.space_id,
            Space.name,
            Document.source_id,
            Source.name,
        )
        .join(Document, Document.id == Chunk.document_id)
        .outerjoin(Space, Space.id == Document.space_id)
        .outerjoin(Source, Source.id == Document.source_id)
        .where(
            Chunk.workspace_id == workspace_id,
            Chunk.document_id.in_(accessible_document_ids(user_id, workspace_id)),
        ),
        filters,
    )


def _row_to_chunk(row) -> RetrievedChunk:
    chunk = row[0]
    return RetrievedChunk(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        document_title=row[1],
        mime_type=row[2],
        ordinal=chunk.ordinal,
        content=chunk.content,
        heading_path=chunk.heading_path,
        page_from=chunk.page_from,
        page_to=chunk.page_to,
        line_from=chunk.line_from,
        line_to=chunk.line_to,
        space_id=row[3],
        space_name=row[4],
        source_id=row[5],
        source_name=row[6],
    )


def _tsquery(plan: QueryPlan):
    web = func.websearch_to_tsquery("english", plan.search_text)
    terms = keyword_query_terms(plan)
    if not terms:
        return web
    expanded = func.to_tsquery("english", " | ".join(terms))
    return web.op("||")(expanded)


async def _keyword_candidates(
    session: AsyncSession,
    user_id: UUID,
    workspace_id: UUID,
    plan: QueryPlan,
    filters: SearchFilters,
    limit: int,
) -> tuple[dict[UUID, tuple[RetrievedChunk, float, int]], str | None]:
    tsquery = _tsquery(plan)
    rank = func.ts_rank_cd(Chunk.tsv, tsquery).label("rank")
    terms = keyword_query_terms(plan)
    coverage = None
    if terms:
        # A chunk matching two query terms outranks one that repeats a single
        # common word; ts_rank alone rewards frequency inside long documents.
        coverage = sum(
            case(
                (Chunk.tsv.op("@@")(func.to_tsquery("english", term)), 1),
                else_=0,
            )
            for term in terms
        ).label("coverage")
    stmt = (
        _base_query(user_id, workspace_id, filters)
        .add_columns(rank)
        .where(Chunk.tsv.op("@@")(tsquery))
    )
    if coverage is not None:
        stmt = stmt.add_columns(coverage).order_by(coverage.desc(), rank.desc())
    else:
        stmt = stmt.order_by(rank.desc())
    stmt = stmt.limit(limit)
    rows = (await session.execute(stmt)).all()
    note = None
    if not rows:
        # tsquery produced no hits (all stopwords or unusual tokens): a bounded
        # substring fallback keeps short factual lookups working.
        terms = keyword_query_terms(plan)[:3]
        if terms:
            stmt = (
                _base_query(user_id, workspace_id, filters)
                .add_columns(literal(0.05).label("rank"))
                .where(or_(*[Chunk.content.ilike(f"%{t}%") for t in terms]))
                .limit(limit)
            )
            rows = (await session.execute(stmt)).all()
            note = "keyword fallback: substring match"
    found: dict[UUID, tuple[RetrievedChunk, float, int]] = {}
    for position, row in enumerate(rows, start=1):
        chunk = _row_to_chunk(row)
        chunk.keyword_score = float(row.rank or 0.0)
        found[chunk.chunk_id] = (chunk, chunk.keyword_score, position)
    return found, note


async def _vector_candidates(
    session: AsyncSession,
    user_id: UUID,
    workspace_id: UUID,
    plan: QueryPlan,
    filters: SearchFilters,
    limit: int,
    config: EmbeddingConfig,
) -> tuple[dict[UUID, tuple[RetrievedChunk, float, int]], int]:
    vector = embed_texts([plan.search_text], config)[0]
    distance = Chunk.embedding.cosine_distance(vector).label("distance")
    stale = Document.metadata_["embedding_model"].astext.isnot(None) & (
        Document.metadata_["embedding_model"].astext != config.id
    )
    stmt = (
        _base_query(user_id, workspace_id, filters)
        .add_columns(distance)
        .where(Chunk.embedding.is_not(None), ~stale)
        .order_by(distance.asc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    stale_count = (
        await session.execute(
            select(func.count(Document.id)).where(
                Document.workspace_id == workspace_id,
                Document.metadata_["embedding_model"].astext.isnot(None),
                Document.metadata_["embedding_model"].astext != config.id,
                Document.deleted_at.is_(None),
            )
        )
    ).scalar_one()
    found: dict[UUID, tuple[RetrievedChunk, float, int]] = {}
    for position, row in enumerate(rows, start=1):
        chunk = _row_to_chunk(row)
        similarity = max(0.0, 1.0 - float(row[-1]))
        chunk.vector_score = similarity
        found[chunk.chunk_id] = (chunk, similarity, position)
    return found, int(stale_count or 0)


def _minmax(values: list[float]) -> list[float]:
    if not values:
        return []
    low, high = min(values), max(values)
    if high - low < 1e-9:
        return [1.0 for _ in values]
    return [(v - low) / (high - low) for v in values]


def fuse(
    keyword: dict[UUID, tuple[RetrievedChunk, float, int]],
    vector: dict[UUID, tuple[RetrievedChunk, float, int]],
    *,
    method: str = "rrf",
    vector_weight: float = 0.6,
    keyword_weight: float = 0.4,
) -> list[RetrievedChunk]:
    """Fuse the two ranked lists into one scored list."""
    ids = list(dict.fromkeys(list(keyword) + list(vector)))
    chunks: dict[UUID, RetrievedChunk] = {}
    for chunk_id in ids:
        if chunk_id in vector:
            chunks[chunk_id] = vector[chunk_id][0]
            chunks[chunk_id].matched_by = ["vector"]
        else:
            chunks[chunk_id] = keyword[chunk_id][0]
            chunks[chunk_id].matched_by = ["keyword"]
        if chunk_id in vector and chunk_id in keyword:
            chunks[chunk_id].keyword_score = keyword[chunk_id][1]
            chunks[chunk_id].vector_score = vector[chunk_id][1]
            chunks[chunk_id].matched_by = ["keyword", "vector"]

    if method == "weighted":
        vector_norm = dict(
            zip(vector.keys(), _minmax([v[1] for v in vector.values()]), strict=False)
        )
        keyword_norm = dict(
            zip(keyword.keys(), _minmax([k[1] for k in keyword.values()]), strict=False)
        )
        for chunk_id, chunk in chunks.items():
            chunk.score = vector_weight * vector_norm.get(
                chunk_id, 0.0
            ) + keyword_weight * keyword_norm.get(chunk_id, 0.0)
    else:
        for chunk_id, chunk in chunks.items():
            score = 0.0
            if chunk_id in vector:
                score += 1.0 / (RRF_K + vector[chunk_id][2])
            if chunk_id in keyword:
                score += 1.0 / (RRF_K + keyword[chunk_id][2])
            chunk.score = score
        top = max((c.score for c in chunks.values()), default=1.0) or 1.0
        for chunk in chunks.values():
            chunk.score = chunk.score / top
    return sorted(chunks.values(), key=lambda c: c.score, reverse=True)


async def search(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID,
    query: str,
    filters: SearchFilters | None = None,
    limit: int | None = None,
    mode: str = "hybrid",
    *,
    plan: QueryPlan | None = None,
    fusion: str = "rrf",
    rerank: str = "off",
    llm_config: LLMConfig | None = None,
    embedding: EmbeddingConfig | None = None,
) -> RetrievalResult:
    settings = get_settings()
    filters = filters or SearchFilters()
    limit = max(1, min(limit or settings.retrieval_top_k, MAX_LIMIT))
    candidates = max(settings.retrieval_candidates, limit * 4)
    plan = plan or build_plan(query)
    if not plan.search_text.strip():
        return RetrievalResult([], plan, mode, fusion, {})

    config = embedding or embedding_config(None)
    timings: dict[str, int] = {}
    keyword: dict = {}
    vector: dict = {}
    stale = 0
    notes: list[str] = []

    if mode in {"hybrid", "keyword"}:
        started = time.perf_counter()
        keyword, note = await _keyword_candidates(
            session, user_id, workspace_id, plan, filters, candidates
        )
        timings["keyword_ms"] = int((time.perf_counter() - started) * 1000)
        if note:
            notes.append(note)
    if mode in {"hybrid", "vector"}:
        started = time.perf_counter()
        try:
            vector, stale = await _vector_candidates(
                session, user_id, workspace_id, plan, filters, candidates, config
            )
        except Exception as exc:  # embedding provider down: keyword still works
            notes.append(f"vector branch unavailable: {type(exc).__name__}")
        timings["vector_ms"] = int((time.perf_counter() - started) * 1000)

    if mode == "keyword":
        fused = fuse(keyword, {}, method=fusion)
    elif mode == "vector":
        fused = fuse({}, vector, method=fusion)
    else:
        fused = fuse(
            keyword,
            vector,
            method=fusion,
            vector_weight=settings.hybrid_vector_weight,
            keyword_weight=settings.hybrid_keyword_weight,
        )

    started = time.perf_counter()
    if rerank != "off" and fused:
        pool = fused[: max(limit * 3, 24)]
        if rerank == "llm" and llm_config and llm_config.enabled:
            outcome = await llm_rerank(llm_config, plan.search_text, pool, limit)
        else:
            outcome = lexical_rerank(plan.search_text, pool, limit)
        fused = outcome.results
        if outcome.note:
            notes.append(outcome.note)
        timings["rerank_method_" + outcome.method] = 0
    timings["rerank_ms"] = int((time.perf_counter() - started) * 1000)

    results = fused[:limit]
    terms = _escaped_terms(plan.search_text + " " + " ".join(plan.expansions))
    for result in results:
        result.snippet, result.highlights = highlight_text(result.content, terms)
    observe_duration(
        "retrieval_duration_seconds",
        sum(timings.values()) / 1000,
        {"mode": mode},
    )
    incr("retrieval_total", mode=mode)

    return RetrievalResult(
        results=results,
        plan=plan,
        mode=mode,
        fusion=fusion,
        timings=timings,
        candidates=len(fused),
        stale_documents=stale,
        note="; ".join(notes),
    )
