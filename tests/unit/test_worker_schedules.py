import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import gerar_hash_senha
from app.models.ingestion import IngestionRun
from app.models.usuario import Usuario
from app.models.worker_schedule import WorkerSchedule, WorkerScheduleControl, WorkerScheduleRun
from app.updates.models import PendingUpdate, UpdateScanRun
from app.worker_schedules.schemas import IntervalRecurrence
from app.worker_schedules.service import (
    dispatch_due_schedules,
    execute_schedule_run,
    next_occurrences,
    recover_stale_run,
    set_schedule_enabled,
)


@pytest.mark.parametrize(
    ("after", "expected"),
    [
        (datetime(2026, 12, 14, 0, 0, tzinfo=UTC), datetime(2026, 12, 14, 3, 30, tzinfo=UTC)),
        (datetime(2026, 12, 14, 3, 0, tzinfo=UTC), datetime(2026, 12, 14, 3, 30, tzinfo=UTC)),
        (datetime(2027, 1, 1, 4, 0, tzinfo=UTC), datetime(2027, 1, 2, 3, 30, tzinfo=UTC)),
    ],
)
def test_daily_schedule_uses_brasilia_calendar_boundaries(
    after: datetime,
    expected: datetime,
) -> None:
    upcoming = next_occurrences({"type": "daily", "time": "00:30"}, count=1, after=after)
    assert upcoming == [expected]


def test_weekly_schedule_uses_brasilia_weekday_and_time() -> None:
    upcoming = next_occurrences(
        {"type": "weekly", "weekdays": ["monday", "friday"], "time": "06:00"},
        count=2,
        after=datetime(2026, 12, 14, 3, 0, tzinfo=UTC),
    )
    assert upcoming == [
        datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
        datetime(2026, 12, 18, 9, 0, tzinfo=UTC),
    ]


def test_interval_schedule_has_minimum_of_15_minutes() -> None:
    with pytest.raises(ValueError):
        IntervalRecurrence(type="interval", interval_minutes=14)
    assert next_occurrences(
        {"type": "interval", "interval_minutes": 15},
        count=2,
        after=datetime(2026, 12, 14, 3, 0, tzinfo=UTC),
    ) == [
        datetime(2026, 12, 14, 3, 15, tzinfo=UTC),
        datetime(2026, 12, 14, 3, 30, tzinfo=UTC),
    ]


def test_schedule_preview_contract(client: TestClient) -> None:
    response = client.post(
        "/workers/schedules/preview",
        json={"schedule": {"type": "daily", "time": "06:00"}, "count": 2},
    )
    assert response.status_code == 200
    assert response.json()["timezone"] == "America/Sao_Paulo"
    assert len(response.json()["next_runs"]) == 2


def test_worker_schedule_openapi_contract(client: TestClient) -> None:
    openapi = client.get("/openapi.json").json()
    assert "worker-schedules" in {tag["name"] for tag in openapi["tags"]}
    expected_paths = {
        "/workers/schedules/catalog",
        "/workers/schedules/preview",
        "/workers/schedules",
        "/workers/schedules/{schedule_id}",
        "/workers/schedules/{schedule_id}/pause",
        "/workers/schedules/{schedule_id}/resume",
        "/workers/schedules/{schedule_id}/run",
        "/workers/schedules/{schedule_id}/runs",
        "/workers/schedules/{schedule_id}/runs/{run_id}",
    }
    assert expected_paths <= set(openapi["paths"])
    create_schema_ref = openapi["paths"]["/workers/schedules"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]["$ref"]
    create_schema_name = create_schema_ref.rsplit("/", 1)[-1]
    assert openapi["components"]["schemas"][create_schema_name]["additionalProperties"] is False
    catalog_ref = openapi["paths"]["/workers/schedules/catalog"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["$ref"]
    catalog_schema_name = catalog_ref.rsplit("/", 1)[-1]
    assert openapi["components"]["schemas"][catalog_schema_name]["additionalProperties"] is False


def test_schedule_crud_and_history_survive_removal(client: TestClient) -> None:
    create = client.post(
        "/workers/schedules",
        json={
            "name": "Atualizações diárias",
            "schedule": {"type": "daily", "time": "06:00"},
        },
    )
    assert create.status_code == 201
    schedule = create.json()
    schedule_id = schedule["id"]
    initial_next_run = schedule["next_run_at"]
    assert schedule["job_type"] == "updates"
    assert schedule["mode"] == "check_only"
    assert schedule["timezone"] == "America/Sao_Paulo"
    assert schedule["next_run_at"] is not None

    patch = client.patch(f"/workers/schedules/{schedule_id}", json={"mode": "auto_ingest"})
    assert patch.status_code == 200
    assert patch.json()["mode"] == "auto_ingest"
    assert patch.json()["next_run_at"] == initial_next_run
    assert client.patch(f"/workers/schedules/{schedule_id}", json={"name": None}).status_code == 422

    paused = client.post(f"/workers/schedules/{schedule_id}/pause")
    assert paused.status_code == 200
    assert paused.json()["enabled"] is False
    assert paused.json()["next_run_at"] is None

    resumed = client.post(f"/workers/schedules/{schedule_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["enabled"] is True

    removed = client.delete(f"/workers/schedules/{schedule_id}")
    assert removed.status_code == 204
    assert client.get(f"/workers/schedules/{schedule_id}").status_code == 404
    history = client.get(f"/workers/schedules/{schedule_id}/runs")
    assert history.status_code == 200
    assert history.json()["total"] == 0


def test_non_admin_can_read_but_cannot_manage_schedule(
    client: TestClient,
    db_session: Session,
) -> None:
    user = Usuario(
        username="schedule-reader",
        nome="Schedule Reader",
        senha_hash=gerar_hash_senha("senha-forte-123"),
        is_admin=False,
        ativo=True,
    )
    db_session.add(user)
    db_session.commit()
    login = client.post("/auth/login", json={"username": user.username, "password": "senha-forte-123"})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/workers/schedules", headers=headers).status_code == 200
    denied = client.post(
        "/workers/schedules",
        headers=headers,
        json={"name": "Sem permissão", "schedule": {"type": "daily", "time": "06:00"}},
    )
    assert denied.status_code == 403


def test_dispatcher_persists_one_due_occurrence_and_advances_schedule(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.worker_schedules import tasks

    now = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)
    schedule = WorkerSchedule(
        name="Scanner",
        job_type="updates",
        enabled=True,
        mode="check_only",
        schedule={"type": "daily", "time": "00:30"},
        scopes=None,
        timezone="America/Sao_Paulo",
        next_run_at=datetime(2026, 12, 14, 3, 30, tzinfo=UTC),
    )
    db_session.add_all([schedule, WorkerScheduleControl(id=1)])
    db_session.commit()
    sent: list[str] = []
    monkeypatch.setattr(tasks.execute_schedule_run_task, "delay", lambda run_id: sent.append(run_id))

    result = dispatch_due_schedules(db_session, now=now)

    assert result["due_runs_created"] == 1
    assert result["tasks_published"] == 1
    run = db_session.scalar(select(WorkerScheduleRun))
    assert run is not None
    assert run.scheduled_for == datetime(2026, 12, 14, 3, 30)
    assert run.trigger == "scheduled"
    db_session.refresh(schedule)
    assert schedule.next_run_at == datetime(2026, 12, 15, 3, 30)
    assert sent == [str(run.id)]


def test_auto_ingest_does_not_trust_ready_status_without_fresh_analysis(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.worker_schedules import service

    baseline = IngestionRun(id=uuid.uuid4(), tipo_fonte="dfp", ano=2025, status="sucesso", phase="complete")
    pending = PendingUpdate(
        fonte="dfp",
        ano=2025,
        status="ready_for_ingestion",
        artifact_url="https://example.test/dfp.zip",
        last_successful_run_id=baseline.id,
        change_summary=None,
    )
    schedule = WorkerSchedule(
        name="Atualização automática",
        job_type="updates",
        enabled=True,
        mode="auto_ingest",
        schedule={"type": "daily", "time": "06:00"},
        scopes=[{"fonte": "dfp", "anos": [2025]}],
        timezone="America/Sao_Paulo",
        next_run_at=datetime(2027, 1, 1, 9, 0, tzinfo=UTC),
    )
    db_session.add_all([baseline, pending, schedule, WorkerScheduleControl(id=1)])
    db_session.flush()
    run = WorkerScheduleRun(
        schedule_id=schedule.id,
        trigger="scheduled",
        status="queued",
        configuration_snapshot={
            "name": schedule.name,
            "job_type": "updates",
            "mode": "auto_ingest",
            "schedule": schedule.schedule,
            "scopes": schedule.scopes,
            "timezone": schedule.timezone,
        },
    )
    db_session.add(run)
    db_session.commit()
    monkeypatch.setattr(
        service,
        "run_scanner",
        lambda *args, **kwargs: {
            "status": "success",
            "coverage_status": "complete",
            "items": [{"fonte": "dfp", "ano": 2025, "artifact_decision": "changed", "pending_update_id": str(pending.id)}],
        },
    )
    monkeypatch.setattr(
        service,
        "trigger_update",
        lambda *args, **kwargs: pytest.fail("Ready status without a fresh content summary must not be ingested"),
    )

    result = execute_schedule_run(db_session, run.id)

    assert result["status"] == "completed"
    db_session.refresh(run)
    assert run.summary is not None
    assert run.summary["automatic_ingestion"]["queued"] == []
    assert run.summary["automatic_ingestion"]["skipped"] == [
        {"pending_update_id": str(pending.id), "reason": "content_change_not_confirmed"}
    ]


def test_scheduled_scan_waits_for_an_active_manual_scan(db_session: Session) -> None:
    schedule = WorkerSchedule(
        name="Atualizações",
        job_type="updates",
        enabled=True,
        mode="check_only",
        schedule={"type": "daily", "time": "06:00"},
        scopes=None,
        timezone="America/Sao_Paulo",
    )
    manual_scan = UpdateScanRun(status="running", summary={"trigger": "manual"})
    db_session.add(manual_scan)
    db_session.flush()
    control = WorkerScheduleControl(
        id=1,
        active_scan_run_id=manual_scan.id,
        active_scan_since=datetime(2026, 12, 14, 3, 0, tzinfo=UTC),
    )
    db_session.add_all([schedule, control])
    db_session.flush()
    run = WorkerScheduleRun(
        schedule_id=schedule.id,
        trigger="scheduled",
        status="queued",
        configuration_snapshot={
            "name": schedule.name,
            "job_type": schedule.job_type,
            "mode": schedule.mode,
            "schedule": schedule.schedule,
            "scopes": schedule.scopes,
            "timezone": schedule.timezone,
        },
    )
    db_session.add(run)
    db_session.commit()

    result = execute_schedule_run(db_session, run.id)

    assert result["status"] == "deferred"
    db_session.refresh(run)
    db_session.refresh(control)
    assert run.status == "queued"
    assert control.active_run_id is None
    assert control.active_scan_run_id == manual_scan.id


def test_recovery_releases_a_stale_manual_scanner_lock(db_session: Session) -> None:
    now = datetime(2026, 12, 14, 4, 0, tzinfo=UTC)
    scan_run = UpdateScanRun(status="running", summary={"trigger": "manual"})
    db_session.add(scan_run)
    db_session.flush()
    control = WorkerScheduleControl(
        id=1,
        active_scan_run_id=scan_run.id,
        active_scan_since=datetime(2026, 12, 14, 0, 0, tzinfo=UTC),
    )
    db_session.add(control)
    db_session.commit()

    assert recover_stale_run(db_session, now=now) == 1

    db_session.refresh(scan_run)
    db_session.refresh(control)
    assert scan_run.status == "failed"
    assert (scan_run.summary or {})["error"] == "scanner_stale_recovered"
    assert control.active_scan_run_id is None


def test_pause_cancels_queued_recurrence_but_keeps_manual_runs(db_session: Session) -> None:
    schedule = WorkerSchedule(
        name="Atualizações",
        job_type="updates",
        enabled=True,
        mode="check_only",
        schedule={"type": "daily", "time": "06:00"},
        scopes=None,
        timezone="America/Sao_Paulo",
        next_run_at=datetime(2026, 12, 15, 9, 0, tzinfo=UTC),
    )
    db_session.add(schedule)
    db_session.flush()
    recurring = WorkerScheduleRun(
        schedule_id=schedule.id,
        trigger="scheduled",
        status="queued",
        configuration_snapshot={},
    )
    manual = WorkerScheduleRun(
        schedule_id=schedule.id,
        trigger="manual",
        status="queued",
        configuration_snapshot={},
    )
    db_session.add_all([recurring, manual])
    db_session.commit()

    set_schedule_enabled(db_session, schedule, enabled=False, actor="admin")

    db_session.refresh(recurring)
    db_session.refresh(manual)
    assert recurring.status == "cancelled"
    assert (recurring.summary or {})["reason"] == "schedule_paused"
    assert manual.status == "queued"
    assert schedule.enabled is False
    assert schedule.next_run_at is None
