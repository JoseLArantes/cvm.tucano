"""Add consumer-managed worker schedules for Atualizacoes."""

import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import sqlalchemy as sa

from alembic import op

revision = "20261214_001"
down_revision = "20261204_002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "worker_schedules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("job_type", sa.String(length=50), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("schedule", sa.JSON(), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_successful_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latest_error", sa.String(length=2000), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_worker_schedules_due", "worker_schedules", ["enabled", "next_run_at"])
    op.create_index("ix_worker_schedules_job", "worker_schedules", ["job_type", "deleted_at"])

    op.create_table(
        "worker_schedule_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("schedule_id", sa.Uuid(), nullable=True),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trigger", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("configuration_snapshot", sa.JSON(), nullable=False),
        sa.Column("scan_run_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("error", sa.String(length=2000), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["schedule_id"], ["worker_schedules.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["scan_run_id"], ["update_scan_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("schedule_id", "scheduled_for", name="uq_worker_schedule_run_occurrence"),
    )
    op.create_index("ix_worker_schedule_runs_schedule_id", "worker_schedule_runs", ["schedule_id"])
    op.create_index("ix_worker_schedule_runs_status", "worker_schedule_runs", ["status"])
    op.create_index("ix_worker_schedule_runs_scan_run_id", "worker_schedule_runs", ["scan_run_id"])
    op.create_index(
        "ix_worker_schedule_runs_status_created", "worker_schedule_runs", ["status", "created_at"]
    )
    op.create_table(
        "worker_schedule_control",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("active_run_id", sa.Uuid(), nullable=True),
        sa.Column("active_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("active_scan_run_id", sa.Uuid(), nullable=True),
        sa.Column("active_scan_since", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["active_run_id"], ["worker_schedule_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["active_scan_run_id"], ["update_scan_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.bulk_insert(
        sa.table("worker_schedule_control", sa.column("id", sa.Integer())),
        [{"id": 1}],
    )

    now = datetime.now(ZoneInfo("America/Sao_Paulo"))
    next_run = datetime.combine(now.date(), time(0, 30), tzinfo=now.tzinfo)
    if next_run <= now:
        next_run += timedelta(days=1)
    op.bulk_insert(
        sa.table(
            "worker_schedules",
            sa.column("id", sa.Uuid()),
            sa.column("name", sa.String()),
            sa.column("job_type", sa.String()),
            sa.column("enabled", sa.Boolean()),
            sa.column("mode", sa.String()),
            sa.column("schedule", sa.JSON()),
            sa.column("scopes", sa.JSON()),
            sa.column("timezone", sa.String()),
            sa.column("next_run_at", sa.DateTime(timezone=True)),
        ),
        [
            {
                "id": uuid.uuid4(),
                "name": "Verificação diária de Atualizações",
                "job_type": "updates",
                "enabled": True,
                "mode": "check_only",
                "schedule": {"type": "daily", "time": "00:30:00"},
                "scopes": None,
                "timezone": "America/Sao_Paulo",
                "next_run_at": next_run.astimezone(ZoneInfo("UTC")),
            }
        ],
    )


def downgrade() -> None:
    op.drop_table("worker_schedule_control")
    op.drop_index("ix_worker_schedule_runs_status_created", table_name="worker_schedule_runs")
    op.drop_index("ix_worker_schedule_runs_scan_run_id", table_name="worker_schedule_runs")
    op.drop_index("ix_worker_schedule_runs_status", table_name="worker_schedule_runs")
    op.drop_index("ix_worker_schedule_runs_schedule_id", table_name="worker_schedule_runs")
    op.drop_table("worker_schedule_runs")
    op.drop_index("ix_worker_schedules_job", table_name="worker_schedules")
    op.drop_index("ix_worker_schedules_due", table_name="worker_schedules")
    op.drop_table("worker_schedules")
