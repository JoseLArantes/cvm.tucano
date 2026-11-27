import logging
from collections.abc import Generator
from time import perf_counter

from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.observabilidade import (
    DB_POOL_SLOW_ACQUISITION_THRESHOLD_MS,
    request_id_context,
    request_pool_context,
)

settings = get_settings()
logger = logging.getLogger("app.api")


def _runtime_database_url() -> URL | str:
    if not settings.database_use_pgbouncer:
        return settings.database_url
    url = make_url(settings.database_url)
    if url.get_backend_name() == "sqlite":
        return url
    client_query = {
        key: value
        for key, value in url.query.items()
        if key not in {"sslmode", "sslrootcert", "sslcert", "sslkey"}
    }
    return url.set(
        host=settings.database_pgbouncer_host,
        port=settings.database_pgbouncer_port,
        database=settings.database_pgbouncer_name,
        query=client_query,
    )


def _direct_database_connect_args() -> dict[str, str]:
    if settings.database_use_pgbouncer or not settings.database_sslmode:
        return {}
    connect_args = {"sslmode": settings.database_sslmode}
    if settings.database_sslrootcert:
        connect_args["sslrootcert"] = settings.database_sslrootcert
    return connect_args

engine_kwargs: dict[str, object] = {"pool_pre_ping": True}
database_url = _runtime_database_url()
if not str(database_url).startswith("sqlite"):
    engine_kwargs.update(
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
        pool_recycle=settings.database_pool_recycle_seconds,
    )
if settings.database_use_pgbouncer:
    engine_kwargs["connect_args"] = {"prepare_threshold": None}
else:
    engine_kwargs["connect_args"] = _direct_database_connect_args()
engine = create_engine(database_url, **engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


@event.listens_for(SessionLocal, "after_transaction_create")
def _marcar_inicio_aquisicao_conexao(session: Session, transaction: object) -> None:
    if getattr(transaction, "parent", None) is None:
        session.info["_pool_acquisition_started_at"] = perf_counter()


@event.listens_for(SessionLocal, "after_begin")
def _registrar_aquisicao_conexao(session: Session, transaction: object, connection: object) -> None:
    del transaction, connection
    started_at = session.info.pop("_pool_acquisition_started_at", None)
    if started_at is None:
        return
    elapsed_ms = (perf_counter() - started_at) * 1000
    context = request_pool_context.get()
    if context is not None:
        acquisitions = context.setdefault("acquisitions_ms", [])
        if isinstance(acquisitions, list):
            acquisitions.append(elapsed_ms)
    if elapsed_ms >= DB_POOL_SLOW_ACQUISITION_THRESHOLD_MS:
        logger.warning(
            "db.pool.acquisition_slow",
            extra={
                "evento": "db_pool_acquisition_slow",
                "request_id": request_id_context.get(),
                "db_pool_acquisition_total_ms": round(elapsed_ms, 3),
            },
        )


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
