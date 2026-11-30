"""phase 7: github connections/repos, code symbols, service tokens, request logs, tasks

Revision ID: 0007_integrations_phase7
Revises: 0006_memory_sync_phase6
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007_integrations_phase7"
down_revision: str | None = "0006_memory_sync_phase6"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "github_connections",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False, server_default="pat"),
        sa.Column("name", sa.String(200), nullable=False, server_default=""),
        sa.Column("account_login", sa.String(200), nullable=False, server_default=""),
        sa.Column("installation_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("credential_encrypted", sa.Text, nullable=False, server_default=""),
        sa.Column("credential_fingerprint", sa.String(32), nullable=False, server_default=""),
        sa.Column("scopes", JSONB, nullable=False, server_default="[]"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("status_detail", sa.Text, nullable=False, server_default=""),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "github_repos",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "connection_id",
            UUID,
            sa.ForeignKey("github_connections.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "workspace_id",
            UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("full_name", sa.String(400), nullable=False),
        sa.Column("branch", sa.String(200), nullable=False, server_default=""),
        sa.Column("approved", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("clone_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("language", sa.String(60), nullable=False, server_default=""),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("head_commit", sa.String(64), nullable=False, server_default=""),
        sa.Column("index_status", sa.String(16), nullable=False, server_default="never"),
        sa.Column("index_detail", sa.Text, nullable=False, server_default=""),
        sa.Column("index_stats", JSONB, nullable=False, server_default="{}"),
        sa.Column("sync_source_id", UUID, nullable=True),
        sa.Column("last_indexed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_unique_constraint(
        "uq_github_repo", "github_repos", ["connection_id", "full_name", "branch"]
    )
    op.create_table(
        "code_symbols",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "document_id",
            UUID,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("repo", sa.String(400), nullable=False, server_default=""),
        sa.Column("branch", sa.String(200), nullable=False, server_default=""),
        sa.Column("commit", sa.String(64), nullable=False, server_default=""),
        sa.Column("path", sa.String(700), nullable=False),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("line_start", sa.Integer, nullable=False, server_default="0"),
        sa.Column("line_end", sa.Integer, nullable=False, server_default="0"),
        sa.Column("signature", sa.String(600), nullable=False, server_default=""),
        sa.Column("language", sa.String(24), nullable=False, server_default=""),
        sa.Column("imports", JSONB, nullable=False, server_default="[]"),
    )
    op.create_index("ix_code_symbols_ws_name", "code_symbols", ["workspace_id", "name"])
    op.create_index("ix_code_symbols_doc", "code_symbols", ["document_id", "kind"])
    op.create_table(
        "service_tokens",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("client_kind", sa.String(24), nullable=False, server_default="generic"),
        sa.Column("prefix", sa.String(16), nullable=False, server_default=""),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("scopes", JSONB, nullable=False, server_default="[]"),
        sa.Column("space_ids", JSONB, nullable=False, server_default="[]"),
        sa.Column("rate_limit_per_min", sa.Integer, nullable=False, server_default="60"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rotated_from", UUID, nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", UUID, nullable=True),
        *_timestamps(),
    )
    op.create_table(
        "integration_request_logs",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("workspace_id", UUID, nullable=False, index=True),
        sa.Column("token_id", UUID, nullable=True, index=True),
        sa.Column("client_kind", sa.String(24), nullable=False, server_default=""),
        sa.Column("endpoint", sa.String(300), nullable=False, server_default=""),
        sa.Column("method", sa.String(8), nullable=False, server_default="GET"),
        sa.Column("request_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("trace_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("duration_ms", sa.Integer, nullable=False, server_default="0"),
        sa.Column("status_code", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error_category", sa.String(40), nullable=False, server_default=""),
        sa.Column("scope_used", sa.String(40), nullable=False, server_default=""),
        sa.Column("space_id", UUID, nullable=True),
        sa.Column("retrieval_metrics", JSONB, nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            index=True,
        ),
    )
    op.create_table(
        "integration_tasks",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("token_id", UUID, nullable=True),
        sa.Column("kind", sa.String(24), nullable=False, server_default="research"),
        sa.Column("idempotency_key", sa.String(200), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("progress", sa.Integer, nullable=False, server_default="0"),
        sa.Column("detail", JSONB, nullable=False, server_default="{}"),
        sa.Column("result", JSONB, nullable=False, server_default="{}"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("ref_id", UUID, nullable=True),
        sa.Column("webhook_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("webhook_secret_encrypted", sa.Text, nullable=False, server_default=""),
        sa.Column("webhook_status", sa.String(16), nullable=False, server_default=""),
        sa.Column("cancel_requested", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_unique_constraint(
        "uq_integration_task_idem", "integration_tasks", ["workspace_id", "idempotency_key"]
    )


def downgrade() -> None:
    op.drop_table("integration_tasks")
    op.drop_table("integration_request_logs")
    op.drop_table("service_tokens")
    op.drop_index("ix_code_symbols_doc", table_name="code_symbols")
    op.drop_index("ix_code_symbols_ws_name", table_name="code_symbols")
    op.drop_table("code_symbols")
    op.drop_constraint("uq_github_repo", "github_repos", type_="unique")
    op.drop_table("github_repos")
    op.drop_table("github_connections")
