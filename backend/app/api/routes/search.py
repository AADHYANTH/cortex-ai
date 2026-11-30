import time

from fastapi import APIRouter

from app.api.deps import CurrentUser, CurrentWorkspace, SessionDep
from app.schemas import SearchHit, SearchRequest, SearchResponse
from app.services.model_config import embedding_config, llm_config
from app.services.query import build_plan
from app.services.retrieval import SearchFilters, search

router = APIRouter(tags=["search"])


@router.post("/search", response_model=SearchResponse)
async def search_endpoint(
    body: SearchRequest, workspace: CurrentWorkspace, user: CurrentUser, session: SessionDep
):
    started = time.perf_counter()
    filters = SearchFilters(**(body.filters.model_dump() if body.filters else {}))
    plan = build_plan(body.query, expanded=body.expand)
    result = await search(
        session,
        workspace.id,
        user.id,
        body.query,
        filters,
        body.limit,
        body.mode,
        plan=plan,
        fusion=body.fusion,
        rerank=body.rerank,
        llm_config=llm_config(workspace),
        embedding=embedding_config(workspace),
    )
    took_ms = int((time.perf_counter() - started) * 1000)
    return SearchResponse(
        query=body.query,
        mode=result.mode,
        fusion=result.fusion,
        total=len(result.results),
        took_ms=took_ms,
        plan=result.plan.as_dict(),
        timings=result.timings,
        candidates=result.candidates,
        stale_documents=result.stale_documents,
        note=result.note,
        results=[
            SearchHit(
                chunk_id=r.chunk_id,
                document_id=r.document_id,
                document_title=r.document_title,
                mime_type=r.mime_type,
                ordinal=r.ordinal,
                heading_path=r.heading_path,
                page_from=r.page_from,
                page_to=r.page_to,
                line_from=r.line_from,
                line_to=r.line_to,
                location=r.location,
                space_id=r.space_id,
                space_name=r.space_name,
                source_id=r.source_id,
                source_name=r.source_name,
                score=r.score,
                vector_score=r.vector_score,
                keyword_score=r.keyword_score,
                rerank_score=r.rerank_score,
                snippet=r.snippet,
                highlights=r.highlights,
                matched_by=r.matched_by,
            )
            for r in result.results
        ],
    )
