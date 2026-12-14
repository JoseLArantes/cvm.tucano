from __future__ import annotations

import uuid
from typing import Any

from app.db.session import SessionLocal
from app.worker.celery_app import celery_app
from app.worker_schedules.service import dispatch_due_schedules, execute_schedule_run


@celery_app.task(name="app.worker_schedules.tasks.dispatch_due_schedules_task")  # type: ignore[untyped-decorator]
def dispatch_due_schedules_task() -> dict[str, int]:
    db = SessionLocal()
    try:
        return dispatch_due_schedules(db)
    finally:
        db.close()


@celery_app.task(name="app.worker_schedules.tasks.execute_schedule_run_task")  # type: ignore[untyped-decorator]
def execute_schedule_run_task(run_id: str) -> dict[str, Any]:
    db = SessionLocal()
    try:
        return execute_schedule_run(db, uuid.UUID(run_id))
    finally:
        db.close()
