import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WorkerSchedule(Base):
    __tablename__ = "worker_schedules"
    __table_args__ = (
        Index("ix_worker_schedules_due", "enabled", "next_run_at"),
        Index("ix_worker_schedules_job", "job_type", "deleted_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    job_type: Mapped[str] = mapped_column(String(50), nullable=False, default="updates")
    enabled: Mapped[bool] = mapped_column(nullable=False, default=True)
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="check_only")
    schedule: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    scopes: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="America/Sao_Paulo")
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_successful_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latest_error: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkerScheduleRun(Base):
    __tablename__ = "worker_schedule_runs"
    __table_args__ = (
        UniqueConstraint("schedule_id", "scheduled_for", name="uq_worker_schedule_run_occurrence"),
        Index("ix_worker_schedule_runs_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("worker_schedules.id", ondelete="SET NULL"), nullable=True, index=True
    )
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trigger: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued", index=True)
    configuration_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    scan_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("update_scan_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WorkerScheduleControl(Base):
    __tablename__ = "worker_schedule_control"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    active_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("worker_schedule_runs.id", ondelete="SET NULL"), nullable=True
    )
    active_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    active_scan_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("update_scan_runs.id", ondelete="SET NULL"), nullable=True
    )
    active_scan_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
