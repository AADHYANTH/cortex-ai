"""research intelligence: projects, runs, stages, evidence, reports

Revision ID: 0005_research_phase5
Revises: 0004_graph_phase4
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0005_research_phase5"
down_revision: str | None = "0004_graph_phase4"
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
        "research_projects",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "workspace_id",
            UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False, server_default="quick"),
        sa.Column("template", sa.String(32), nullable=False, server_default="technical_report"),
        sa.Column("space_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("source_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("options", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        *_timestamps(),
    )
    op.create_index("ix_research_projects_workspace_id", "research_projects", ["workspace_id"])
    op.create_index("ix_research_projects_created_by", "research_projects", ["created_by"])

    op.create_table(
        "research_runs",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "project_id",
            UUID,
            sa.ForeignKey("research_projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            UUID,
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "requested_by", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("mode", sa.String(16), nullable=False, server_default="quick"),
        sa.Column("template", sa.String(32), nullable=False, server_default="technical_report"),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("plan", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("plan_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cursor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("checkpoint", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("stats", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("stage_count", sa.Integer(), nullable=False, server_default="14"),
        sa.Column("error", sa.Text()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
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
    )
    op.create_index("ix_research_runs_project_id", "research_runs", ["project_id"])
    op.create_index("ix_research_runs_workspace_id", "research_runs", ["workspace_id"])
    op.create_index("ix_research_runs_status", "research_runs", ["status"])

    op.create_table(
        "research_stages",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "run_id",
            UUID,
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key", sa.String(32), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("input", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("output", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.Text()),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("run_id", "key", name="uq_research_stage_key"),
    )
    op.create_index("ix_research_stages_run_id", "research_stages", ["run_id"])

    op.create_table(
        "research_evidence",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "run_id",
            UUID,
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("subquestion", sa.String(500), nullable=False, server_default=""),
        sa.Column("chunk_id", UUID, sa.ForeignKey("chunks.id", ondelete="SET NULL")),
        sa.Column("document_id", UUID, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("document_title", sa.String(400), nullable=False, server_default=""),
        sa.Column("document_version", sa.String(80), nullable=False, server_default=""),
        sa.Column("heading_path", sa.Text(), nullable=False, server_default=""),
        sa.Column("page_from", sa.Integer()),
        sa.Column("page_to", sa.Integer()),
        sa.Column("line_from", sa.Integer()),
        sa.Column("line_to", sa.Integer()),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=False, server_default=""),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("retrieval_mode", sa.String(16), nullable=False, server_default="hybrid"),
        sa.Column("retrieval_query", sa.Text(), nullable=False, server_default=""),
        sa.Column("space_id", UUID),
        sa.Column("source_id", UUID),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_research_evidence_run_id", "research_evidence", ["run_id"])
    op.create_index(
        "ix_research_evidence_run_subquestion", "research_evidence", ["run_id", "subquestion"]
    )

    op.create_table(
        "research_comparisons",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "run_id",
            UUID,
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entity", sa.String(300), nullable=False),
        sa.Column("entity_kind", sa.String(64), nullable=False, server_default=""),
        sa.Column("criterion", sa.String(240), nullable=False),
        sa.Column("value", sa.Text(), nullable=False, server_default=""),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("evidence_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("run_id", "entity", "criterion", name="uq_research_comparison_cell"),
    )
    op.create_index("ix_research_comparisons_run_id", "research_comparisons", ["run_id"])

    op.create_table(
        "research_contradictions",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "run_id",
            UUID,
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("topic", sa.String(300), nullable=False, server_default=""),
        sa.Column("kind", sa.String(24), nullable=False, server_default="negation"),
        sa.Column("severity", sa.String(16), nullable=False, server_default="medium"),
        sa.Column("statement_a", sa.Text(), nullable=False),
        sa.Column("statement_b", sa.Text(), nullable=False),
        sa.Column(
            "evidence_a_id", UUID, sa.ForeignKey("research_evidence.id", ondelete="SET NULL")
        ),
        sa.Column(
            "evidence_b_id", UUID, sa.ForeignKey("research_evidence.id", ondelete="SET NULL")
        ),
        sa.Column("explanation", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_research_contradictions_run_id", "research_contradictions", ["run_id"])

    op.create_table(
        "research_gaps",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "run_id",
            UUID,
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False, server_default="uncovered_subquestion"),
        sa.Column("severity", sa.String(16), nullable=False, server_default="medium"),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("resolution", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_research_gaps_run_id", "research_gaps", ["run_id"])

    op.create_table(
        "research_reports",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "run_id",
            UUID,
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("template", sa.String(32), nullable=False),
        sa.Column("title", sa.String(400), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False, server_default=""),
        sa.Column("sections", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("citation_audit", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("run_id", "template", name="uq_research_report_template"),
    )
    op.create_index("ix_research_reports_run_id", "research_reports", ["run_id"])

    op.create_table(
        "research_citation_checks",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "run_id",
            UUID,
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "report_id",
            UUID,
            sa.ForeignKey("research_reports.id", ondelete="CASCADE"),
        ),
        sa.Column("marker", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence_id", UUID, sa.ForeignKey("research_evidence.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(24), nullable=False, server_default="valid"),
        sa.Column("semantic_support", sa.String(24), nullable=False, server_default="unsupported"),
        sa.Column("overlap", sa.Float(), nullable=False, server_default="0"),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_research_citation_checks_run_id", "research_citation_checks", ["run_id"])
    op.create_index(
        "ix_research_citation_checks_report_id", "research_citation_checks", ["report_id"]
    )

    op.create_table(
        "research_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "run_id",
            UUID,
            sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(24), nullable=False, server_default="progress"),
        sa.Column("stage_key", sa.String(32), nullable=False, server_default=""),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("data", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("run_id", "seq", name="uq_research_event_seq"),
    )
    op.create_index("ix_research_events_run_id", "research_events", ["run_id"])


def downgrade() -> None:
    op.drop_table("research_events")
    op.drop_table("research_citation_checks")
    op.drop_table("research_reports")
    op.drop_table("research_gaps")
    op.drop_table("research_contradictions")
    op.drop_table("research_comparisons")
    op.drop_table("research_evidence")
    op.drop_table("research_stages")
    op.drop_table("research_runs")
    op.drop_table("research_projects")
