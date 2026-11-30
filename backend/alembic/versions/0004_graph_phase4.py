"""knowledge graph: provenance, evidence, corrections

Revision ID: 0004_graph_phase4
Revises: 0003_members
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0004_graph_phase4"
down_revision: str | None = "0003_members"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.add_column(
        "entities",
        sa.Column(
            "aliases", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
    )
    op.add_column(
        "entities", sa.Column("description", sa.Text(), nullable=False, server_default="")
    )
    op.add_column(
        "entities",
        sa.Column("origin", sa.String(16), nullable=False, server_default="extracted"),
    )
    op.add_column(
        "entities",
        sa.Column("is_approved", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "entities",
        sa.Column("confidence", sa.Float(), nullable=False, server_default=sa.text("0.7")),
    )
    op.add_column("entities", sa.Column("document_id", UUID, nullable=True))
    op.create_foreign_key(
        "fk_entities_document_id",
        "entities",
        "documents",
        ["document_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_entities_document_id", "entities", ["document_id"])
    op.add_column("entities", sa.Column("merged_into_id", UUID, nullable=True))
    op.create_foreign_key(
        "fk_entities_merged_into_id",
        "entities",
        "entities",
        ["merged_into_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "entities",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    # Canonical node kinds. "co_occurs" was the only relation Phase 3 wrote and
    # co-occurrence is an inference, so it becomes related_to/inferred.
    op.execute(
        """
        UPDATE entities SET kind = 'technology'
        WHERE kind IN ('framework', 'database', 'tool', 'vendor')
        """
    )
    op.execute("UPDATE entities SET kind = 'research_concept' WHERE kind = 'concept'")
    op.execute("UPDATE edges SET relation = 'related_to' WHERE relation = 'co_occurs'")

    op.add_column(
        "edges",
        sa.Column("origin", sa.String(16), nullable=False, server_default="inferred"),
    )
    op.add_column(
        "edges",
        sa.Column("confidence", sa.Float(), nullable=False, server_default=sa.text("0.4")),
    )
    op.add_column(
        "edges",
        sa.Column("evidence_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column("edges", sa.Column("created_by", UUID, nullable=True))
    op.create_foreign_key(
        "fk_edges_created_by",
        "edges",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "edges",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.add_column(
        "edges",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_table(
        "edge_evidence",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("edge_id", UUID, sa.ForeignKey("edges.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_id", UUID, sa.ForeignKey("chunks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("char_end", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("origin", sa.String(16), nullable=False, server_default="confirmed"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default=sa.text("0.8")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("edge_id", "chunk_id", "char_start", name="uq_edge_evidence"),
    )
    op.create_index("ix_edge_evidence_edge_id", "edge_evidence", ["edge_id"])
    op.create_index("ix_edge_evidence_chunk_id", "edge_evidence", ["chunk_id"])

    op.create_table(
        "suppressed_edges",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("src_normalized", sa.String(200), nullable=False),
        sa.Column("dst_normalized", sa.String(200), nullable=False),
        sa.Column("relation", sa.String(48), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "workspace_id", "src_normalized", "dst_normalized", "relation", name="uq_suppression"
        ),
    )
    op.create_index("ix_suppressed_edges_workspace_id", "suppressed_edges", ["workspace_id"])

    op.create_table(
        "graph_corrections",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("resource_type", sa.String(24), nullable=False),
        sa.Column("resource_id", sa.String(64), nullable=False, server_default=""),
        sa.Column(
            "detail", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_graph_corrections_workspace_id", "graph_corrections", ["workspace_id"])

    # Preserve provenance for edges indexed before this migration.
    op.execute(
        """
        INSERT INTO edge_evidence (id, edge_id, chunk_id, quote, char_start, char_end,
                                   origin, confidence)
        SELECT gen_random_uuid(), e.id, e.evidence_chunk_id, left(c.content, 400), 0, 0,
               'inferred', 0.4
        FROM edges e JOIN chunks c ON c.id = e.evidence_chunk_id
        """
    )
    op.execute(
        """
        UPDATE edges e SET evidence_count = sub.total
        FROM (SELECT edge_id, count(*) AS total FROM edge_evidence GROUP BY edge_id) sub
        WHERE sub.edge_id = e.id
        """
    )


def downgrade() -> None:
    op.drop_table("graph_corrections")
    op.drop_table("suppressed_edges")
    op.drop_table("edge_evidence")
    for column in (
        "updated_at",
        "created_at",
        "created_by",
        "evidence_count",
        "confidence",
        "origin",
    ):
        op.drop_column("edges", column)
    for column in (
        "updated_at",
        "merged_into_id",
        "document_id",
        "confidence",
        "is_approved",
        "origin",
        "description",
        "aliases",
    ):
        op.drop_column("entities", column)
    op.execute("UPDATE entities SET kind = 'concept' WHERE kind = 'research_concept'")
