from __future__ import annotations

import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import get_settings
from app.models.ingestion import IngestionRun
from app.models.sincronizacao import ExecucaoSincronizacao
from app.models.worker_schedule import WorkerSchedule, WorkerScheduleControl, WorkerScheduleRun
from app.services.ingestion.source_registry import listar_fontes
from app.updates.models import PendingUpdate, UpdateScanRun
from app.updates.service import (
    _successful_ingested_years,
    create_scan_run,
    get_source_url,
    run_scanner,
    trigger_update,
)
from app.worker_schedules.schemas import (
    Recurrence,
    ScheduleConfiguration,
    ScheduleScope,
)

TIMEZONE: Literal["America/Sao_Paulo"] = "America/Sao_Paulo"
_ZONE = ZoneInfo(TIMEZONE)
_WEEKDAY = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}
_IN_PROGRESS = {"queued", "running"}


def utc_now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def recurrence_payload(recurrence: Recurrence | dict[str, Any]) -> dict[str, Any]:
    if isinstance(recurrence, dict):
        return recurrence
    return recurrence.model_dump(mode="json")


def next_occurrences(
    recurrence: Recurrence | dict[str, Any],
    *,
    count: int,
    after: datetime | None = None,
    interval_anchor: datetime | None = None,
) -> list[datetime]:
    """Return future instants in UTC for recurrence configured in Brasilia time."""
    config = recurrence_payload(recurrence)
    cursor = (after or utc_now()).astimezone(_ZONE)
    results: list[datetime] = []
    if config["type"] == "interval":
        step = timedelta(minutes=int(config["interval_minutes"]))
        anchor = (interval_anchor or cursor.astimezone(UTC)).astimezone(UTC)
        candidate = anchor + step
        while candidate <= cursor.astimezone(UTC):
            candidate += step
        for _ in range(count):
            results.append(candidate)
            candidate += step
        return results

    local_time = time.fromisoformat(str(config["time"]))
    weekdays = (
        set(range(7))
        if config["type"] == "daily"
        else {_WEEKDAY[str(day)] for day in config["weekdays"]}
    )
    day = cursor.date()
    while len(results) < count:
        candidate_local = datetime.combine(day, local_time, tzinfo=_ZONE)
        if day.weekday() in weekdays and candidate_local > cursor:
            results.append(candidate_local.astimezone(UTC))
        day += timedelta(days=1)
    return results


def validate_scopes(scopes: list[ScheduleScope] | list[dict[str, Any]] | None) -> None:
    if scopes is None:
        return
    sources = {source.fonte for source in listar_fontes() if source.fonte != "fii"}
    seen: set[str] = set()
    for raw in scopes:
        scope = raw if isinstance(raw, ScheduleScope) else ScheduleScope.model_validate(raw)
        if scope.fonte not in sources:
            raise ValueError(f"Fonte nao suportada pelo scanner de Atualizacoes: {scope.fonte}")
        if scope.fonte in seen:
            raise ValueError(f"A fonte {scope.fonte} aparece mais de uma vez em scopes")
        seen.add(scope.fonte)
        if scope.fonte == "cadastro" and scope.anos:
            raise ValueError("Cadastro e um escopo global e nao aceita anos")
        if scope.anos and (len(set(scope.anos)) != len(scope.anos) or any(year < 1900 or year > 2200 for year in scope.anos)):
            raise ValueError(f"Lista de anos invalida para a fonte {scope.fonte}")


def available_sources(db: Session) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for source in listar_fontes():
        if source.fonte == "fii":
            continue
        years = [] if source.fonte == "cadastro" else _successful_ingested_years(db, source.fonte)
        sources.append({"fonte": source.fonte, "anos_mantidos": years, "escopo_global": source.fonte == "cadastro"})
    return sources


def resolve_scopes(db: Session, scopes: list[dict[str, Any]] | None) -> list[tuple[str, int | None, str | None]]:
    settings = get_settings()
    if scopes is None:
        sources = [source["fonte"] for source in available_sources(db)]
        configured = {name: None for name in sources}
    else:
        validate_scopes(scopes)
        configured = {str(item["fonte"]): item.get("anos") for item in scopes}
    resolved: list[tuple[str, int | None, str | None]] = []
    for source, years in configured.items():
        if source == "cadastro":
            resolved.append((source, None, None))
            continue
        selected_years = years if years else _successful_ingested_years(db, source)
        if not selected_years:
            resolved.append((source, None, None))
            continue
        resolved.extend((source, year, get_source_url(settings, source, year)) for year in selected_years)
    return resolved


def schedule_status(schedule: WorkerSchedule) -> str:
    if schedule.deleted_at is not None:
        return "deleted"
    if not schedule.enabled:
        return "paused"
    return "scheduled" if schedule.next_run_at is not None else "pending"


def create_schedule(db: Session, config: ScheduleConfiguration, actor: str | None) -> WorkerSchedule:
    validate_scopes(config.scopes)
    now = utc_now()
    schedule = WorkerSchedule(
        name=config.name,
        job_type=config.job_type,
        enabled=config.enabled,
        mode=config.mode,
        schedule=recurrence_payload(config.schedule),
        scopes=None if config.scopes is None else [item.model_dump(mode="json") for item in config.scopes],
        timezone=TIMEZONE,
        next_run_at=next_occurrences(config.schedule, count=1, after=now)[0] if config.enabled else None,
        created_by=actor,
        updated_by=actor,
    )
    db.add(schedule)
    db.commit()
    db.refresh(schedule)
    return schedule


def list_schedules(
    db: Session,
    *,
    offset: int,
    limit: int,
    enabled: bool | None,
    job_type: str | None,
) -> tuple[list[WorkerSchedule], int]:
    filters: list[ColumnElement[bool]] = [WorkerSchedule.deleted_at.is_(None)]
    if enabled is not None:
        filters.append(WorkerSchedule.enabled == enabled)
    if job_type is not None:
        filters.append(WorkerSchedule.job_type == job_type)
    total = int(db.scalar(select(func.count(WorkerSchedule.id)).where(*filters)) or 0)
    rows = list(
        db.scalars(
            select(WorkerSchedule)
            .where(*filters)
            .order_by(WorkerSchedule.created_at.desc(), WorkerSchedule.id)
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return rows, total


def get_schedule(db: Session, schedule_id: uuid.UUID, *, include_deleted: bool = False) -> WorkerSchedule | None:
    schedule = db.get(WorkerSchedule, schedule_id)
    if schedule is not None and schedule.deleted_at is not None and not include_deleted:
        return None
    return schedule


def update_schedule(
    db: Session,
    schedule: WorkerSchedule,
    values: dict[str, Any],
    actor: str | None,
) -> WorkerSchedule:
    if "scopes" in values:
        validate_scopes(values["scopes"])
        values["scopes"] = None if values["scopes"] is None else [
            item.model_dump(mode="json") if isinstance(item, ScheduleScope) else item for item in values["scopes"]
        ]
    if "schedule" in values and values["schedule"] is not None:
        values["schedule"] = recurrence_payload(values["schedule"])
    for key, value in values.items():
        setattr(schedule, key, value)
    schedule.updated_by = actor
    if "schedule" in values or "enabled" in values:
        if schedule.enabled:
            schedule.next_run_at = next_occurrences(schedule.schedule, count=1, after=utc_now())[0]
        else:
            schedule.next_run_at = None
            _cancel_unstarted_scheduled_runs(db, schedule.id, reason="schedule_paused")
    db.commit()
    db.refresh(schedule)
    return schedule


def set_schedule_enabled(
    db: Session,
    schedule: WorkerSchedule,
    *,
    enabled: bool,
    actor: str | None,
) -> WorkerSchedule:
    schedule.enabled = enabled
    schedule.updated_by = actor
    schedule.next_run_at = next_occurrences(schedule.schedule, count=1, after=utc_now())[0] if enabled else None
    if not enabled:
        _cancel_unstarted_scheduled_runs(db, schedule.id, reason="schedule_paused")
    db.commit()
    db.refresh(schedule)
    return schedule


def remove_schedule(db: Session, schedule: WorkerSchedule, actor: str | None) -> None:
    schedule.enabled = False
    schedule.next_run_at = None
    schedule.deleted_at = utc_now()
    schedule.updated_by = actor
    _cancel_unstarted_scheduled_runs(db, schedule.id, reason="schedule_deleted")
    db.commit()


def _cancel_unstarted_scheduled_runs(db: Session, schedule_id: uuid.UUID, *, reason: str) -> None:
    now = utc_now()
    pending_runs = db.scalars(
        select(WorkerScheduleRun).where(
            WorkerScheduleRun.schedule_id == schedule_id,
            WorkerScheduleRun.trigger == "scheduled",
            WorkerScheduleRun.status == "queued",
        )
    ).all()
    for run in pending_runs:
        run.status = "cancelled"
        run.finished_at = now
        run.summary = {"status": "cancelled", "reason": reason}


def _snapshot(schedule: WorkerSchedule) -> dict[str, Any]:
    return {
        "name": schedule.name,
        "job_type": schedule.job_type,
        "mode": schedule.mode,
        "schedule": schedule.schedule,
        "scopes": schedule.scopes,
        "timezone": schedule.timezone,
    }


def create_manual_run(db: Session, schedule: WorkerSchedule, actor: str | None) -> WorkerScheduleRun:
    run = WorkerScheduleRun(
        schedule_id=schedule.id,
        trigger="manual",
        status="queued",
        configuration_snapshot=_snapshot(schedule),
        created_by=actor,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def list_schedule_runs(
    db: Session, schedule_id: uuid.UUID, *, offset: int, limit: int
) -> tuple[list[WorkerScheduleRun], int]:
    filters = [WorkerScheduleRun.schedule_id == schedule_id]
    total = int(db.scalar(select(func.count(WorkerScheduleRun.id)).where(*filters)) or 0)
    rows = list(
        db.scalars(
            select(WorkerScheduleRun)
            .where(*filters)
            .order_by(WorkerScheduleRun.created_at.desc(), WorkerScheduleRun.id)
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return rows, total


def get_schedule_run(db: Session, schedule_id: uuid.UUID, run_id: uuid.UUID) -> WorkerScheduleRun | None:
    return db.scalar(
        select(WorkerScheduleRun).where(
            WorkerScheduleRun.id == run_id,
            WorkerScheduleRun.schedule_id == schedule_id,
        )
    )


def dispatch_due_schedules(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Persist one catch-up occurrence per due schedule and publish pending work."""
    from app.worker_schedules.tasks import execute_schedule_run_task

    instant = _aware(now or utc_now())
    recovery_count = recover_stale_run(db, now=instant)
    published = 0
    control = db.get(WorkerScheduleControl, 1)
    if control is not None and control.active_run_id is None:
        queued_runs = list(
            db.scalars(select(WorkerScheduleRun).where(WorkerScheduleRun.status == "queued")).all()
        )
        for run in queued_runs:
            execute_schedule_run_task.delay(str(run.id))
            published += 1

    due_schedules = list(
        db.scalars(
            select(WorkerSchedule)
            .where(
                WorkerSchedule.enabled.is_(True),
                WorkerSchedule.deleted_at.is_(None),
                WorkerSchedule.next_run_at.is_not(None),
                WorkerSchedule.next_run_at <= instant,
            )
            .order_by(WorkerSchedule.next_run_at, WorkerSchedule.id)
        ).all()
    )
    created = 0
    for schedule in due_schedules:
        active = db.scalar(
            select(WorkerScheduleRun.id)
            .where(WorkerScheduleRun.schedule_id == schedule.id, WorkerScheduleRun.status.in_(tuple(_IN_PROGRESS)))
            .limit(1)
        )
        if active is not None or schedule.next_run_at is None:
            continue
        due_at = _aware(schedule.next_run_at)
        run = WorkerScheduleRun(
            schedule_id=schedule.id,
            scheduled_for=due_at,
            trigger="scheduled",
            status="queued",
            configuration_snapshot=_snapshot(schedule),
        )
        db.add(run)
        next_run = next_occurrences(
            schedule.schedule,
            count=1,
            after=instant,
            interval_anchor=due_at,
        )[0]
        claim = db.execute(
            update(WorkerSchedule)
            .where(
                WorkerSchedule.id == schedule.id,
                WorkerSchedule.enabled.is_(True),
                WorkerSchedule.deleted_at.is_(None),
                WorkerSchedule.next_run_at == schedule.next_run_at,
            )
            .values(next_run_at=next_run)
        )
        if cast(CursorResult[Any], claim).rowcount != 1:
            db.rollback()
            continue
        # Commit the unique occurrence together with advancing next_run_at. If another
        # dispatcher races this insert, the occurrence constraint elects one winner.
        try:
            db.commit()
        except Exception:
            db.rollback()
            continue
        db.refresh(run)
        execute_schedule_run_task.delay(str(run.id))
        created += 1
        published += 1
    return {"due_runs_created": created, "tasks_published": published, "runs_recovered": recovery_count}


def recover_stale_run(db: Session, *, now: datetime) -> int:
    control = db.get(WorkerScheduleControl, 1)
    if control is None:
        return 0
    stale_after = timedelta(hours=3)
    recovered = 0
    if (
        control.active_run_id is not None
        and control.active_since is not None
        and now - _aware(control.active_since) > stale_after
    ):
        run = db.get(WorkerScheduleRun, control.active_run_id)
        if run is not None and run.status == "running":
            run.status = "queued"
            run.started_at = None
            # The scanner run is reused and rerun idempotently on the next delivery.
            if run.scan_run_id == control.active_scan_run_id:
                control.active_scan_run_id = None
                control.active_scan_since = None
        control.active_run_id = None
        control.active_since = None
        recovered += 1
    if (
        control.active_scan_run_id is not None
        and control.active_scan_since is not None
        and now - _aware(control.active_scan_since) > stale_after
    ):
        scan_run = db.get(UpdateScanRun, control.active_scan_run_id)
        schedule_run = db.scalar(
            select(WorkerScheduleRun).where(WorkerScheduleRun.scan_run_id == control.active_scan_run_id)
        )
        if schedule_run is not None and schedule_run.status == "running":
            schedule_run.status = "queued"
            schedule_run.started_at = None
        elif scan_run is not None and scan_run.status in {"queued", "running"}:
            scan_run.status = "failed"
            scan_run.finished_at = now
            scan_run.summary = {
                **(scan_run.summary or {}),
                "status": "failed",
                "error": "scanner_stale_recovered",
            }
        control.active_scan_run_id = None
        control.active_scan_since = None
        recovered += 1
    if recovered:
        db.commit()
    return recovered


def execute_schedule_run(db: Session, run_id: uuid.UUID) -> dict[str, Any]:
    run = db.get(WorkerScheduleRun, run_id)
    if run is None or run.status != "queued":
        return {"status": "ignored"}
    control = db.get(WorkerScheduleControl, 1)
    if control is None:
        raise RuntimeError("worker schedule control row is missing; apply the worker schedules migration")
    now = utc_now()
    claimed = db.execute(
        update(WorkerScheduleControl)
        .where(WorkerScheduleControl.id == 1, WorkerScheduleControl.active_run_id.is_(None))
        .values(active_run_id=run.id, active_since=now)
    )
    if cast(CursorResult[Any], claimed).rowcount != 1:
        db.rollback()
        return {"status": "deferred", "run_id": str(run.id)}
    run.status = "running"
    run.started_at = now
    schedule = db.get(WorkerSchedule, run.schedule_id) if run.schedule_id is not None else None
    if schedule is not None:
        schedule.last_run_at = now
    scan_run = db.get(UpdateScanRun, run.scan_run_id) if run.scan_run_id else None
    if scan_run is None:
        scan_run = create_scan_run(db, trigger="scheduled" if run.trigger == "scheduled" else "manual")
        run.scan_run_id = scan_run.id
    db.commit()

    try:
        snapshot = run.configuration_snapshot
        resolved = resolve_scopes(db, snapshot.get("scopes"))
        requested_scopes = [(source, year, url) for source, year, url in resolved]
        result = run_scanner(
            db,
            scan_run_id=scan_run.id,
            trigger="scheduled" if run.trigger == "scheduled" else "manual",
            scopes=requested_scopes,
            force_analysis=True,
        )
        if result.get("status") == "deferred":
            run.status = "queued"
            run.started_at = None
            run.finished_at = None
            db.commit()
            return {"status": "deferred", "run_id": str(run.id), "scan_run_id": str(scan_run.id)}
        auto: dict[str, list[dict[str, str]]] = {"queued": [], "skipped": []}
        if snapshot.get("mode") == "auto_ingest":
            for item in result.get("items", []):
                pending_id = item.get("pending_update_id")
                if not pending_id or item.get("artifact_decision") != "changed":
                    continue
                pending = db.get(PendingUpdate, uuid.UUID(str(pending_id)))
                if pending is None:
                    auto["skipped"].append({"pending_update_id": pending_id, "reason": "pending_update_missing"})
                    continue
                summary = pending.change_summary or {}
                baseline_ok = pending.last_successful_run_id is not None
                active_execution = db.scalar(
                    select(ExecucaoSincronizacao.id)
                    .where(
                        ExecucaoSincronizacao.tipo_fonte == pending.fonte,
                        ExecucaoSincronizacao.ano == pending.ano,
                        ExecucaoSincronizacao.status.in_(
                            ["agendada", "em_execucao", "aguardando_ingestao"]
                        ),
                    )
                    .limit(1)
                )
                active_ingestion_run = db.scalar(
                    select(IngestionRun.id)
                    .where(
                        IngestionRun.tipo_fonte == pending.fonte,
                        IngestionRun.ano == pending.ano,
                        IngestionRun.phase != "complete",
                        IngestionRun.status.notin_(
                            ["sucesso", "sucesso_com_alerta", "sem_alteracao", "skipped", "falha", "quality_fail", "cancelada"]
                        ),
                    )
                    .limit(1)
                )
                confirmed = (
                    pending.status == "ready_for_ingestion"
                    and summary.get("content_changed") is True
                    and int(summary.get("total_changes") or 0) > 0
                    and not summary.get("required_missing")
                )
                skip_reason = (
                    "missing_successful_baseline"
                    if not baseline_ok
                    else "active_ingestion_exists"
                    if active_execution is not None or active_ingestion_run is not None
                    else "content_change_not_confirmed"
                    if not confirmed
                    else None
                )
                if skip_reason is not None:
                    auto["skipped"].append({"pending_update_id": pending_id, "reason": skip_reason})
                    continue
                try:
                    task_id = trigger_update(db, pending.id, user=f"schedule:{run.schedule_id}")
                    auto["queued"].append({"pending_update_id": pending_id, "task_id": task_id})
                except Exception as exc:
                    db.rollback()
                    auto["skipped"].append(
                        {"pending_update_id": pending_id, "reason": f"{type(exc).__name__}: {exc}"}
                    )
            result["automatic_ingestion"] = auto
        run.summary = result
        run.status = "completed" if result.get("status") == "success" else "failed"
        run.error = None
        run.finished_at = utc_now()
        if schedule is not None:
            if run.status == "completed" and result.get("coverage_status") == "complete":
                schedule.last_successful_run_at = run.finished_at
                schedule.latest_error = None
            elif run.status == "completed":
                issue_items = [
                    item for item in result.get("items", [])
                    if item.get("artifact_decision") in {"unknown", "error"}
                    or item.get("decision_reason") == "no_successful_ingestion_baseline"
                ]
                schedule.latest_error = "; ".join(
                    f"{item.get('fonte')}/{item.get('ano')}: {item.get('decision_reason')}"
                    for item in issue_items[:10]
                )[:2000] or "Cobertura parcial da verificação."
        db.commit()
        return {"status": run.status, "run_id": str(run.id), "scan_run_id": str(scan_run.id)}
    except Exception as exc:
        db.rollback()
        run = db.get(WorkerScheduleRun, run_id)
        schedule = db.get(WorkerSchedule, run.schedule_id) if run and run.schedule_id else None
        if run is not None:
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"[:2000]
            run.finished_at = utc_now()
        if schedule is not None:
            schedule.latest_error = f"{type(exc).__name__}: {exc}"[:2000]
        if run is not None and run.scan_run_id is not None:
            scan_run = db.get(UpdateScanRun, run.scan_run_id)
            if scan_run is not None and scan_run.status in {"queued", "running"}:
                scan_run.status = "failed"
                scan_run.finished_at = utc_now()
                scan_run.summary = {
                    "trigger": "scheduled" if run and run.trigger == "scheduled" else "manual",
                    "status": "failed",
                    "error": str(exc),
                }
        db.commit()
        raise
    finally:
        control = db.get(WorkerScheduleControl, 1)
        if control is not None and control.active_run_id == run_id:
            control.active_run_id = None
            control.active_since = None
            db.commit()


def enrich_run_summary(db: Session, run: WorkerScheduleRun) -> dict[str, Any] | None:
    if run.summary is None:
        return None
    from app.models.ingestion import IngestionRun
    from app.models.sincronizacao import ExecucaoSincronizacao

    summary = dict(run.summary)
    outcomes: list[dict[str, Any]] = []
    for item in summary.get("items", []):
        pending_id = item.get("pending_update_id")
        if not pending_id:
            continue
        pending = db.get(PendingUpdate, uuid.UUID(str(pending_id)))
        if pending is None:
            continue
        entry: dict[str, Any] = {"pending_update_id": pending_id, "status": pending.status}
        if pending.current_execution_id:
            execution = db.get(ExecucaoSincronizacao, pending.current_execution_id)
            entry["execution"] = None if execution is None else {"id": str(execution.id), "status": execution.status}
        elif pending.ingestion_task_id:
            execution = db.scalar(
                select(ExecucaoSincronizacao).where(ExecucaoSincronizacao.id_tarefa == pending.ingestion_task_id)
            )
            if execution is not None:
                entry["execution"] = {"id": str(execution.id), "status": execution.status}
        ingestion_run_id = pending.current_run_id or pending.last_successful_run_id or pending.last_failed_run_id
        if ingestion_run_id:
            ingestion = db.get(IngestionRun, ingestion_run_id)
            entry["ingestion"] = None if ingestion is None else {"id": str(ingestion.id), "status": ingestion.status}
            if ingestion is not None and ingestion.execucao_sincronizacao_id:
                execution = db.get(ExecucaoSincronizacao, ingestion.execucao_sincronizacao_id)
                entry["execution"] = None if execution is None else {
                    "id": str(execution.id),
                    "status": execution.status,
                }
        outcomes.append(entry)
    summary["ingestion_outcomes"] = outcomes
    accepted = len((summary.get("automatic_ingestion") or {}).get("queued", []))
    summary["automatic_ingestion_accepted_count"] = accepted
    return summary
