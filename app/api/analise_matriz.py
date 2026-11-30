import hashlib
import logging
from datetime import date
from threading import BoundedSemaphore
from time import perf_counter

from fastapi import HTTPException, Request, Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.cache import RedisCache, build_cache_key
from app.models.companhia import Companhia
from app.schemas.analise import AnaliseEscopo, AnalisePeriodicidade
from app.services.analise import CALCULATION_VERSION, obter_fundamentalista_generation
from app.services.analise_matriz import build_canonical_matrix

_cache = RedisCache(timeout=0.12, retry_count=0)
_loads = BoundedSemaphore(4)
_logger = logging.getLogger(__name__)


def _company(db: Session, code: int) -> Companhia:
    company = db.scalar(select(Companhia).where(Companhia.codigo_cvm == code))
    if company is None:
        raise HTTPException(404, "Companhia não encontrada.")
    return company


def _key(code: int, frequency: AnalisePeriodicidade, scope: AnaliseEscopo, cutoff: date, generation: str) -> str:
    return build_cache_key("matrix-v1", code, {
        "frequency": frequency, "scope": scope, "cutoff": cutoff,
        "generation": generation, "calculation_version": CALCULATION_VERSION,
    }, namespace="analise:delivery")


def _respond(request: Request, encoded: str, source: str, started: float) -> Response:
    tag, body = encoded.split("\n", 1)
    headers = {"Cache-Control": "private, no-store", "Vary": "Authorization", "X-Analise-Source": source}
    validators = {value.strip().removeprefix("W/") for value in request.headers.get("if-none-match", "").split(",")}
    not_modified = bool(tag) and (tag.removeprefix("W/") in validators or "*" in validators)
    if tag:
        headers["ETag"] = tag
    status = 304 if not_modified else 200
    _logger.info("canonical matrix delivery", extra={
        "matrix_cache": source, "matrix_status": status, "matrix_duration_ms": round((perf_counter() - started) * 1000, 2),
    })
    return Response(content=None if not_modified else body, status_code=status, headers=headers,
                    media_type=None if not_modified else "application/json")


def serve_matrix(
    request: Request, db: Session, code: int, frequency: AnalisePeriodicidade, scope: AnaliseEscopo, cutoff: date,
) -> Response:
    started = perf_counter()
    generation = obter_fundamentalista_generation(db, _company(db, code), scope=scope)
    db.rollback()
    key = _key(code, frequency, scope, cutoff, generation)
    if generation != "runtime":
        cached = _cache.get(key)
        if cached:
            return _respond(request, cached, "redis_cache", started)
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
        body = result.model_dump_json()
        if result.status == "not_materialized":
            return _respond(request, "\n" + body, "not_materialized", started)
        tag = 'W/"' + hashlib.sha256(body.encode()).hexdigest() + '"'
        encoded = f"{tag}\n{body}"
        if lock and result.generation == generation and len(encoded.encode()) <= 512 * 1024:
            _cache.set(key, encoded, 30 * 60)
        return _respond(request, encoded, "canonical", started)
    finally:
        if lock:
            _cache.release_lock(f"{key}:lock", lock)
