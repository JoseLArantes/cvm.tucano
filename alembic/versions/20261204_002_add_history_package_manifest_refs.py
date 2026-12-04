"""Add package history manifests, observations, and current references."""

import sqlalchemy as sa

from alembic import op

revision = "20261204_002"
down_revision = "20261204_001"
branch_labels = None
depends_on = None


def _defer_sqlite_foreign_key_checks(enabled: bool) -> None:
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        pragma = "PRAGMA defer_foreign_keys=ON" if enabled else "PRAGMA defer_foreign_keys=OFF"
        connection.exec_driver_sql(pragma)


def upgrade() -> None:
    # SQLite rebuilds the self-referencing version table for batch operations. Defer checks
    # during the copy/drop/rename sequence, then turn them back on to validate before commit.
    _defer_sqlite_foreign_key_checks(True)
    with op.batch_alter_table("ingestion_history_versions") as batch_op:
        batch_op.drop_constraint("uq_ing_history_versions_scope_run", type_="unique")
        batch_op.add_column(sa.Column("execucao_sincronizacao_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_ing_history_versions_execucao_sincronizacao_id",
            "execucoes_sincronizacao",
            ["execucao_sincronizacao_id"],
            ["id"],
            ondelete="SET NULL",
        )
    _defer_sqlite_foreign_key_checks(False)
    op.create_index(
        "ix_ingestion_history_versions_execucao_sincronizacao_id",
        "ingestion_history_versions",
        ["execucao_sincronizacao_id"],
    )

    op.create_table(
        "ingestion_history_package_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_key", sa.String(length=64), nullable=False),
        sa.Column("tipo_fonte", sa.String(length=50), nullable=False),
        sa.Column("ano", sa.Integer(), nullable=True),
        sa.Column("arquivo_logico", sa.String(length=255), nullable=False),
        sa.Column("ingestion_run_id", sa.Uuid(), nullable=False),
        sa.Column("execucao_sincronizacao_id", sa.Uuid(), nullable=True),
        sa.Column("parent_version_id", sa.Uuid(), nullable=True),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("coverage_status", sa.String(length=32), nullable=False),
        sa.Column("coverage_message", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("manifest_key", sa.String(length=1000), nullable=False),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("manifest_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("member_count", sa.Integer(), nullable=False),
        sa.Column("complete_member_count", sa.Integer(), nullable=False),
        sa.Column("added_member_count", sa.Integer(), nullable=False),
        sa.Column("removed_member_count", sa.Integer(), nullable=False),
        sa.Column("updated_member_count", sa.Integer(), nullable=False),
        sa.Column("unchanged_member_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["ingestion_run_id"], ["ingestion_runs.id"]),
        sa.ForeignKeyConstraint(
            ["execucao_sincronizacao_id"], ["execucoes_sincronizacao.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["parent_version_id"], ["ingestion_history_package_versions.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ing_history_packages_scope_created",
        "ingestion_history_package_versions",
        ["scope_key", "created_at"],
    )
    op.create_index(
        "ix_ing_history_packages_run", "ingestion_history_package_versions", ["ingestion_run_id"]
    )
    op.create_index(
        "ix_ingestion_history_package_versions_execucao_sincronizacao_id",
        "ingestion_history_package_versions",
        ["execucao_sincronizacao_id"],
    )
    op.create_index(
        "ix_ing_history_packages_source_sha",
        "ingestion_history_package_versions",
        ["source_sha256"],
    )
    op.create_index(
        "ix_ing_history_packages_coverage",
        "ingestion_history_package_versions",
        ["tipo_fonte", "ano", "coverage_status"],
    )

    op.create_table(
        "ingestion_history_package_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("package_version_id", sa.Uuid(), nullable=False),
        sa.Column("member_name", sa.String(length=512), nullable=False),
        sa.Column("member_sha256", sa.String(length=64), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("header", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("coverage_status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["package_version_id"], ["ingestion_history_package_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("package_version_id", "member_name", name="uq_ing_history_package_member_name"),
    )
    op.create_index(
        "ix_ing_history_package_members_member_sha",
        "ingestion_history_package_members",
        ["member_sha256"],
    )

    op.create_table(
        "ingestion_history_package_member_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("package_member_id", sa.Uuid(), nullable=False),
        sa.Column("history_version_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["package_member_id"], ["ingestion_history_package_members.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["history_version_id"], ["ingestion_history_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "package_member_id", "history_version_id", name="uq_ing_history_package_member_version"
        ),
    )
    op.create_index(
        "ix_ing_history_package_member_versions_history",
        "ingestion_history_package_member_versions",
        ["history_version_id"],
    )

    op.create_table(
        "ingestion_history_package_heads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_key", sa.String(length=64), nullable=False),
        sa.Column("tipo_fonte", sa.String(length=50), nullable=False),
        sa.Column("ano", sa.Integer(), nullable=True),
        sa.Column("arquivo_logico", sa.String(length=255), nullable=False),
        sa.Column("latest_version_id", sa.Uuid(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["latest_version_id"], ["ingestion_history_package_versions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", name="uq_ing_history_package_heads_scope"),
    )

    op.create_table(
        "ingestion_history_package_observations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_key", sa.String(length=64), nullable=False),
        sa.Column("observed_version_id", sa.Uuid(), nullable=False),
        sa.Column("ingestion_run_id", sa.Uuid(), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["observed_version_id"], ["ingestion_history_package_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["ingestion_run_id"], ["ingestion_runs.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", name="uq_ing_history_package_observation_scope"),
    )
    op.create_index(
        "ix_ing_history_package_observations_run",
        "ingestion_history_package_observations",
        ["ingestion_run_id"],
    )

    op.create_index(
        "ix_ing_fin_stage_member_kind_source_hash",
        "ingestion_financeiro_stage_rows",
        ["ingestion_file_member_id", "row_kind", "hash_origem"],
    )


def downgrade() -> None:
    package_tables = (
        "ingestion_history_package_versions",
        "ingestion_history_package_members",
        "ingestion_history_package_member_versions",
        "ingestion_history_package_heads",
        "ingestion_history_package_observations",
    )
    for table_name in package_tables:
        package_data = op.get_bind().execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first()
        if package_data is not None:
            raise RuntimeError("cannot_downgrade_ingestion_history_with_package_data")

    duplicate = op.get_bind().execute(
        sa.text(
            "SELECT 1 FROM ingestion_history_versions "
            "GROUP BY scope_key, ingestion_run_id HAVING COUNT(*) > 1 LIMIT 1"
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "cannot_downgrade_history_retries_without_archiving_duplicate_run_versions"
        )
    if op.get_bind().dialect.name == "sqlite":
        for table_name in ("ingestion_history_versions", "ingestion_history_heads"):
            sqlite_history = op.get_bind().execute(
                sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")
            ).first()
            if sqlite_history is not None:
                raise RuntimeError("cannot_downgrade_sqlite_history_with_persisted_versions")
    _defer_sqlite_foreign_key_checks(True)
    op.drop_index("ix_ing_fin_stage_member_kind_source_hash", table_name="ingestion_financeiro_stage_rows")
    op.drop_index(
        "ix_ing_history_package_observations_run", table_name="ingestion_history_package_observations"
    )
    op.drop_table("ingestion_history_package_observations")
    op.drop_table("ingestion_history_package_heads")
    op.drop_index(
        "ix_ing_history_package_member_versions_history",
        table_name="ingestion_history_package_member_versions",
    )
    op.drop_table("ingestion_history_package_member_versions")
    op.drop_index(
        "ix_ing_history_package_members_member_sha", table_name="ingestion_history_package_members"
    )
    op.drop_table("ingestion_history_package_members")
    op.drop_index("ix_ing_history_packages_coverage", table_name="ingestion_history_package_versions")
    op.drop_index("ix_ing_history_packages_source_sha", table_name="ingestion_history_package_versions")
    op.drop_index(
        "ix_ingestion_history_package_versions_execucao_sincronizacao_id",
        table_name="ingestion_history_package_versions",
    )
    op.drop_index("ix_ing_history_packages_run", table_name="ingestion_history_package_versions")
    op.drop_index("ix_ing_history_packages_scope_created", table_name="ingestion_history_package_versions")
    op.drop_table("ingestion_history_package_versions")
    op.drop_index(
        "ix_ingestion_history_versions_execucao_sincronizacao_id",
        table_name="ingestion_history_versions",
    )
    with op.batch_alter_table("ingestion_history_versions") as batch_op:
        batch_op.drop_constraint(
            "fk_ing_history_versions_execucao_sincronizacao_id",
            type_="foreignkey",
        )
        batch_op.drop_column("execucao_sincronizacao_id")
        batch_op.create_unique_constraint(
            "uq_ing_history_versions_scope_run",
            ["scope_key", "ingestion_run_id"],
        )
    _defer_sqlite_foreign_key_checks(False)
