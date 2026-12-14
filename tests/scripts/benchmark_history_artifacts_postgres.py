from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
import tempfile
import tracemalloc
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter
from typing import Any

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

# This executable must import the checkout, not an older application wheel.
_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from app.core.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.models import analise, companhia, fca, financeiro, fre, ingestion, sincronizacao, usuario  # noqa: E402,F401
from app.models.ingestion import IngestionHistoryVersion, IngestionRow, IngestionRun  # noqa: E402
from app.services.ingestion import history  # noqa: E402
from app.services.ingestion.versioned_artifact_store import LocalVersionedArtifactStore  # noqa: E402

_DATABASE_NAME = "cvm_benchmark_test"
_SOURCE = "fca"
_MEMBER = "synthetic_history_2025.csv"
_LOGICAL_FILE = "synthetic_history_2025.zip"


@dataclass(frozen=True)
class PhaseMetric:
    name: str
    elapsed_seconds: float
    peak_python_bytes: int


def _measure[T](name: str, operation: Callable[[], T]) -> tuple[T, PhaseMetric]:
    current, _ = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    started = perf_counter()
    value = operation()
    elapsed = perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    return value, PhaseMetric(name, elapsed, max(0, peak - current))


def _host_is_local(host: str | None) -> bool:
    if host is None:
        return False
    if host.lower() in {"localhost", "host.docker.internal"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _validate_database(engine: Engine) -> None:
    if not _host_is_local(engine.url.host):
        engine.dispose()
        raise RuntimeError("CVM_TEST_POSTGRES_URL deve apontar para um host PostgreSQL local.")
    with engine.connect() as connection:
        database_name = connection.scalar(text("SELECT current_database()"))
    if database_name != _DATABASE_NAME:
        engine.dispose()
        raise RuntimeError(
            f"Recusando executar: o banco precisa se chamar {_DATABASE_NAME!r}; conectado a {database_name!r}."
        )


def _rows(count: int, *, changed_count: int, removed_count: int) -> Iterator[dict[str, Any]]:
    retained_count = count - removed_count
    for index in range(retained_count):
        value = f"value-{index}-changed" if index < changed_count else f"value-{index}"
        yield {"record_type": "row", "fields": {"id": f"record-{index}", "value": value}}


def _new_run(session: Session, *, started_at: datetime) -> IngestionRun:
    run = IngestionRun(
        tipo_fonte=_SOURCE,
        ano=2025,
        status="sucesso",
        phase="complete",
        started_at=started_at,
    )
    session.add(run)
    session.flush()
    return run


def _publish_snapshot(
    session: Session,
    *,
    store: LocalVersionedArtifactStore,
    run_number: int,
    count: int,
    changed_count: int,
    removed_count: int,
) -> tuple[IngestionHistoryVersion, PhaseMetric, PhaseMetric]:
    run = _new_run(
        session,
        started_at=datetime(2025, 1, 1, tzinfo=UTC) + timedelta(minutes=run_number),
    )
    source_sha256 = f"{run_number + 1:064x}"
    writer = history.HistoryWriter(
        session,
        run=run,
        member_name=_MEMBER,
        row_kind="raw_csv",
        source_sha256=source_sha256,
        contract_version="raw-csv-v1",
        logical_file=_LOGICAL_FILE,
    )
    try:
        written, write_metric = _measure(
            "sqlite_staging",
            lambda: writer.write_rows(
                _rows(count, changed_count=changed_count, removed_count=removed_count)
            ),
        )
        if written != count - removed_count:
            raise RuntimeError("history_benchmark_unexpected_row_count")
        version, publish_metric = _measure("publish_snapshot", writer.finalize)
        if version is None:
            raise RuntimeError("history_benchmark_version_not_published")
        return version, write_metric, publish_metric
    finally:
        writer.close()


def _object_measurements(store: LocalVersionedArtifactStore) -> tuple[int, int]:
    count = 0
    total_bytes = 0
    for item in store.iter_objects():
        count += 1
        total_bytes += item.size_bytes
    return count, total_bytes


def _wal_insert_lsn(engine: Engine) -> str | None:
    try:
        with engine.connect() as connection:
            value = connection.scalar(text("SELECT pg_current_wal_insert_lsn()"))
        return str(value) if value is not None else None
    except Exception:
        return None


def _wal_bytes_since(engine: Engine, lsn: str | None) -> int | None:
    if lsn is None:
        return None
    try:
        with engine.connect() as connection:
            value = connection.scalar(
                text("SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(), CAST(:lsn AS pg_lsn))"),
                {"lsn": lsn},
            )
        return int(value) if value is not None else None
    except Exception:
        return None


def run_benchmark(*, rows: int, change_percent: int, remove_percent: int) -> dict[str, Any]:
    database_url = os.getenv("CVM_TEST_POSTGRES_URL")
    if not database_url:
        raise RuntimeError("Configure CVM_TEST_POSTGRES_URL para PostgreSQL local dedicado cvm_benchmark_test.")
    admin_engine = create_engine(database_url, pool_pre_ping=True, connect_args={"connect_timeout": 5})
    _validate_database(admin_engine)
    schema = f"history_bench_{uuid.uuid4().hex[:16]}"
    with admin_engine.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')

    engine: Engine | None = None
    original_enabled_sources = get_settings().ingestion_history_enabled_sources
    original_artifact_store = history._artifact_store
    try:
        engine = create_engine(
            database_url,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 5, "options": f"-csearch_path={schema}"},
        )
        Base.metadata.create_all(bind=engine)
        get_settings().ingestion_history_enabled_sources = _SOURCE
        with tempfile.TemporaryDirectory(prefix="tucano-history-benchmark-") as artifact_root:
            store = LocalVersionedArtifactStore(Path(artifact_root) / "history")
            history._artifact_store = lambda: store
            factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
            start_lsn = _wal_insert_lsn(engine)
            tracemalloc.start()
            try:
                with factory() as session:
                    baseline, baseline_write, baseline_publish = _publish_snapshot(
                        session,
                        store=store,
                        run_number=0,
                        count=rows,
                        changed_count=0,
                        removed_count=0,
                    )
                    session.commit()
                    after_baseline = _object_measurements(store)
                    changed_count = ((rows * change_percent) // 100)
                    removed_count = ((rows * remove_percent) // 100)
                    changed, changed_write, changed_publish = _publish_snapshot(
                        session,
                        store=store,
                        run_number=1,
                        count=rows,
                        changed_count=changed_count,
                        removed_count=removed_count,
                    )
                    session.commit()

                    page, read_metric = _measure(
                        "first_record_page",
                        lambda: history.iter_history_records(session, str(changed.id), _MEMBER, limit=100),
                    )
                    diff_page, diff_metric = _measure(
                        "first_diff_page",
                        lambda: history.iter_history_changes(
                            session,
                            str(changed.id),
                            _MEMBER,
                            base_version_id=str(baseline.id),
                            limit=100,
                        ),
                    )
                    artifact_objects, artifact_bytes = _object_measurements(store)
                    ingestion_rows = session.scalar(select(func.count()).select_from(IngestionRow)) or 0
                    versions = session.scalar(select(func.count()).select_from(IngestionHistoryVersion)) or 0
                    peak_python_bytes = max(
                        metric.peak_python_bytes
                        for metric in (
                            baseline_write,
                            baseline_publish,
                            changed_write,
                            changed_publish,
                            read_metric,
                            diff_metric,
                        )
                    )
                    wal_bytes = _wal_bytes_since(engine, start_lsn)
            finally:
                tracemalloc.stop()

        return {
            "benchmark_kind": "synthetic_history",
            "real_cvm_artifact": False,
            "database": _DATABASE_NAME,
            "rows_baseline": rows,
            "changed_rows_expected": changed_count,
            "removed_rows_expected": removed_count,
            "versions": int(versions),
            "ingestion_rows": int(ingestion_rows),
            "peak_python_bytes": peak_python_bytes,
            "wal_bytes": wal_bytes,
            "artifact_objects": artifact_objects,
            "artifact_bytes": artifact_bytes,
            "baseline_artifacts": {"objects": after_baseline[0], "bytes": after_baseline[1]},
            "snapshots": [
                {
                    "name": "baseline",
                    "row_count": baseline.row_count,
                    "inserted": baseline.inserted_count,
                    "removed": baseline.removed_count,
                    "updated": baseline.updated_count,
                    "write": asdict(baseline_write),
                    "publish": asdict(baseline_publish),
                },
                {
                    "name": "delta_with_changes_and_removals",
                    "row_count": changed.row_count,
                    "inserted": changed.inserted_count,
                    "removed": changed.removed_count,
                    "updated": changed.updated_count,
                    "write": asdict(changed_write),
                    "publish": asdict(changed_publish),
                },
            ],
            "first_record_page": {
                "items": len(page["items"]),
                "has_next_cursor": page["next_cursor"] is not None,
                "total": page["total"],
                "measurement": asdict(read_metric),
            },
            "first_diff_page": {
                "items": len(diff_page["items"]),
                "has_next_cursor": diff_page["next_cursor"] is not None,
                "total": diff_page["total"],
                "measurement": asdict(diff_metric),
            },
            "limitations": [
                "Registros sintéticos; não substituem benchmark de arquivo CVM real.",
                "Artifact Store local; não mede latência nem custo de S3.",
                "Pico de memória Python exclui RSS de PostgreSQL e do processo completo do container.",
            ],
        }
    finally:
        get_settings().ingestion_history_enabled_sources = original_enabled_sources
        history._artifact_store = original_artifact_store
        if engine is not None:
            engine.dispose()
        with admin_engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Benchmark sintético do snapshot/diff histórico, isolado em PostgreSQL local de teste."
    )
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--change-percent", type=int, default=1)
    parser.add_argument("--remove-percent", type=int, default=1)
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows deve ser positivo")
    if not 0 <= args.change_percent <= 100:
        parser.error("--change-percent deve estar entre 0 e 100")
    if not 0 <= args.remove_percent < 100:
        parser.error("--remove-percent deve estar entre 0 e 99")
    print(json.dumps(run_benchmark(**vars(args)), ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
