import hashlib
import json
import logging
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import cast
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.cache import RedisCache
from app.core.config import get_settings
from app.models.analise import AnaliseContextoRevision, AnaliseFatoRevision, AnaliseMaterializacaoExecucao
from app.models.analise_matriz import MatrixProjection, MatrixProjectionJob
from app.models.companhia import Companhia
from app.schemas.analise import AnaliseEscopo
from app.services.analise import (
    CALCULATION_VERSION,
    _companhia_tem_registro_ativo,
    _latest_successful_materialization,
)
from app.services.analise_matriz import MATRIX_METRICS, MatrixResponse, build_canonical_matrix

CONTRACT_VERSION = "1"
SAO_PAULO = ZoneInfo("America/Sao_Paulo")
BATCH_SIZE = 25
LEASE_SECONDS = 300
GENERATION_PRIORITY = 0
TRANSITION_PRIORITY = 1
BACKFILL_PRIORITY = 2
DORMANT_PRIORITY = 3
_DISPATCH_LOCK = 1537412081
_settings = get_settings()
_logger = logging.getLogger(__name__)
_dispatch_cache = RedisCache(timeout=0.12, retry_count=0)
_METADATA_FIELDS = {"as_of", "generation", "materialized_at"}
_SCOPES: tuple[AnaliseEscopo, ...] = ("consolidated", "individual")


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def projection_codes() -> frozenset[str]:
    return frozenset(code.strip() for code in _settings.analise_matriz_projection_cvm_codes.split(",") if code.strip())


def eligible_code(code: int) -> bool:
    codes = projection_codes()
    return not codes or str(code) in codes


def scope_key(code: int, scope: str) -> tuple[int, str, str, str]:
    return code, scope, CALCULATION_VERSION, CONTRACT_VERSION


def signal_projection_dispatch() -> None:
    if not _settings.analise_matriz_projection_write_enabled:
        return
    from app.worker.tasks import dispatch_matrix_projections_task

    key = "analise:matriz:dispatch"
    token = _dispatch_cache.acquire_lock(key, 2)
    if not token:
        return
    try:
        dispatch_matrix_projections_task.apply_async(expires=60, retry=False)
    except Exception:
        _dispatch_cache.release_lock(key, token)
        _logger.exception("matrix_projection.dispatch_signal_failed")


def enqueue_generation(db: Session, execution: AnaliseMaterializacaoExecucao, *, backfill: bool = False) -> bool:
    if execution.finished_at is None:
        return False
    job = MatrixProjectionJob
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    values = insert(job).values(
        codigo_cvm=execution.codigo_cvm, escopo=execution.escopo,
        calculation_version=CALCULATION_VERSION, contract_version=CONTRACT_VERSION,
        generation=execution.id, requested_at=execution.finished_at, ready_at=datetime.now(UTC),
        priority=BACKFILL_PRIORITY if backfill else GENERATION_PRIORITY, attempts=0,
    )
    keys = [job.codigo_cvm, job.escopo, job.calculation_version, job.contract_version]
    execution_model = AnaliseMaterializacaoExecucao
    newer = select(execution_model.id).where(
        execution_model.id == job.generation,
        tuple_(execution_model.finished_at, execution_model.created_at, execution_model.id)
        < tuple_(execution.finished_at, execution.created_at, execution.id),
    ).correlate(job).exists()
    statement = values.on_conflict_do_update(
        index_elements=keys,
        set_={name: getattr(values.excluded, name) for name in ("generation", "requested_at", "ready_at", "priority", "attempts")},
        where=or_(newer, and_(job.generation == execution.id, job.priority == DORMANT_PRIORITY)),
    )
    return db.scalar(statement.returning(job.generation)) is not None


def commit_matrix_generation(db: Session, execution: AnaliseMaterializacaoExecucao) -> None:
    notify = False
    if (
        _settings.analise_matriz_projection_write_enabled
        and execution.status == "success"
        and execution.coverage_complete
        and eligible_code(execution.codigo_cvm)
    ):
        # The durable job and the canonical generation must become visible together.
        db.flush()
        notify = enqueue_generation(db, execution)
    db.commit()
    if notify:
        signal_projection_dispatch()


def serialize_content(matrix: MatrixResponse) -> tuple[str, str]:
    content = matrix.model_dump(mode="json", exclude=_METADATA_FIELDS)
    payload = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest(), payload


def response_metadata(cutoff: date, generation: str | None, materialized_at: datetime | None) -> str:
    return json.dumps({
        "as_of": cutoff.isoformat(), "generation": generation,
        "materialized_at": _utc(materialized_at).isoformat().replace("+00:00", "Z") if materialized_at else None,
    }, separators=(",", ":"))


def response_etag(content_hash: str, metadata: str) -> str:
    digest = hashlib.sha256(f"{CONTRACT_VERSION}:{content_hash}:{metadata}".encode()).hexdigest()
    return f'W/"{digest}"'


def merge_payload(payload: str, metadata: str) -> str:
    return payload[:-1] + "," + metadata[1:]


def _next_boundary(db: Session, code: int, scope: str, cutoff: date) -> date | None:
    dates: list[date] = []
    for model in (AnaliseContextoRevision, AnaliseFatoRevision):
        predicates = [
            model.codigo_cvm == code, model.escopo == scope, model.calculation_version == CALCULATION_VERSION,
        ]
        if model is AnaliseFatoRevision:
            predicates.extend((
                model.metric_id.in_(MATRIX_METRICS),
                tuple_(model.periodicidade, model.base_periodo).in_([("annual", "fy"), ("quarterly", "quarter")]),
            ))
        for column in (model.known_from, model.known_to):
            boundary = db.scalar(select(column).where(*predicates, column > cutoff).order_by(column).limit(1))
            if boundary is not None:
                dates.append(boundary)
    return min(dates, default=None)


def claim_batch(db: Session, now: datetime) -> uuid.UUID | None:
    if db.get_bind().dialect.name == "postgresql":
        locked = db.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _DISPATCH_LOCK})
        if not locked:
            return None
    job = MatrixProjectionJob
    if db.scalar(select(job.lease_token).where(job.leased_until > now).limit(1)) is not None:
        return None
    ready = select(job).where(
        job.calculation_version == CALCULATION_VERSION, job.contract_version == CONTRACT_VERSION,
        job.ready_at <= now, or_(job.leased_until.is_(None), job.leased_until <= now),
    )
    codes = projection_codes()
    if codes:
        ready = ready.where(job.codigo_cvm.in_([int(code) for code in codes if code.isdecimal()]))
    jobs = db.scalars(ready.order_by(job.priority, job.ready_at, job.codigo_cvm, job.escopo)
                      .limit(BATCH_SIZE).with_for_update(skip_locked=True)).all()
    if not jobs:
        return None
    token = uuid.uuid4()
    for item in jobs:
        item.lease_token = token
        item.leased_until = now + timedelta(seconds=LEASE_SECONDS)
    db.flush()
    return token


def release_batch(db: Session, token: uuid.UUID) -> None:
    db.execute(update(MatrixProjectionJob).where(MatrixProjectionJob.lease_token == token)
               .values(lease_token=None, leased_until=None))


def _locked_job(db: Session, key: tuple[int, str, str, str], token: uuid.UUID) -> MatrixProjectionJob | None:
    job = db.get(MatrixProjectionJob, key, with_for_update=True, populate_existing=True)
    now = datetime.now(UTC)
    if (
        job is None or job.lease_token != token or job.leased_until is None or _utc(job.leased_until) <= now
        or job.ready_at is None or _utc(job.ready_at) > now
    ):
        return None
    return job


def retry_job(db: Session, key: tuple[int, str, str, str], token: uuid.UUID, generation: uuid.UUID) -> None:
    job = _locked_job(db, key, token)
    if job is not None and job.generation == generation:
        job.attempts += 1
        job.ready_at = datetime.now(UTC) + timedelta(seconds=min(300, 5 * 2 ** min(job.attempts - 1, 6)))


def build_and_publish(
    db: Session, key: tuple[int, str, str, str], token: uuid.UUID, generation: uuid.UUID, cutoff: date,
) -> str:
    code, scope_value, _, _ = key
    scope = cast(AnaliseEscopo, scope_value)
    if db.get_bind().dialect.name == "postgresql":
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout = '15s'"))
    company = db.scalar(select(Companhia).where(Companhia.codigo_cvm == code))
    execution = _latest_successful_materialization(db, company, scope) if company is not None else None
    enabled = company is not None and _companhia_tem_registro_ativo(company) and eligible_code(code)
    valid_until = None
    matrices: list[MatrixResponse] = []
    if enabled and company is not None and execution is not None and execution.id == generation:
        matrices = [
            build_canonical_matrix(db, company, "annual", scope, cutoff),
            build_canonical_matrix(db, company, "quarterly", scope, cutoff),
        ]
        valid_until = _next_boundary(db, code, scope, cutoff)
    db.rollback()
    prepared = [(matrix, *serialize_content(matrix)) for matrix in matrices]
    job = _locked_job(db, key, token)
    if job is None or job.generation != generation:
        return "superseded"
    company = db.scalar(select(Companhia).where(Companhia.codigo_cvm == code))
    if company is None or not _companhia_tem_registro_ativo(company) or not eligible_code(code):
        job.ready_at = None
        job.priority = DORMANT_PRIORITY
        return "ineligible"
    latest = _latest_successful_materialization(db, company, scope)
    if latest is None:
        job.ready_at = None
        return "no_generation"
    if latest.id != generation:
        enqueue_generation(db, latest)
        return "superseded"
    if not prepared:
        raise RuntimeError("Matrix generation changed while preparing the projection")
    now = datetime.now(UTC)
    if valid_until is not None and valid_until <= now.astimezone(SAO_PAULO).date():
        job.ready_at = now
        return "expired_during_build"
    changed = 0
    for matrix, fingerprint, payload in prepared:
        projection = db.get(MatrixProjection, (*key, matrix.periodicidade))
        if projection is None:
            projection = MatrixProjection(
                codigo_cvm=code, escopo=scope, calculation_version=CALCULATION_VERSION,
                contract_version=CONTRACT_VERSION, periodicidade=matrix.periodicidade,
            )
            db.add(projection)
        if projection.content_hash != fingerprint:
            projection.content_hash = fingerprint
            projection.payload = payload
            projection.published_at = now
            changed += 1
        projection.generation = generation
        projection.cutoff = cutoff
        projection.valid_until = valid_until
        projection.materialized_at = matrix.materialized_at
        projection.exposes_generation = matrix.generation is not None
        projection.status = matrix.status
    job.ready_at = datetime.combine(valid_until, time.min, SAO_PAULO).astimezone(UTC) if valid_until else None
    if job.ready_at is not None:
        job.priority = TRANSITION_PRIORITY
        job.requested_at = job.ready_at
    job.attempts = 0
    return "published" if changed else "verified"


def seed_backfill_batch(db: Session, after_code: int, limit: int = BATCH_SIZE) -> tuple[int | None, int]:
    codes = projection_codes()
    query = select(Companhia).where(
        Companhia.situacao_registro == "ATIVO", Companhia.codigo_cvm > after_code,
    )
    if codes:
        query = query.where(Companhia.codigo_cvm.in_([int(code) for code in codes if code.isdecimal()]))
    companies = db.scalars(query.order_by(Companhia.codigo_cvm).limit(limit)).all()
    last_code = None
    queued = 0
    for company in companies:
        last_code = company.codigo_cvm
        for scope in _SCOPES:
            execution = _latest_successful_materialization(db, company, scope)
            if execution is not None and enqueue_generation(db, execution, backfill=True):
                queued += 1
    return last_code, queued
