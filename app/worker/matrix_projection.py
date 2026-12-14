import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any

from billiard.exceptions import SoftTimeLimitExceeded
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.analise_matriz import MatrixProjectionJob
from app.services.analise import obter_estado_gate_materializacao
from app.services.analise_matriz_projection import (
    BACKFILL_PRIORITY,
    GENERATION_PRIORITY,
    SAO_PAULO,
    TRANSITION_PRIORITY,
    build_and_publish,
    claim_batch,
    release_batch,
    retry_job,
    signal_projection_dispatch,
)

_logger = logging.getLogger(__name__)
_settings = get_settings()
_WORK_REASONS = {
    GENERATION_PRIORITY: "generation",
    TRANSITION_PRIORITY: "effective_date",
    BACKFILL_PRIORITY: "backfill",
}


def dispatch_batch(send: Callable[..., Any]) -> None:
    if not _settings.analise_matriz_projection_write_enabled:
        return
    with SessionLocal() as db:
        gate = obter_estado_gate_materializacao(db)
        if gate.status == "red":
            _logger.info("matrix_projection.blocked phase=dispatch reason_code=%s", gate.reason_code)
            return
        token = claim_batch(db, datetime.now(UTC))
        db.commit()
    if token is not None:
        try:
            send(args=(str(token),), expires=90, retry=False)
        except Exception:
            _logger.exception("matrix_projection.batch_signal_failed")
            with SessionLocal.begin() as db:
                release_batch(db, token)


def run_batch(token: uuid.UUID) -> None:
    start = monotonic()
    blocked = False
    try:
        if not _settings.analise_matriz_projection_write_enabled:
            return
        with SessionLocal() as db:
            job = MatrixProjectionJob
            now = datetime.now(UTC)
            # A delayed message needs enough lease time to finish within the hard task limit.
            jobs = db.execute(select(
                job.codigo_cvm, job.escopo, job.calculation_version, job.contract_version,
                job.generation, job.requested_at, job.priority,
            ).where(
                job.lease_token == token, job.leased_until > now + timedelta(seconds=150),
                job.ready_at <= now,
            ).order_by(job.priority, job.ready_at, job.codigo_cvm, job.escopo)).all()
        for code, scope, calculation, contract, generation, requested_at, priority in jobs:
            if monotonic() - start >= 95:
                break
            key = (code, scope, calculation, contract)
            with SessionLocal() as db:
                gate = obter_estado_gate_materializacao(db)
                if gate.status == "red":
                    blocked = True
                    _logger.info("matrix_projection.blocked phase=build reason_code=%s", gate.reason_code)
                    break
                db.rollback()
                try:
                    outcome = build_and_publish(db, key, token, generation, datetime.now(SAO_PAULO).date())
                    db.commit()
                    requested = requested_at if requested_at.tzinfo else requested_at.replace(tzinfo=UTC)
                    _logger.info(
                        "matrix_projection.result codigo_cvm=%s escopo=%s generation=%s trigger=%s "
                        "outcome=%s projection_lag_seconds=%.3f",
                        code, scope, generation, _WORK_REASONS.get(priority, "inactive"), outcome,
                        (datetime.now(UTC) - requested).total_seconds(),
                    )
                except SoftTimeLimitExceeded:
                    raise
                except Exception:
                    db.rollback()
                    retry_job(db, key, token, generation)
                    db.commit()
                    _logger.exception("matrix_projection.build_failed codigo_cvm=%s escopo=%s", code, scope)
    finally:
        with SessionLocal.begin() as db:
            release_batch(db, token)
        if not blocked:
            signal_projection_dispatch()
