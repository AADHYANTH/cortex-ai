"""GitHub integration REST API (dashboard-facing, session auth)."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentUser, CurrentWorkspace, SessionDep
from app.core.crypto import encrypt_secret, fingerprint
from app.models import GithubConnection, GithubRepo
from app.services import integration_tasks as tasks
from app.services import repo_index
from app.services.github import GithubAuthError, GithubClient, GithubError

router = APIRouter(prefix="/github", tags=["github"])


class ConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    token: str = Field(min_length=10, max_length=300)
    kind: str = Field(default="pat", pattern="^(pat|app)$")


class RepoApprove(BaseModel):
    branch: str | None = None


def _connection_out(row: GithubConnection) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "kind": row.kind,
        "account_login": row.account_login,
        "scopes": row.scopes or [],
        "status": row.status,
        "status_detail": row.status_detail,
        "credential_fingerprint": row.credential_fingerprint,
    }


def _repo_out(row: GithubRepo) -> dict:
    return {
        "id": str(row.id),
        "connection_id": str(row.connection_id),
        "full_name": row.full_name,
        "branch": row.branch,
        "approved": row.approved,
        "language": row.language,
        "description": row.description,
        "head_commit": row.head_commit,
        "index_status": row.index_status,
        "index_detail": row.index_detail,
        "index_stats": row.index_stats or {},
        "last_indexed_at": row.last_indexed_at.isoformat() if row.last_indexed_at else None,
    }


@router.post("/connections", status_code=status.HTTP_201_CREATED)
async def create_connection(
    payload: ConnectionCreate,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
) -> dict:
    client = GithubClient(payload.token)
    try:
        github_user = await client.validate()
    except GithubAuthError as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, f"GitHub rejected the token: {exc}"
        ) from exc
    except GithubError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"GitHub unreachable: {exc}") from exc
    row = GithubConnection(
        workspace_id=workspace.id,
        user_id=user.id,
        kind=payload.kind,
        name=payload.name,
        account_login=github_user.login,
        credential_encrypted=encrypt_secret(payload.token),
        credential_fingerprint=fingerprint(payload.token),
        scopes=github_user.scopes,
        status="active",
    )
    session.add(row)
    await session.flush()
    repos = await client.list_repos()
    for info in repos:
        existing = (
            await session.execute(
                select(GithubRepo).where(
                    GithubRepo.connection_id == row.id,
                    GithubRepo.full_name == info.full_name,
                    GithubRepo.branch == info.default_branch,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                GithubRepo(
                    connection_id=row.id,
                    workspace_id=workspace.id,
                    full_name=info.full_name,
                    branch=info.default_branch,
                    clone_url=info.clone_url,
                    language=info.language,
                    description=info.description,
                )
            )
    await session.commit()
    return _connection_out(row)


@router.get("/connections")
async def list_connections(
    session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> dict:
    rows = (
        (
            await session.execute(
                select(GithubConnection).where(
                    GithubConnection.workspace_id == workspace.id,
                    GithubConnection.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    return {"connections": [_connection_out(row) for row in rows]}


@router.delete("/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(
    connection_id: UUID, session: SessionDep, user: CurrentUser, workspace: CurrentWorkspace
) -> None:
    row = await session.get(GithubConnection, connection_id)
    if row is None or row.workspace_id != workspace.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connection not found")
    row.status = "revoked"
    row.deleted_at = row.updated_at
    await session.commit()


@router.get("/connections/{connection_id}/repos")
async def list_repos(
    connection_id: UUID,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    approved_only: bool = Query(default=False),
) -> dict:
    statement = select(GithubRepo).where(
        GithubRepo.connection_id == connection_id, GithubRepo.workspace_id == workspace.id
    )
    if approved_only:
        statement = statement.where(GithubRepo.approved.is_(True))
    rows = (await session.execute(statement)).scalars().all()
    return {"repos": [_repo_out(row) for row in rows]}


@router.post("/connections/{connection_id}/repos/{repo_id}/approve")
async def approve_repo(
    connection_id: UUID,
    repo_id: UUID,
    payload: RepoApprove,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
) -> dict:
    row = await session.get(GithubRepo, repo_id)
    if row is None or row.workspace_id != workspace.id or row.connection_id != connection_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "repo not found")
    row.approved = True
    if payload.branch and payload.branch != row.branch:
        row.branch = payload.branch
        row.index_status = "never"
    await session.commit()
    return _repo_out(row)


@router.post("/connections/{connection_id}/repos/{repo_id}/revoke")
async def revoke_repo(
    connection_id: UUID,
    repo_id: UUID,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
) -> dict:
    row = await session.get(GithubRepo, repo_id)
    if row is None or row.workspace_id != workspace.id or row.connection_id != connection_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "repo not found")
    row.approved = False
    await session.commit()
    return _repo_out(row)


@router.post(
    "/connections/{connection_id}/repos/{repo_id}/index", status_code=status.HTTP_202_ACCEPTED
)
async def index_repo_endpoint(
    connection_id: UUID,
    repo_id: UUID,
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
) -> dict:
    repo = await session.get(GithubRepo, repo_id)
    if repo is None or repo.workspace_id != workspace.id or repo.connection_id != connection_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "repo not found")
    if not repo.approved:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "approve the repository before indexing")
    task, created = await tasks.create_task(
        session,
        workspace,
        kind="index",
        idempotency_key=f"index:{repo.id}",
        detail={"repo_id": str(repo.id)},
    )
    if created:
        from app.services import task_runner

        task_runner.spawn_task(task.id)
    return {"task_id": str(task.id), "status": task.status, "reused": not created}


@router.get("/symbols")
async def search_symbols_endpoint(
    session: SessionDep,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    q: str = Query(default="", max_length=200),
    repo: str | None = None,
    kind: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    rows = await repo_index.search_symbols(
        session, workspace.id, q, repo=repo, kind=kind, limit=limit
    )
    return {
        "symbols": [
            {
                "id": str(row.id),
                "repo": row.repo,
                "branch": row.branch,
                "path": row.path,
                "name": row.name,
                "kind": row.kind,
                "line_start": row.line_start,
                "line_end": row.line_end,
                "signature": row.signature,
                "language": row.language,
            }
            for row in rows
        ]
    }
