import logging
import uuid
from datetime import date, datetime
from threading import BoundedSemaphore
from time import perf_counter

from fastapi import HTTPException, Request, Response
from sqlalchemy import or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.cache import RedisCache, build_cache_key
from app.core.config import get_settings
from app.models.analise_matriz import MatrixProjection
from app.models.companhia import Companhia
from app.schemas.analise import AnaliseEscopo, AnalisePeriodicidade
from app.services.analise import CALCULATION_VERSION, _companhia_tem_registro_ativo, obter_fundamentalista_generation
from app.services.analise_matriz import build_canonical_matrix
from app.services.analise_matriz_projection import (
    CONTRACT_VERSION,
    SAO_PAULO,
    eligible_code,
    merge_payload,
    response_etag,
    response_metadata,
    scope_key,
    serialize_content,
)

_cache = RedisCache(timeout=0.12, retry_count=0)
_loads = BoundedSemaphore(4)
_logger = logging.getLogger(__name__)


def _company(db: Session, code: int) -> Companhia:
    company = db.scalar(select(Companhia).where(Companhia.codigo_cvm == code))
    if company is None:
        raise HTTPException(404, "Companhia não encontrada.")
    return company


def _key(
    code: int, frequency: AnalisePeriodicidade, scope: AnaliseEscopo, cutoff: date, generation: str,
    use_projection: bool,
) -> str:
    return build_cache_key("matrix-v2", code, {
        "frequency": frequency, "scope": scope, "cutoff": cutoff,
        "generation": generation, "calculation_version": CALCULATION_VERSION,
        "contract_version": CONTRACT_VERSION,
        "projection_enabled": use_projection,
    }, namespace="analise:delivery")


def _matches(request: Request, tag: str) -> bool:
    validators = {value.strip().removeprefix("W/") for value in request.headers.get("if-none-match", "").split(",")}
    return bool(tag) and (tag.removeprefix("W/") in validators or "*" in validators)


def _respond(request: Request, encoded: str, source: str, started: float) -> Response:
    tag, body = encoded.split("\n", 1)
    headers = {"Cache-Control": "private, no-store", "Vary": "Authorization", "X-Analise-Source": source}
    not_modified = _matches(request, tag)
    if tag:
        headers["ETag"] = tag
    status = 304 if not_modified else 200
    _logger.info("canonical matrix delivery", extra={
        "matrix_cache": source, "matrix_status": status, "matrix_duration_ms": round((perf_counter() - started) * 1000, 2),
    })
    return Response(content=None if not_modified else body, status_code=status, headers=headers,
                    media_type=None if not_modified else "application/json")


def _read_projection(
    request: Request, db: Session, code: int, frequency: AnalisePeriodicidade, scope: AnaliseEscopo,
    cutoff: date, generation: str,
) -> str | None:
    if generation == "runtime":
        return None
    code, scope_value, calculation, contract = scope_key(code, scope)
    projection = MatrixProjection
    criteria = (
        projection.codigo_cvm == code, projection.escopo == scope_value,
        projection.periodicidade == frequency, projection.calculation_version == calculation,
        projection.contract_version == contract, projection.generation == uuid.UUID(generation),
        projection.cutoff <= cutoff, or_(projection.valid_until.is_(None), projection.valid_until > cutoff),
    )
    try:
        row = db.scalar(select(projection).where(*criteria))
        if row is None:
            return None
        metadata = response_metadata(cutoff, generation if row.exposes_generation else None, row.materialized_at)
        tag = "" if row.status == "not_materialized" else response_etag(row.content_hash, metadata)
        if _matches(request, tag):
            return tag + "\n"
        # A concurrent publication must not mix payload and metadata.
        body = db.scalar(select(projection.payload).where(
            *criteria, projection.content_hash == row.content_hash,
        ))
        if not body or not body.startswith("{") or not body.endswith("}"):
            return None
        return f"{tag}\n{merge_payload(body, metadata)}"
    except SQLAlchemyError:
        _logger.exception("matrix_projection.read_failed", extra={"codigo_cvm": code})
        return None
    finally:
        db.rollback()


def serve_matrix(
    request: Request, db: Session, code: int, frequency: AnalisePeriodicidade, scope: AnaliseEscopo, cutoff: date,
) -> Response:
    started = perf_counter()
    company = _company(db, code)
    generation = obter_fundamentalista_generation(db, company, scope=scope)
    use_projection = (
        get_settings().analise_matriz_projection_read_enabled and eligible_code(code)
        and cutoff == datetime.now(SAO_PAULO).date() and _companhia_tem_registro_ativo(company)
    )
    db.rollback()
    key = _key(code, frequency, scope, cutoff, generation, use_projection)
    if generation != "runtime":
        cached = _cache.get(key)
        if cached:
            return _respond(request, cached, "redis_cache", started)
    projected = _read_projection(request, db, code, frequency, scope, cutoff, generation) if use_projection else None
    if projected is not None:
        if projected.partition("\n")[0] and not projected.endswith("\n") and len(projected.encode()) <= 512 * 1024:
            _cache.set(key, projected, 30 * 60)
        return _respond(request, projected, "db_projection", started)
    lock = _cache.acquire_lock(f"{key}:lock", 5) if generation != "runtime" else None
    if lock == "":
        cached = _cache.wait_for(key, 0.65, interval_seconds=0.05)
        if cached:
            return _respond(request, cached, "redis_cache_wait", started)
        raise HTTPException(503, "A matriz está sendo preparada. Tente novamente.", headers={"Retry-After": "1"})
    try:
        if not _loads.acquire(blocking=False):
            raise HTTPException(503, "Leitura da matriz temporariamente indisponível.", headers={"Retry-After": "1"})
        try:
            if db.get_bind().dialect.name == "postgresql":
                db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                db.execute(text("SET TRANSACTION READ ONLY"))
                db.execute(text("SET LOCAL statement_timeout = '1500ms'"))
            result = build_canonical_matrix(db, _company(db, code), frequency, scope, cutoff)
        finally:
            db.rollback()
            _loads.release()
        fingerprint, payload = serialize_content(result)
        metadata = response_metadata(result.as_of, result.generation, result.materialized_at)
        body = merge_payload(payload, metadata)
        if result.status == "not_materialized":
            return _respond(request, "\n" + body, "not_materialized", started)
        tag = response_etag(fingerprint, metadata)
        encoded = f"{tag}\n{body}"
        if lock and result.generation == generation and len(encoded.encode()) <= 512 * 1024:
            _cache.set(key, encoded, 30 * 60)
        return _respond(request, encoded, "canonical", started)
    finally:
        if lock:
            _cache.release_lock(f"{key}:lock", lock)
