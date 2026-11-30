import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=120)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    workspace_id: uuid.UUID
    workspace_name: str

    model_config = {"from_attributes": True}


class DocumentOut(BaseModel):
    id: uuid.UUID
    title: str
    original_filename: str
    mime_type: str
    byte_size: int
    page_count: int
    status: str
    error: str | None = None
    metadata: dict = Field(default_factory=dict)
    chunk_count: int = 0
    created_at: datetime
    updated_at: datetime


class ChunkOut(BaseModel):
    id: uuid.UUID
    ordinal: int
    content: str
    heading_path: str
    page_from: int | None
    page_to: int | None
    line_from: int | None
    line_to: int | None
    token_count: int


class SearchFiltersIn(BaseModel):
    document_ids: list[uuid.UUID] | None = None
    space_ids: list[uuid.UUID] | None = None
    source_ids: list[uuid.UUID] | None = None
    mime_types: list[str] | None = None
    heading: str | None = Field(default=None, max_length=400)
    tags: list[str] | None = None
    created_after: datetime | None = None
    created_before: datetime | None = None


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    mode: Literal["hybrid", "vector", "keyword"] = "hybrid"
    fusion: Literal["rrf", "weighted"] = "rrf"
    rerank: Literal["off", "lexical", "llm"] = "off"
    expand: bool = True
    filters: SearchFiltersIn | None = None
    limit: int = Field(default=8, ge=1, le=30)


class SearchHit(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    mime_type: str
    ordinal: int
    heading_path: str
    page_from: int | None
    page_to: int | None = None
    line_from: int | None
    line_to: int | None
    location: str = ""
    space_id: uuid.UUID | None = None
    space_name: str | None = None
    source_id: uuid.UUID | None = None
    source_name: str | None = None
    score: float
    vector_score: float | None
    keyword_score: float | None
    rerank_score: float | None = None
    snippet: str
    highlights: list[str] = []
    matched_by: list[str] = []


class SearchResponse(BaseModel):
    query: str
    mode: str
    fusion: str
    total: int
    took_ms: int
    results: list[SearchHit]
    plan: dict = {}
    timings: dict = {}
    candidates: int = 0
    stale_documents: int = 0
    note: str = ""


class ChatRequest(BaseModel):
    question: str = Field(min_length=2, max_length=4000)
    conversation_id: uuid.UUID | None = None
    filters: SearchFiltersIn | None = None
    mode: Literal["hybrid", "vector", "keyword"] = "hybrid"
    fusion: Literal["rrf", "weighted"] = "rrf"
    rerank: Literal["off", "lexical", "llm"] = "off"
    limit: int = Field(default=8, ge=1, le=20)


class CitationOut(BaseModel):
    marker: int
    chunk_id: str
    document_id: str
    document_title: str
    heading_path: str = ""
    page: int | None = None
    page_to: int | None = None
    line_from: int | None = None
    line_to: int | None = None
    snippet: str = ""
    score: float = 0.0


class ChatResponse(BaseModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    answer: str
    mode: str
    model: str | None
    citations: list[CitationOut]
    degraded_reason: str | None = None
    latency_ms: int
    audit: dict = {}
    plan: dict = {}
    trace_id: str = ""
    insufficient_evidence: bool = False
    usage: dict = {}
    timings: dict = {}


class MessageOut(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    citations: list[dict]
    mode: str
    created_at: datetime


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class MemoryIn(BaseModel):
    content: str = Field(min_length=3, max_length=2000)


class MemoryOut(BaseModel):
    id: uuid.UUID
    content: str
    is_active: bool
    created_at: datetime


# --- Phase 6: memory records -------------------------------------------------


class MemoryRecordIn(BaseModel):
    content: str = Field(min_length=8, max_length=20000)
    title: str = ""
    category: str | None = None
    origin: str = "explicit"
    project_entity_id: uuid.UUID | None = None
    source_document_id: uuid.UUID | None = None
    source_run_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    provenance: dict = {}
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    importance: int = Field(default=3, ge=1, le=5)


class MemoryRecordUpdate(BaseModel):
    content: str = Field(min_length=8, max_length=20000)
    title: str | None = None


class MemoryRecordOut(BaseModel):
    id: uuid.UUID
    category: str
    title: str
    content: str
    origin: str
    status: str
    confidence: float
    importance: int
    provenance: dict
    version: int
    confirmed_count: int
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None = None
    superseded_by_id: uuid.UUID | None = None


class MemorySearchOut(BaseModel):
    query: str
    results: list[MemoryRecordOut]


class MemoryVersionOut(BaseModel):
    id: uuid.UUID
    version: int
    content: str
    summary: str
    superseded: bool
    created_at: datetime


class MemoryConflictOut(BaseModel):
    id: uuid.UUID
    memory_id: uuid.UUID
    existing_memory_id: uuid.UUID
    subject: str
    old_value: str
    new_value: str
    kind: str
    status: str
    resolution: str
    created_at: datetime
    resolved_at: datetime | None = None


class MemoryConflictResolve(BaseModel):
    resolution: Literal["supersede", "keep_both", "keep_existing", "replace"]
    content: str | None = None


class MemoryActivityOut(BaseModel):
    id: uuid.UUID
    memory_id: uuid.UUID | None
    action: str
    detail: dict
    created_at: datetime


class MemoryStatsOut(BaseModel):
    total: int
    by_category: dict
    pending_conflicts: int


class StatsOut(BaseModel):
    documents: int
    chunks: int
    entities: int
    conversations: int
    sources: int
    storage_bytes: int
    last_ingested_at: datetime | None


class SpaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    is_private: bool = False


class SpaceOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    description: str
    is_private: bool
    document_count: int = 0
    granted_user_ids: list[uuid.UUID] = []
    created_at: datetime


class GrantIn(BaseModel):
    user_id: uuid.UUID


class SourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["upload", "repository", "url", "folder"] = "upload"
    access_scope: Literal["workspace", "restricted"] = "workspace"


class SourceScopeIn(BaseModel):
    access_scope: Literal["workspace", "restricted"]


class ModelSettingsIn(BaseModel):
    embedding: dict | None = None
    llm: dict | None = None


class EvalQuestionIn(BaseModel):
    id: str
    question: str
    expected_document_titles: list[str] = []
    expected_terms: list[str] = []
    answerable: bool = True
    forbidden_document_titles: list[str] = []


class EvalRequest(BaseModel):
    dataset: str = Field(default="inline", max_length=120)
    mode: Literal["hybrid", "vector", "keyword"] = "hybrid"
    fusion: Literal["rrf", "weighted"] = "rrf"
    rerank: Literal["off", "lexical", "llm"] = "off"
    k: int = Field(default=10, ge=1, le=30)
    questions: list[EvalQuestionIn] = Field(min_length=1, max_length=200)


class EvalResponse(BaseModel):
    run_id: str
    dataset: str
    metrics: dict
    per_question: list[dict]
