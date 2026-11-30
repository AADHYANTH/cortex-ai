"""phase 6: memory records, versions, conflicts, sync sources, jobs, tombstones

Revision ID: 0006_memory_sync_phase6
Revises: 0005_research_phase5
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import pgvector.sqlalchemy  # noqa: F401 - registers the vector type
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0006_memory_sync_phase6"
down_revision: str | None = "0005_research_phase5"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB
TSVECTOR = postgresql.TSVECTOR
VECTOR = pgvector.sqlalchemy.Vector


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
        "memory_records",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id", UUID, sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("category", sa.String(24), nullable=False, server_default="explicit"),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("origin", sa.String(24), nullable=False, server_default="explicit"),
        sa.Column("project_entity_id", UUID, sa.ForeignKey("entities.id", ondelete="SET NULL")),
        sa.Column("source_document_id", UUID, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("source_run_id", UUID),
        sa.Column("conversation_id", UUID),
        sa.Column("provenance", JSONB, nullable=False, server_default="{}"),
        sa.Column("confidence", sa.Float, nullable=False, server_default="1.0"),
        sa.Column("importance", sa.Integer, nullable=False, server_default="3"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("confirmed_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("embedding", VECTOR(384)),
        sa.Column(
            "search_tsv",
            TSVECTOR,
            sa.Computed("to_tsvector('english', coalesce(title, '') || ' ' || content)"),
        ),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("superseded_by_id", UUID),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        *_timestamps(),
    )
    op.create_index("ix_memory_records_ws_status", "memory_records", ["workspace_id", "status"])
    op.create_index("ix_memory_records_category", "memory_records", ["workspace_id", "category"])
    op.create_index(
        "ix_memory_records_embedding",
        "memory_records",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )

    op.create_table(
        "memory_versions",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "memory_id",
            UUID,
            sa.ForeignKey("memory_records.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("summary", sa.String(400), nullable=False, server_default=""),
        sa.Column("provenance", JSONB, nullable=False, server_default="{}"),
        sa.Column("superseded", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("created_by", UUID),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("memory_id", "version", name="uq_memory_version"),
    )

    op.create_table(
        "memory_conflicts",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id", UUID, sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "memory_id",
            UUID,
            sa.ForeignKey("memory_records.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("existing_memory_id", UUID, nullable=False),
        sa.Column("subject", sa.String(300), nullable=False, server_default=""),
        sa.Column("old_value", sa.Text, nullable=False, server_default=""),
        sa.Column("new_value", sa.Text, nullable=False, server_default=""),
        sa.Column("kind", sa.String(24), nullable=False, server_default="contradiction"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("resolution", sa.String(24), nullable=False, server_default=""),
        sa.Column("resolved_memory_id", UUID),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
    )

    op.create_table(
        "memory_activity",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id", UUID, sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("memory_id", UUID),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("detail", JSONB, nullable=False, server_default="{}"),
        sa.Column("actor_id", UUID),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "sync_sources",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id", UUID, sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connector", sa.String(24), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("config", JSONB, nullable=False, server_default="{}"),
        sa.Column("schedule_seconds", sa.Integer),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("status_detail", sa.Text, nullable=False, server_default=""),
        sa.Column("last_synced_at", sa.DateTime(timezone=True)),
        sa.Column("checkpoint", JSONB, nullable=False, server_default="{}"),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        *_timestamps(),
        sa.UniqueConstraint("workspace_id", "connector", "name", name="uq_sync_source_name"),
    )

    op.create_table(
        "sync_item_states",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "source_id", UUID, sa.ForeignKey("sync_sources.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("item_key", sa.String(700), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("document_id", UUID),
        sa.Column("last_seen_commit", sa.String(64), nullable=False, server_default=""),
        sa.Column("size", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("state", sa.String(16), nullable=False, server_default="synced"),
        sa.UniqueConstraint("source_id", "item_key", name="uq_sync_item"),
    )

    op.create_table(
        "source_snapshots",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "source_id", UUID, sa.ForeignKey("sync_sources.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("job_id", UUID),
        sa.Column("revision", sa.String(64), nullable=False, server_default=""),
        sa.Column("added", sa.Integer, nullable=False, server_default="0"),
        sa.Column("changed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("deleted", sa.Integer, nullable=False, server_default="0"),
        sa.Column("renamed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("summary", JSONB, nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "sync_jobs",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id", UUID, sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "source_id", UUID, sa.ForeignKey("sync_sources.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("kind", sa.String(16), nullable=False, server_default="sync"),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("attempt", sa.Integer, nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer, nullable=False, server_default="3"),
        sa.Column("progress", sa.Integer, nullable=False, server_default="0"),
        sa.Column("detail", JSONB, nullable=False, server_default="{}"),
        sa.Column("error", sa.Text),
        sa.Column("cancel_requested", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("created_by", UUID),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_sync_jobs_source_status", "sync_jobs", ["source_id", "status"])

    op.create_table(
        "document_versions",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "document_id", UUID, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("revision", sa.String(64), nullable=False, server_default=""),
        sa.Column("summary", sa.String(400), nullable=False, server_default=""),
        sa.Column("byte_size", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("is_current", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("document_id", "version", name="uq_document_version"),
    )

    op.create_table(
        "deletion_tombstones",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id", UUID, sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("resource_type", sa.String(24), nullable=False),
        sa.Column("resource_id", UUID, nullable=False),
        sa.Column("reason", sa.String(200), nullable=False, server_default=""),
        sa.Column("deleted_by", UUID),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("resource_type", "resource_id", name="uq_tombstone_resource"),
    )


def downgrade() -> None:
    for table in (
        "deletion_tombstones",
        "document_versions",
        "sync_jobs",
        "source_snapshots",
        "sync_item_states",
        "sync_sources",
        "memory_activity",
        "memory_conflicts",
        "memory_versions",
        "memory_records",
    ):
        op.drop_table(table)
