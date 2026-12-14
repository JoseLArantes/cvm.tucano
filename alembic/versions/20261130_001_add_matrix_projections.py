"""Add durable analytical matrix projections and pending work."""

import sqlalchemy as sa

from alembic import op

revision = "20261130_001"
down_revision = "20261121_001"
branch_labels = None
depends_on = None


def _scope_columns() -> list[sa.Column[object]]:
    return [
        sa.Column("codigo_cvm", sa.Integer(), primary_key=True),
        sa.Column("escopo", sa.String(20), primary_key=True),
        sa.Column("calculation_version", sa.String(20), primary_key=True),
        sa.Column("contract_version", sa.String(20), primary_key=True),
        sa.Column("generation", sa.Uuid(), sa.ForeignKey("analise_materializacao_execucoes.id", ondelete="CASCADE"), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "analise_matriz_jobs",
        *_scope_columns(),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ready_at", sa.DateTime(timezone=True)),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease_token", sa.Uuid()),
        sa.Column("leased_until", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_analise_matriz_jobs_due", "analise_matriz_jobs", ["calculation_version", "contract_version", "ready_at"])
    op.create_index("ix_analise_matriz_jobs_lease", "analise_matriz_jobs", ["leased_until"])
    op.create_table(
        "analise_matriz_projecoes",
        *_scope_columns(),
        sa.Column("periodicidade", sa.String(20), primary_key=True),
        sa.Column("cutoff", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("materialized_at", sa.DateTime(timezone=True)),
        sa.Column("exposes_generation", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("analise_matriz_projecoes")
    op.drop_table("analise_matriz_jobs")
