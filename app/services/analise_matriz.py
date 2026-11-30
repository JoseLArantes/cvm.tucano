from datetime import date, datetime
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.models.companhia import Companhia
from app.schemas.analise import (
    AnaliseBasePeriodo,
    AnaliseEscopo,
    AnaliseForm,
    AnalisePeriodicidade,
    AnalisePeriodoDisponivel,
    AnaliseSeriesObservation,
    AnaliseUnit,
)
from app.schemas.comum import CanonicalDecimal
from app.services.analise import CALCULATION_VERSION, _context_revision_for_as_of, _series_from_canonical

MATRIX_METRICS = (
    "receita_liquida", "ebitda", "margem_ebitda", "ebit", "lucro_liquido", "margem_liquida",
    "caixa_operacional", "capex", "caixa_livre", "conversao_lucro_caixa", "caixa_equivalentes",
    "divida_bruta", "divida_liquida", "alavancagem", "patrimonio_liquido", "liquidez_corrente",
    "roe", "roa", "giro_ativo",
)
YOY_METRICS = {"receita_liquida", "ebitda", "lucro_liquido", "caixa_livre"}
FLOW_METRICS = YOY_METRICS | {"ebit", "capex", "caixa_operacional"}
CAGR_METRICS = (FLOW_METRICS - {"capex"}) | {"caixa_equivalentes", "divida_bruta", "patrimonio_liquido"}


class MatrixEvidence(BaseModel):
    dataset: str
    form: AnaliseForm
    document_id: int | None
    row_id: str | None
    version: int | None
    account_code: str | None
    filed_at: date | None
    link_download: str | None
    source_file: str | None
    source_line: int | None


class MatrixValue(BaseModel):
    value: CanonicalDecimal
    unit: AnaliseUnit


class MatrixCell(MatrixValue):
    evidence: list[MatrixEvidence]
    yoy: CanonicalDecimal | None = None


class MatrixMissing(BaseModel):
    reason_code: str
    message: str


class MatrixRow(BaseModel):
    period_id: str
    fiscal_year: int
    quarter: int | None
    end_date: date
    form: AnaliseForm
    cells: dict[str, MatrixCell]
    unavailable: dict[str, MatrixMissing]


class MatrixAverage(MatrixValue):
    count: int


class MatrixResponse(BaseModel):
    status: Literal["available", "empty", "not_materialized"]
    codigo_cvm: int
    periodicidade: AnalisePeriodicidade
    base_periodo: AnaliseBasePeriodo
    escopo: AnaliseEscopo
    as_of: date
    generation: str | None = None
    calculation_version: str = CALCULATION_VERSION
    materialized_at: datetime | None = None
    rows: list[MatrixRow] = []
    averages: dict[Literal["full", "short", "audited"], dict[str, MatrixAverage]] = {}
    cagr: dict[str, CanonicalDecimal] = {}
    ltm: dict[str, MatrixValue] = {}


def _prior_year(period: AnalisePeriodoDisponivel, years: int = 1) -> str:
    year = period.fiscal_year - years
    return f"FY{year}" if period.quarter is None else f"{year}-Q{period.quarter}"


def _recent_quarters(period: AnalisePeriodoDisponivel) -> list[str]:
    if period.quarter is None:
        return []
    ordinal = period.fiscal_year * 4 + period.quarter - 1
    return [f"{previous // 4}-Q{previous % 4 + 1}" for previous in range(ordinal, ordinal - 4, -1)]


def build_canonical_matrix(
    db: Session, company: Companhia, frequency: AnalisePeriodicidade, scope: AnaliseEscopo, cutoff: date
) -> MatrixResponse:
    assert company.codigo_cvm is not None
    basis: AnaliseBasePeriodo = "fy" if frequency == "annual" else "quarter"
    result = MatrixResponse(
        status="not_materialized", codigo_cvm=company.codigo_cvm, periodicidade=frequency,
        base_periodo=basis, escopo=scope, as_of=cutoff,
    )
    pair = _context_revision_for_as_of(db, company, scope, cutoff)
    if pair is None:
        return result
    execution, context = pair
    ordered = sorted(
        (AnalisePeriodoDisponivel.model_validate(item) for item in context.periodos_disponiveis
         if item["periodicidade"] == frequency and item["base_periodo"] == basis and item["scope"] == scope),
        key=lambda period: (period.end_date, period.period_id, period.form != "DERIVED"), reverse=True,
    )
    unique: dict[str, AnalisePeriodoDisponivel] = {}
    for period in ordered:
        unique.setdefault(period.period_id, period)
    periods = list(unique.values())[:10 if frequency == "annual" else 12]
    result.generation = str(execution.id)
    result.materialized_at = execution.finished_at
    result.status = "empty"
    if not periods:
        return result

    latest = periods[0]
    lookup_periods = {period.period_id for period in periods} | {_prior_year(period) for period in periods}
    lookup_periods.update([_prior_year(latest, 5)] if frequency == "annual" else _recent_quarters(latest))
    series = _series_from_canonical(
        db, company, metricas=list(MATRIX_METRICS), periodicidade=frequency,
        base_periodo=basis, scope=scope, as_of=cutoff, period_ids=sorted(lookup_periods),
    )
    if series is None:
        result.status = "not_materialized"
        return result
    observations = {(obs.period_id, obs.metric_id): obs for obs in series.observacoes}
    unavailable = {
        (item.period_id, item.metric_id): MatrixMissing(reason_code=item.reason_code, message=item.message)
        for item in series.indisponibilidades
    }
    with localcontext() as decimal_context:
        decimal_context.prec = 34
        _populate_matrix(result, periods, observations, unavailable)
    return result


def _populate_matrix(
    result: MatrixResponse,
    periods: list[AnalisePeriodoDisponivel],
    observations: dict[tuple[str, str], AnaliseSeriesObservation],
    unavailable: dict[tuple[str, str], MatrixMissing],
) -> None:
    for period in periods:
        row = MatrixRow(
            period_id=period.period_id, fiscal_year=period.fiscal_year, quarter=period.quarter,
            end_date=period.end_date, form=period.form, cells={}, unavailable={},
        )
        for metric in MATRIX_METRICS:
            key = (period.period_id, metric)
            observation = observations.get(key)
            if observation is None:
                row.unavailable[metric] = unavailable.get(key) or MatrixMissing(
                    reason_code="NO_OBSERVATION", message="O Tucano CVM não disponibilizou este indicador para o período."
                )
                continue
            prior = observations.get((_prior_year(period), metric))
            growth = None
            if metric in YOY_METRICS and prior is not None and prior.value > 0 and prior.unit == observation.unit:
                growth = (observation.value / prior.value - 1) * 100
            row.cells[metric] = MatrixCell(
                value=observation.value, unit=observation.unit, yoy=growth,
                evidence=[MatrixEvidence.model_validate(item, from_attributes=True) for item in observation.provenance],
            )
        result.rows.append(row)

    result.status = "available" if any(row.cells for row in result.rows) else "empty"
    annual = result.periodicidade == "annual"
    result.averages = {
        "full": _averages(result.rows),
        "short": _averages(result.rows[:5 if annual else 8]),
        "audited": _averages([row for row in result.rows if row.form == "DFP"] if annual else result.rows[:4]),
    }
    latest = periods[0]
    for metric in sorted(CAGR_METRICS if annual else FLOW_METRICS):
        current = observations.get((latest.period_id, metric))
        if current is None:
            continue
        if annual:
            previous = observations.get((_prior_year(latest, 5), metric))
            if previous is not None and previous.unit == current.unit and previous.value > 0 and current.value > 0:
                result.cagr[metric] = ((current.value / previous.value) ** Decimal("0.2") - 1) * 100
        else:
            quarters = [observations.get((period_id, metric)) for period_id in _recent_quarters(latest)]
            values = [item.value for item in quarters if item is not None and item.unit == current.unit]
            if len(values) == 4:
                result.ltm[metric] = MatrixValue(value=sum(values, Decimal(0)), unit=current.unit)


def _averages(rows: list[MatrixRow]) -> dict[str, MatrixAverage]:
    averages = {}
    for metric in MATRIX_METRICS:
        cells = [row.cells[metric] for row in rows if metric in row.cells]
        if cells and all(cell.unit == cells[0].unit for cell in cells):
            value = sum((cell.value for cell in cells), Decimal(0)) / len(cells)
            averages[metric] = MatrixAverage(value=value, unit=cells[0].unit, count=len(cells))
    return averages
