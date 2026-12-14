from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.auth import AutenticacaoApi, autenticar_requisicao, exigir_admin_api
from app.api.deps import DbSession
from app.models.worker_schedule import WorkerSchedule, WorkerScheduleRun
from app.worker_schedules.schemas import (
    DailyRecurrenceOption,
    IntervalRecurrenceOption,
    ScheduleCatalogJob,
    ScheduleCatalogMode,
    ScheduleCatalogResponse,
    ScheduleCatalogScopeDefaults,
    ScheduleCatalogSource,
    ScheduleCreate,
    ScheduleListResponse,
    SchedulePatch,
    SchedulePreviewRequest,
    SchedulePreviewResponse,
    ScheduleResponse,
    ScheduleRunListResponse,
    ScheduleRunQueuedResponse,
    ScheduleRunResponse,
    WeeklyRecurrenceOption,
)
from app.worker_schedules.service import (
    TIMEZONE,
    available_sources,
    create_manual_run,
    create_schedule,
    enrich_run_summary,
    get_schedule,
    get_schedule_run,
    list_schedule_runs,
    list_schedules,
    next_occurrences,
    remove_schedule,
    schedule_status,
    set_schedule_enabled,
    update_schedule,
)
from app.worker_schedules.tasks import execute_schedule_run_task

router = APIRouter()


def _actor(auth: AutenticacaoApi) -> str:
    if auth.usuario is None:
        return "system"
    return str(auth.usuario.username)


def _require_admin(auth: AutenticacaoApi) -> str:
    exigir_admin_api(auth)
    return _actor(auth)


def _schedule_response(schedule: WorkerSchedule) -> ScheduleResponse:
    return ScheduleResponse(
        id=schedule.id,
        name=schedule.name,
        job_type=schedule.job_type,
        enabled=schedule.enabled,
        mode=schedule.mode,
        schedule=schedule.schedule,
        scopes=schedule.scopes,
        timezone=schedule.timezone,
        status=schedule_status(schedule),
        next_run_at=schedule.next_run_at,
        last_run_at=schedule.last_run_at,
        last_successful_run_at=schedule.last_successful_run_at,
        latest_error=schedule.latest_error,
        created_by=schedule.created_by,
        updated_by=schedule.updated_by,
        created_at=schedule.created_at,
        updated_at=schedule.updated_at,
    )


def _run_response(db: DbSession, run: WorkerScheduleRun) -> ScheduleRunResponse:
    duration = None
    if run.started_at is not None:
        finished = run.finished_at or datetime.now(UTC)
        started = run.started_at if run.started_at.tzinfo else run.started_at.replace(tzinfo=UTC)
        if finished.tzinfo is None:
            finished = finished.replace(tzinfo=UTC)
        duration = max(0.0, (finished - started).total_seconds())
    return ScheduleRunResponse(
        id=run.id,
        schedule_id=run.schedule_id,
        status=run.status,
        trigger=run.trigger,
        scheduled_for=run.scheduled_for,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_seconds=duration,
        scan_run_id=run.scan_run_id,
        configuration_snapshot=run.configuration_snapshot,
        summary=enrich_run_summary(db, run),
        error=run.error,
        created_by=run.created_by,
    )


@router.get(
    "/catalog",
    response_model=ScheduleCatalogResponse,
    dependencies=[Depends(autenticar_requisicao)],
    summary="Consultar catálogo de agendamentos",
    description=(
        "Lista os tipos de job, modos, recorrências, intervalo mínimo e fontes suportadas. "
        "A fonte `fii` não aparece porque segue seu fluxo de descoberta próprio; `cadastro` é global."
    ),
)
def get_catalog(db: DbSession) -> ScheduleCatalogResponse:
    return ScheduleCatalogResponse(
        timezone=TIMEZONE,
        jobs=[ScheduleCatalogJob(job_type="updates", name="Atualizações")],
        modes=[
            ScheduleCatalogMode(
                mode="check_only",
                description="Verifica alterações e prepara atualizações para aprovação manual.",
            ),
            ScheduleCatalogMode(
                mode="auto_ingest",
                description="Revalida alterações de conteúdo e enfileira as elegíveis.",
            ),
        ],
        recurrences=[
            DailyRecurrenceOption(type="daily", time_format="HH:MM"),
            WeeklyRecurrenceOption(
                type="weekly",
                weekdays=["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"],
                time_format="HH:MM",
            ),
            IntervalRecurrenceOption(type="interval", interval_minutes_min=15),
        ],
        sources=[ScheduleCatalogSource.model_validate(source) for source in available_sources(db)],
        scope_defaults=ScheduleCatalogScopeDefaults(
            scopes_omitted="Todas as fontes suportadas e anos com ingestão bem-sucedida.",
            years_omitted="Todos os anos mantidos para a fonte selecionada.",
        ),
    )


@router.post(
    "/preview",
    response_model=SchedulePreviewResponse,
    dependencies=[Depends(autenticar_requisicao)],
    summary="Pré-visualizar próximas execuções",
    description="Calcula até 20 próximas execuções em `America/Sao_Paulo` sem persistir um agendamento.",
)
def preview_schedule(body: SchedulePreviewRequest) -> SchedulePreviewResponse:
    return SchedulePreviewResponse(
        timezone=TIMEZONE,
        next_runs=next_occurrences(body.schedule, count=body.count),
    )


@router.get(
    "",
    response_model=ScheduleListResponse,
    dependencies=[Depends(autenticar_requisicao)],
    summary="Listar agendamentos de workers",
    description="Lista configurações ativas e pausadas. Execuções manuais também aparecem no histórico.",
)
def get_schedules(
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=500)] = 100,
    enabled: bool | None = None,
    job_type: str | None = None,
) -> ScheduleListResponse:
    rows, total = list_schedules(
        db,
        offset=(page - 1) * page_size,
        limit=page_size,
        enabled=enabled,
        job_type=job_type,
    )
    return ScheduleListResponse(
        dados=[_schedule_response(row) for row in rows],
        pagina=page,
        tamanho_pagina=page_size,
        total=total,
    )


@router.post(
    "",
    response_model=ScheduleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Criar agendamento de worker",
    description=(
        "Cria um agendamento para `updates`. O modo padrão é `check_only`; `auto_ingest` deve ser informado "
        "explicitamente. Horários usam `America/Sao_Paulo` e intervalos aceitam no mínimo 15 minutos."
    ),
)
def post_schedule(
    body: ScheduleCreate,
    db: DbSession,
    auth: Annotated[AutenticacaoApi, Depends(autenticar_requisicao)],
) -> ScheduleResponse:
    actor = _require_admin(auth)
    try:
        return _schedule_response(create_schedule(db, body, actor))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/{schedule_id}",
    response_model=ScheduleResponse,
    dependencies=[Depends(autenticar_requisicao)],
    summary="Obter configuração e estado do agendamento",
)
def get_schedule_detail(schedule_id: uuid.UUID, db: DbSession) -> ScheduleResponse:
    schedule = get_schedule(db, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Agendamento não encontrado")
    return _schedule_response(schedule)


@router.patch(
    "/{schedule_id}",
    response_model=ScheduleResponse,
    summary="Editar agendamento",
    description="Atualiza nome, modo, recorrência, escopos ou estado. Alterar a configuração recalcula a próxima execução.",
)
def patch_schedule(
    schedule_id: uuid.UUID,
    body: SchedulePatch,
    db: DbSession,
    auth: Annotated[AutenticacaoApi, Depends(autenticar_requisicao)],
) -> ScheduleResponse:
    actor = _require_admin(auth)
    schedule = get_schedule(db, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Agendamento não encontrado")
    values = body.model_dump(exclude_unset=True)
    values = {key: value for key, value in values.items() if value is not None or key == "scopes"}
    if not values:
        raise HTTPException(status_code=422, detail="Informe ao menos um campo para atualizar")
    try:
        return _schedule_response(update_schedule(db, schedule, values, actor))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete(
    "/{schedule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remover agendamento",
    description="Desativa o agendamento; suas execuções continuam disponíveis pelo identificador original.",
)
def delete_schedule(
    schedule_id: uuid.UUID,
    db: DbSession,
    auth: Annotated[AutenticacaoApi, Depends(autenticar_requisicao)],
) -> None:
    actor = _require_admin(auth)
    schedule = get_schedule(db, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Agendamento não encontrado")
    remove_schedule(db, schedule, actor)


@router.post(
    "/{schedule_id}/pause",
    response_model=ScheduleResponse,
    summary="Pausar agendamento",
    description=(
        "Pausa novas ocorrências e cancela execuções recorrentes ainda enfileiradas. "
        "Uma execução já iniciada continua até terminar."
    ),
)
def pause_schedule(
    schedule_id: uuid.UUID,
    db: DbSession,
    auth: Annotated[AutenticacaoApi, Depends(autenticar_requisicao)],
) -> ScheduleResponse:
    actor = _require_admin(auth)
    schedule = get_schedule(db, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Agendamento não encontrado")
    return _schedule_response(set_schedule_enabled(db, schedule, enabled=False, actor=actor))


@router.post(
    "/{schedule_id}/resume",
    response_model=ScheduleResponse,
    summary="Retomar agendamento",
    description="Reativa a recorrência e calcula a próxima execução futura sem reproduzir ocorrências antigas.",
)
def resume_schedule(
    schedule_id: uuid.UUID,
    db: DbSession,
    auth: Annotated[AutenticacaoApi, Depends(autenticar_requisicao)],
) -> ScheduleResponse:
    actor = _require_admin(auth)
    schedule = get_schedule(db, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Agendamento não encontrado")
    return _schedule_response(set_schedule_enabled(db, schedule, enabled=True, actor=actor))


@router.post(
    "/{schedule_id}/run",
    response_model=ScheduleRunQueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Executar agendamento agora",
    description="Enfileira uma execução imediata usando o modo e escopos salvos no agendamento.",
)
def run_schedule_now(
    schedule_id: uuid.UUID,
    db: DbSession,
    auth: Annotated[AutenticacaoApi, Depends(autenticar_requisicao)],
) -> ScheduleRunQueuedResponse:
    actor = _require_admin(auth)
    schedule = get_schedule(db, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Agendamento não encontrado")
    run = create_manual_run(db, schedule, actor)
    execute_schedule_run_task.delay(str(run.id))
    return ScheduleRunQueuedResponse(status="queued", run_id=run.id)


@router.get(
    "/{schedule_id}/runs",
    response_model=ScheduleRunListResponse,
    dependencies=[Depends(autenticar_requisicao)],
    summary="Listar histórico do agendamento",
)
def get_schedule_runs(
    schedule_id: uuid.UUID,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=500)] = 100,
) -> ScheduleRunListResponse:
    if get_schedule(db, schedule_id, include_deleted=True) is None:
        raise HTTPException(status_code=404, detail="Agendamento não encontrado")
    rows, total = list_schedule_runs(db, schedule_id, offset=(page - 1) * page_size, limit=page_size)
    return ScheduleRunListResponse(
        dados=[_run_response(db, run) for run in rows],
        pagina=page,
        tamanho_pagina=page_size,
        total=total,
    )


@router.get(
    "/{schedule_id}/runs/{run_id}",
    response_model=ScheduleRunResponse,
    dependencies=[Depends(autenticar_requisicao)],
    summary="Detalhar execução do agendamento",
    description=(
        "Inclui o snapshot de configuração, resumo por fonte/ano, decisões automáticas, scanner associado e "
        "estado atual das ingestões vinculadas. A aceitação na fila não significa que a ingestão terminou."
    ),
)
def get_schedule_run_detail(schedule_id: uuid.UUID, run_id: uuid.UUID, db: DbSession) -> ScheduleRunResponse:
    run = get_schedule_run(db, schedule_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Execução não encontrada")
    return _run_response(db, run)
