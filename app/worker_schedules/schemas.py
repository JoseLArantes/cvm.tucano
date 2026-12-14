from __future__ import annotations

import uuid
from datetime import datetime
from datetime import time as datetime_time
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DailyRecurrence(ClosedModel):
    type: Literal["daily"] = Field(description="Repete todos os dias.")
    time: datetime_time = Field(description="Horário local `HH:MM` em America/Sao_Paulo.", examples=["06:00"])


class WeeklyRecurrence(ClosedModel):
    type: Literal["weekly"] = Field(description="Repete nos dias da semana selecionados.")
    weekdays: list[Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]] = Field(
        min_length=1,
        max_length=7,
        description="Dias da semana no formato inglês em minúsculas.",
        examples=[["monday", "wednesday", "friday"]],
    )
    time: datetime_time = Field(description="Horário local `HH:MM` em America/Sao_Paulo.", examples=["06:00"])


class IntervalRecurrence(ClosedModel):
    type: Literal["interval"] = Field(description="Repete a cada quantidade fixa de minutos.")
    interval_minutes: int = Field(
        ge=15,
        le=525600,
        description="Intervalo entre execuções. O mínimo permitido é 15 minutos.",
        examples=[60],
    )


Recurrence = Annotated[
    DailyRecurrence | WeeklyRecurrence | IntervalRecurrence,
    Field(discriminator="type"),
]


class ScheduleScope(ClosedModel):
    fonte: Annotated[str, StringConstraints(min_length=1, max_length=50)] = Field(
        description="Fonte CVM suportada pelo scanner; `cadastro` é global e `fii` não é suportada neste job.",
        examples=["dfp"],
    )
    anos: list[int] | None = Field(
        default=None,
        max_length=150,
        description="Anos a verificar. Omitir ou enviar nulo seleciona os anos mantidos para a fonte.",
        examples=[[2025, 2026]],
    )


class ScheduleConfiguration(ClosedModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)] = Field(
        description="Nome exibido para o agendamento.", examples=["Atualizações financeiras"]
    )
    job_type: Literal["updates"] = Field(default="updates", description="Tipo de tarefa disponibilizado pelo catálogo.")
    enabled: bool = Field(default=True, description="Define se as execuções recorrentes estão ativas.")
    mode: Literal["check_only", "auto_ingest"] = Field(
        default="check_only",
        description="`check_only` aguarda aprovação; `auto_ingest` encaminha mudanças de conteúdo confirmadas.",
    )
    schedule: Recurrence = Field(description="Regra diária, semanal ou intervalo fixo.")
    scopes: list[ScheduleScope] | None = Field(
        default=None,
        min_length=1,
        max_length=20,
        description="Filtros por fonte e ano. Omitir executa em todas as fontes e anos mantidos.",
    )


class ScheduleCreate(ScheduleConfiguration):
    pass


class SchedulePatch(ClosedModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None = None
    enabled: bool | None = None
    mode: Literal["check_only", "auto_ingest"] | None = None
    schedule: Recurrence | None = None
    scopes: list[ScheduleScope] | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def reject_null_configuration_values(self) -> SchedulePatch:
        for field_name in ("name", "enabled", "mode", "schedule"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class SchedulePreviewRequest(ClosedModel):
    schedule: Recurrence = Field(description="Recorrência que será simulada.")
    count: int = Field(default=5, ge=1, le=20, description="Quantidade de horários futuros a retornar.")


class ScheduleCatalogJob(ClosedModel):
    job_type: Literal["updates"]
    name: str


class ScheduleCatalogMode(ClosedModel):
    mode: Literal["check_only", "auto_ingest"]
    description: str


class DailyRecurrenceOption(ClosedModel):
    type: Literal["daily"]
    time_format: Literal["HH:MM"]


class WeeklyRecurrenceOption(ClosedModel):
    type: Literal["weekly"]
    weekdays: list[Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]]
    time_format: Literal["HH:MM"]


class IntervalRecurrenceOption(ClosedModel):
    type: Literal["interval"]
    interval_minutes_min: Literal[15]


ScheduleRecurrenceOption = Annotated[
    DailyRecurrenceOption | WeeklyRecurrenceOption | IntervalRecurrenceOption,
    Field(discriminator="type"),
]


class ScheduleCatalogSource(ClosedModel):
    fonte: str
    anos_mantidos: list[int]
    escopo_global: bool


class ScheduleCatalogScopeDefaults(ClosedModel):
    scopes_omitted: str
    years_omitted: str


class ScheduleCatalogResponse(ClosedModel):
    timezone: Literal["America/Sao_Paulo"]
    jobs: list[ScheduleCatalogJob]
    modes: list[ScheduleCatalogMode]
    recurrences: list[ScheduleRecurrenceOption]
    sources: list[ScheduleCatalogSource]
    scope_defaults: ScheduleCatalogScopeDefaults


class ScheduleResponse(BaseModel):
    id: uuid.UUID = Field(description="UUID persistente do agendamento.")
    name: str = Field(description="Nome exibido do agendamento.")
    job_type: str = Field(description="Job executado; nesta versão, `updates`.")
    enabled: bool = Field(description="Indica se a recorrência está habilitada.")
    mode: str = Field(description="Modo de execução `check_only` ou `auto_ingest`.")
    schedule: dict[str, Any] = Field(description="Recorrência configurada.")
    scopes: list[dict[str, Any]] | None = Field(description="Filtros configurados; nulo representa o escopo padrão.")
    timezone: str = Field(description="Zona usada para calcular a recorrência.")
    status: str = Field(description="Estado operacional: `scheduled`, `paused`, `pending` ou `deleted`.")
    next_run_at: datetime | None = Field(description="Próximo instante recorrente; nulo quando pausado.")
    last_run_at: datetime | None = Field(description="Início da última execução recorrente ou manual.")
    last_successful_run_at: datetime | None = Field(description="Conclusão da última execução concluída.")
    latest_error: str | None = Field(description="Erro mais recente de uma execução.")
    created_by: str | None
    updated_by: str | None
    created_at: datetime
    updated_at: datetime


class ScheduleListResponse(BaseModel):
    dados: list[ScheduleResponse]
    pagina: int
    tamanho_pagina: int
    total: int


class ScheduleRunResponse(BaseModel):
    id: uuid.UUID
    schedule_id: uuid.UUID | None
    status: str
    trigger: str
    scheduled_for: datetime | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_seconds: float | None
    scan_run_id: uuid.UUID | None
    configuration_snapshot: dict[str, Any]
    summary: dict[str, Any] | None
    error: str | None
    created_by: str | None


class ScheduleRunListResponse(BaseModel):
    dados: list[ScheduleRunResponse]
    pagina: int
    tamanho_pagina: int
    total: int


class ScheduleRunQueuedResponse(BaseModel):
    status: Literal["queued"]
    run_id: uuid.UUID


class SchedulePreviewResponse(BaseModel):
    timezone: Literal["America/Sao_Paulo"]
    next_runs: list[datetime]
