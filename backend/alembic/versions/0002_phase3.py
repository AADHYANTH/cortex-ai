"""spaces, source access scope, grants, rag traces and eval runs

Revision ID: 0002_phase3
Revises: 0001_initial
Create Date: 2026-11-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision: str = "0002_phase3"
down_revision: str | None = "0001_initial"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "spaces",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("slug", sa.String(80), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_private", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("workspace_id", "slug", name="uq_space_slug"),
    )
    op.create_index("ix_spaces_workspace_id", "spaces", ["workspace_id"])

    op.create_table(
        "space_grants",
        sa.Column(
            "space_id",
            UUID(as_uuid=True),
            sa.ForeignKey("spaces.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )

    op.create_table(
        "source_grants",
        sa.Column(
            "source_id",
            UUID(as_uuid=True),
            sa.ForeignKey("sources.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )

    op.add_column(
        "sources",
        sa.Column("access_scope", sa.String(16), nullable=False, server_default="workspace"),
    )
    op.add_column(
        "documents",
        sa.Column(
            "space_id",
            UUID(as_uuid=True),
            sa.ForeignKey("spaces.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_documents_space_id", "documents", ["space_id"])

    op.create_table(
        "rag_traces",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="SET NULL"),
        ),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("plan", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("retrieved", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("answer", sa.Text(), nullable=False, server_default=""),
        sa.Column("citations", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("model", sa.String(160), nullable=False, server_default=""),
        sa.Column("mode", sa.String(24), nullable=False, server_default="llm"),
        sa.Column("insufficient_evidence", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("retrieval_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("generation_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_rag_traces_workspace_id", "rag_traces", ["workspace_id"])
    op.create_index("ix_rag_traces_created_at", "rag_traces", ["created_at"])

    op.create_table(
        "eval_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dataset", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False, server_default="retrieval"),
        sa.Column("config", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("metrics", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("results", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_eval_runs_workspace_id", "eval_runs", ["workspace_id"])
    op.create_index("ix_eval_runs_created_at", "eval_runs", ["created_at"])

    # Existing deployments: every workspace gets its default space, and existing
    # documents go into it so nothing becomes unreachable.
    op.execute(
        """
        INSERT INTO spaces (id, workspace_id, name, slug, description, is_private)
        SELECT gen_random_uuid(), w.id, 'General', 'general',
               'Default space for approved uploads.', false
        FROM workspaces w
        ON CONFLICT (workspace_id, slug) DO NOTHING
        """
    )
    op.execute(
        """
        UPDATE documents d
        SET space_id = s.id
        FROM spaces s
        WHERE s.workspace_id = d.workspace_id AND s.slug = 'general'
          AND d.space_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_table("eval_runs")
    op.drop_table("rag_traces")
    op.drop_index("ix_documents_space_id", table_name="documents")
    op.drop_column("documents", "space_id")
    op.drop_column("sources", "access_scope")
    op.drop_table("source_grants")
    op.drop_table("space_grants")
    op.drop_table("spaces")
