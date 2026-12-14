"""Add immutable ingestion history versions and current scope heads."""

import sqlalchemy as sa

from alembic import op

revision = "20261204_001"
down_revision = "20261130_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ingestion_history_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_key", sa.String(length=64), nullable=False),
        sa.Column("tipo_fonte", sa.String(length=50), nullable=False),
        sa.Column("ano", sa.Integer(), nullable=True),
        sa.Column("arquivo_logico", sa.String(length=255), nullable=False),
        sa.Column("membro", sa.String(length=255), nullable=False),
        sa.Column("dataset", sa.String(length=100), nullable=True),
        sa.Column("row_kind", sa.String(length=80), nullable=True),
        sa.Column("ingestion_run_id", sa.Uuid(), nullable=False),
        sa.Column("parent_version_id", sa.Uuid(), nullable=True),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("identity_strategy", sa.String(length=40), nullable=False),
        sa.Column("is_base_snapshot", sa.Boolean(), nullable=False),
        sa.Column("coverage_status", sa.String(length=32), nullable=False),
        sa.Column("coverage_message", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("manifest_key", sa.String(length=1000), nullable=False),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("manifest_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("inserted_count", sa.Integer(), nullable=False),
        sa.Column("removed_count", sa.Integer(), nullable=False),
        sa.Column("updated_count", sa.Integer(), nullable=False),
        sa.Column("unchanged_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["ingestion_run_id"], ["ingestion_runs.id"]),
        sa.ForeignKeyConstraint(["parent_version_id"], ["ingestion_history_versions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", "ingestion_run_id", name="uq_ing_history_versions_scope_run"),
    )
    op.create_index(
        "ix_ing_history_versions_scope_created",
        "ingestion_history_versions",
        ["scope_key", "created_at"],
    )
    op.create_index("ix_ing_history_versions_run", "ingestion_history_versions", ["ingestion_run_id"])
    op.create_index("ix_ing_history_versions_parent", "ingestion_history_versions", ["parent_version_id"])
    op.create_index("ix_ing_history_versions_status", "ingestion_history_versions", ["status"])
    op.create_index(
        "ix_ing_history_versions_file_created",
        "ingestion_history_versions",
        ["tipo_fonte", "ano", "arquivo_logico", "created_at"],
    )
    op.create_index(
        "ix_ing_history_versions_source_sha", "ingestion_history_versions", ["source_sha256"]
    )
    op.create_index(
        "ix_ing_history_versions_member_coverage",
        "ingestion_history_versions",
        ["tipo_fonte", "ano", "membro", "row_kind", "coverage_status"],
    )

    op.create_table(
        "ingestion_history_heads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_key", sa.String(length=64), nullable=False),
        sa.Column("tipo_fonte", sa.String(length=50), nullable=False),
        sa.Column("ano", sa.Integer(), nullable=True),
        sa.Column("arquivo_logico", sa.String(length=255), nullable=False),
        sa.Column("membro", sa.String(length=255), nullable=False),
        sa.Column("row_kind", sa.String(length=80), nullable=True),
        sa.Column("latest_version_id", sa.Uuid(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["latest_version_id"], ["ingestion_history_versions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", name="uq_ing_history_heads_scope"),
    )


def downgrade() -> None:
    op.drop_table("ingestion_history_heads")
    op.drop_index("ix_ing_history_versions_member_coverage", table_name="ingestion_history_versions")
    op.drop_index("ix_ing_history_versions_source_sha", table_name="ingestion_history_versions")
    op.drop_index("ix_ing_history_versions_file_created", table_name="ingestion_history_versions")
    op.drop_index("ix_ing_history_versions_status", table_name="ingestion_history_versions")
    op.drop_index("ix_ing_history_versions_parent", table_name="ingestion_history_versions")
    op.drop_index("ix_ing_history_versions_run", table_name="ingestion_history_versions")
    op.drop_index("ix_ing_history_versions_scope_created", table_name="ingestion_history_versions")
    op.drop_table("ingestion_history_versions")
