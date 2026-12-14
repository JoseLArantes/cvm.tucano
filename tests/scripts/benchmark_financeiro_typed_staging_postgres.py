from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import sys
import tempfile
import threading
import time
import tracemalloc
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

# When invoked as a file, Python places tests/scripts before the repository root.
# Prefer the checked-out workspace over the possibly older wheel in the image.
_PROJECT_ROOT = str(Path(__file__).resolve().parents[2])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from app.db.base import Base  # noqa: E402
from app.models import analise, companhia, fca, financeiro, fre, ingestion, sincronizacao, usuario  # noqa: E402, F401
from app.models.companhia import Companhia  # noqa: E402
from app.models.financeiro import DemonstracaoFinanceira  # noqa: E402
from app.models.ingestion import IngestionFile, IngestionFileMember, IngestionRun  # noqa: E402
from app.services.ingestion.change_tracking import reconcile_promoted_rows  # noqa: E402
from app.services.ingestion.financeiro import _promote_financeiro_stage_row_kind_postgresql  # noqa: E402
from app.services.ingestion.normalized_artifacts import NormalizedArtifactWriter  # noqa: E402
from app.services.ingestion.typed_staging import load_financeiro_artifact_to_stage  # noqa: E402

_DATABASE_NAME = "cvm_benchmark_test"
_MEMBER_NAME = "itr_cia_aberta_DRE_con_2024.csv"
_ROW_KIND = "itr_demonstracao"


@dataclass(frozen=True)
class PhaseMeasurement:
    name: str
    elapsed_seconds: float
    peak_python_bytes: int


@dataclass(frozen=True)
class SnapshotMeasurement:
    name: str
    source_rows: int
    artifact_bytes: int
    wal_bytes: int | None
    copy_used: bool
    rows_loaded: int
    rows_replaced: int
    promotion: dict[str, int]
    removed_rows: int
    canonical_rows: int
    phases: list[PhaseMeasurement]
    reconcile_explain: list[str] | None = None


def _measure_phase[T](name: str, operation: Callable[[], T]) -> tuple[T, PhaseMeasurement]:
    current_before, _ = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    started = perf_counter()
    result = operation()
    elapsed = perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    return result, PhaseMeasurement(
        name=name,
        elapsed_seconds=elapsed,
        peak_python_bytes=max(0, peak - current_before),
    )


def _wal_insert_lsn(engine: Engine) -> str | None:
    try:
        with engine.connect() as connection:
            value = connection.scalar(text("SELECT pg_current_wal_insert_lsn()"))
        return str(value) if value is not None else None
    except SQLAlchemyError:
        return None


def _wal_bytes_since(engine: Engine, start_lsn: str | None) -> int | None:
    if start_lsn is None:
        return None
    try:
        with engine.connect() as connection:
            value = connection.scalar(
                text(
                    "SELECT pg_wal_lsn_diff("
                    "pg_current_wal_insert_lsn(), CAST(:start_lsn AS pg_lsn))"
                ),
                {"start_lsn": start_lsn},
            )
        return int(value) if value is not None else None
    except SQLAlchemyError:
        return None


def _company() -> Companhia:
    now = datetime.now(UTC)
    return Companhia(
        cnpj_companhia="08773135000100",
        codigo_cvm=25224,
        denominacao_social="EMPRESA TESTE DE BENCHMARK",
        denominacao_comercial="EMPRESA TESTE DE BENCHMARK",
        situacao_registro="ATIVA",
        data_registro=date(2020, 1, 1),
        data_constituicao=date(2000, 1, 1),
        data_inicio_situacao=date(2020, 1, 1),
        setor_atividade="Energia",
        tipo_mercado="Categoria A",
        categoria_registro="Categoria A",
        data_inicio_categoria=date(2020, 1, 1),
        situacao_emissor="ATIVO",
        data_inicio_situacao_emissor=date(2020, 1, 1),
        controle_acionario="PRIVADO",
        endereco={"municipio": "Sao Paulo"},
        responsavel={"nome_responsavel": "Benchmark"},
        auditor="Auditoria de Benchmark",
        cnpj_auditor="10830108000165",
        tipo_emissor="aberta",
        fonte_identidade_principal="cad_cia_aberta",
        qualidade_identidade="alta",
        arquivo_origem="cad_cia_aberta.csv",
        ano_origem=None,
        linha_origem=2,
        hash_origem=hashlib.sha256(b"benchmark company").hexdigest(),
        criado_em=now,
        sincronizado_em=now,
        alterado_em=now,
    )


def _row(index: int, *, company_id: str, changed: bool) -> dict[str, Any]:
    account = f"1.{index:08d}"
    value = Decimal(1000 + index).quantize(Decimal("0.01"))
    if changed:
        value += Decimal("1.00")
    value_text = f"{value:.2f}"
    natural_key = {
        "tipo_formulario": "ITR",
        "tipo_demonstracao": "DRE",
        "escopo_demonstracao": "CON",
        "cnpj_companhia": "08773135000100",
        "data_referencia": "2024-03-31",
        "versao": "1",
        "grupo_demonstracao": "DF Consolidado - Demonstracao do Resultado",
        "ordem_exercicio": "ULTIMO",
        "data_inicio_exercicio": "2024-01-01",
        "data_fim_exercicio": "2024-03-31",
        "codigo_conta": account,
        "coluna_df": "VL_CONTA",
    }
    natural_key_json = json.dumps(natural_key, ensure_ascii=True, sort_keys=True)
    value_hash = hashlib.sha256(f"{natural_key_json}:{value_text}".encode()).hexdigest()
    return {
        "row_kind": _ROW_KIND,
        "arquivo_origem": _MEMBER_NAME,
        "ano_origem": "2024",
        "linha_origem": str(index + 2),
        "normalized_hash": value_hash,
        "hash_origem": value_hash,
        "companhia_id": company_id,
        "codigo_cvm": "25224",
        "chave_negocio": hashlib.sha256(natural_key_json.encode()).hexdigest(),
        "natural_key": natural_key_json,
        **natural_key,
        "denominacao_companhia": "EMPRESA TESTE DE BENCHMARK",
        "moeda": "REAL",
        "escala_moeda": "UNIDADE",
        "descricao_conta": f"Conta {index}",
        "valor_conta": value_text,
        "conta_fixa": "S",
    }


def _rows(count: int, *, company_id: str, changed_count: int = 0) -> Iterator[dict[str, Any]]:
    for index in range(count):
        yield _row(index, company_id=company_id, changed=index < changed_count)


def _write_artifact(
    *,
    root: Path,
    run_id: str,
    member_id: str,
    rows: Iterator[dict[str, Any]],
) -> dict[str, Any]:
    writer = NormalizedArtifactWriter(
        run_id=run_id,
        member_id=member_id,
        member_name=_MEMBER_NAME,
        row_kind=_ROW_KIND,
        base_dir=str(root),
        artifact_format="typed_csv",
    )
    for row in rows:
        writer.write_row(row)
    return writer.close()


def _new_file_member(
    session: Session,
    *,
    rows: int,
    snapshot_name: str,
) -> tuple[IngestionRun, IngestionFile, IngestionFileMember]:
    digest = hashlib.sha256(snapshot_name.encode()).hexdigest()
    run = IngestionRun(tipo_fonte="itr", ano=2024, status="em_execucao", phase="load_typed_staging")
    session.add(run)
    session.flush()
    source_file = IngestionFile(
        ingestion_run_id=run.id,
        source_url=f"https://benchmark.invalid/{snapshot_name}.zip",
        source_filename=f"{snapshot_name}.zip",
        content_sha256=digest,
        content_length_bytes=0,
        is_zip=True,
    )
    session.add(source_file)
    session.flush()
    member = IngestionFileMember(
        ingestion_file_id=source_file.id,
        member_name=_MEMBER_NAME,
        member_sha256=digest,
        member_size_bytes=0,
        delimiter=";",
        header=[
            "row_kind",
            "arquivo_origem",
            "ano_origem",
            "linha_origem",
            "normalized_hash",
            "hash_origem",
            "companhia_id",
            "codigo_cvm",
            "chave_negocio",
            "natural_key",
            "codigo_conta",
            "valor_conta",
        ],
        row_count=rows,
        schema_status="ok",
    )
    session.add(member)
    session.flush()
    return run, source_file, member


def _run_snapshot(
    *,
    session: Session,
    engine: Engine,
    root: Path,
    company: Companhia,
    rows: int,
    changed_count: int,
    name: str,
    explain_reconcile: bool,
) -> SnapshotMeasurement:
    phases: list[PhaseMeasurement] = []
    start_lsn = _wal_insert_lsn(engine)

    def create_file_member() -> tuple[IngestionRun, IngestionFile, IngestionFileMember]:
        return _new_file_member(session, rows=rows, snapshot_name=name)

    (run, source_file, member), metric = _measure_phase("metadata", create_file_member)
    phases.append(metric)

    artifact, metric = _measure_phase(
        "normalized_artifact",
        lambda: _write_artifact(
            root=root,
            run_id=str(run.id),
            member_id=str(member.id),
            rows=_rows(rows, company_id=str(company.id), changed_count=changed_count),
        ),
    )
    phases.append(metric)
    artifact_uri = str(artifact["uri"])
    artifact_bytes = int(artifact["size_bytes"])
    source_file.content_sha256 = str(artifact["content_sha256"])
    source_file.content_length_bytes = artifact_bytes
    member.member_sha256 = str(artifact["content_sha256"])
    member.member_size_bytes = artifact_bytes
    session.flush()

    loaded, metric = _measure_phase(
        "copy_to_typed_stage",
        lambda: load_financeiro_artifact_to_stage(
            session,
            ingestion_run_id=run.id,
            ingestion_file_member_id=member.id,
            artifact_uri=artifact_uri,
            use_copy=True,
        ),
    )
    phases.append(metric)

    promotion, metric = _measure_phase(
        "promotion",
        lambda: _promote_financeiro_stage_row_kind_postgresql(
            session,
            member_id=member.id,
            row_kind=_ROW_KIND,
        ),
    )
    phases.append(metric)

    def reconcile() -> int:
        return reconcile_promoted_rows(
            session,
            model=DemonstracaoFinanceira,
            ingestion_run_id=run.id,
            ingestion_file_member_id=member.id,
            arquivo_origem=_MEMBER_NAME,
            ano_origem=2024,
            row_kinds={_ROW_KIND},
            normalized_artifact_uri=artifact_uri,
            use_typed_staging=True,
        )

    removed_rows, metric = _measure_phase("reconcile", reconcile)
    phases.append(metric)

    # Capture the estimated plan only after the timed production path has run.
    # EXPLAIN has no ANALYZE option and cannot change the already measured plan.
    explain_lines: list[str] | None = None
    if explain_reconcile:
        explain_lines = [
            str(line)
            for line in session.scalars(
                text(
                    "EXPLAIN (COSTS, VERBOSE, FORMAT TEXT) "
                    "SELECT target.id FROM demonstracoes_financeiras AS target "
                    "WHERE target.arquivo_origem = :arquivo_origem "
                    "AND target.ano_origem = :ano_origem "
                    "AND target.tipo_formulario = 'ITR' "
                    "AND NOT EXISTS ("
                    "SELECT 1 FROM ingestion_financeiro_stage_rows AS source "
                    "WHERE source.ingestion_run_id = :ingestion_run_id "
                    "AND source.ingestion_file_member_id = :member_id "
                    "AND source.artifact_uri = :artifact_uri "
                    "AND source.arquivo_origem = :arquivo_origem "
                    "AND source.ano_origem = :ano_origem "
                    "AND source.row_kind = :row_kind "
                    "AND source.hash_origem = target.hash_origem"
                    ")"
                ),
                {
                    "arquivo_origem": _MEMBER_NAME,
                    "ano_origem": 2024,
                    "ingestion_run_id": run.id,
                    "member_id": member.id,
                    "artifact_uri": artifact_uri,
                    "row_kind": _ROW_KIND,
                },
            ).all()
        ]

    _, metric = _measure_phase("commit", session.commit)
    phases.append(metric)
    wal_bytes = _wal_bytes_since(engine, start_lsn)

    canonical_rows = session.scalar(
        select(func.count())
        .select_from(DemonstracaoFinanceira)
        .where(
            DemonstracaoFinanceira.arquivo_origem == _MEMBER_NAME,
            DemonstracaoFinanceira.ano_origem == 2024,
        )
    )
    session.rollback()
    return SnapshotMeasurement(
        name=name,
        source_rows=rows,
        artifact_bytes=artifact_bytes,
        wal_bytes=wal_bytes,
        copy_used=loaded.copy_used,
        rows_loaded=loaded.rows_loaded,
        rows_replaced=loaded.rows_replaced,
        promotion={key: int(value) for key, value in promotion.items()},
        removed_rows=int(removed_rows),
        canonical_rows=int(canonical_rows or 0),
        phases=phases,
        reconcile_explain=explain_lines,
    )


class ConcurrentReadProbe:
    def __init__(self, engine: Engine, *, workers: int) -> None:
        self.engine = engine
        self.workers = workers
        self.stop_event = threading.Event()
        self.latencies: list[float] = []
        self.errors: list[str] = []
        self._executor: ThreadPoolExecutor | None = None
        self._futures: list[Any] = []

    def start(self) -> None:
        if self.workers == 0:
            return
        self._executor = ThreadPoolExecutor(max_workers=self.workers)
        self._futures = [self._executor.submit(self._run) for _ in range(self.workers)]
        time.sleep(0.1)

    def _run(self) -> None:
        statement = (
            select(func.count())
            .select_from(DemonstracaoFinanceira)
            .where(
                DemonstracaoFinanceira.arquivo_origem == _MEMBER_NAME,
                DemonstracaoFinanceira.ano_origem == 2024,
            )
        )
        while not self.stop_event.is_set():
            started = perf_counter()
            try:
                with self.engine.connect() as connection:
                    connection.execute(statement).scalar_one()
                self.latencies.append(perf_counter() - started)
            except SQLAlchemyError as exc:
                self.errors.append(type(exc).__name__)
            self.stop_event.wait(0.05)

    def stop(self) -> dict[str, Any]:
        self.stop_event.set()
        if self._executor is not None:
            self._executor.shutdown(wait=True)
        ordered = sorted(self.latencies)

        def percentile(percent: float) -> float | None:
            if not ordered:
                return None
            index = min(len(ordered) - 1, max(0, int((len(ordered) * percent) + 0.999999) - 1))
            return ordered[index]

        return {
            "workers": self.workers,
            "samples": len(ordered),
            "p50_seconds": percentile(0.50),
            "p95_seconds": percentile(0.95),
            "errors": self.errors,
        }


def _validate_database(engine: Engine) -> None:
    with engine.connect() as connection:
        database_name = connection.scalar(text("SELECT current_database()"))
    if database_name != _DATABASE_NAME:
        engine.dispose()
        raise RuntimeError(
            f"Recusando executar: CVM_TEST_POSTGRES_URL deve apontar exatamente para {_DATABASE_NAME!r}; "
            f"banco conectado: {database_name!r}."
        )


def _validate_local_database_url(database_url: str) -> None:
    host = urlsplit(database_url).hostname
    if host is None:
        raise RuntimeError("CVM_TEST_POSTGRES_URL deve incluir host local explicito.")
    if host.lower() in {"localhost", "host.docker.internal"}:
        return
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        raise RuntimeError(
            "Recusando executar: CVM_TEST_POSTGRES_URL deve apontar para localhost, loopback "
            "ou host.docker.internal."
        )


def _percent_rows(total: int, percentage: int) -> int:
    return min(total, max(0, (total * percentage) // 100))


def run_benchmark(
    *,
    rows: int,
    change_percent: int,
    remove_percent: int,
    concurrent_read_workers: int,
    explain_reconcile: bool,
) -> dict[str, Any]:
    database_url = os.getenv("CVM_TEST_POSTGRES_URL")
    if not database_url:
        raise RuntimeError("Configure CVM_TEST_POSTGRES_URL para um banco isolado chamado cvm_benchmark_test.")
    _validate_local_database_url(database_url)
    admin_engine = create_engine(database_url, pool_pre_ping=True, connect_args={"connect_timeout": 5})
    _validate_database(admin_engine)

    schema = f"bench_{uuid.uuid4().hex[:16]}"
    with admin_engine.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    engine: Engine | None = None
    try:
        engine = create_engine(
            database_url,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 5, "options": f"-csearch_path={schema}"},
        )
        Base.metadata.create_all(bind=engine)
        factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
        with tempfile.TemporaryDirectory(prefix="cvm-itr-benchmark-") as artifact_root:
            with factory() as session:
                company = _company()
                session.add(company)
                session.commit()

                removed_count = _percent_rows(rows, remove_percent)
                changed_count = _percent_rows(rows - removed_count, change_percent)
                probe = ConcurrentReadProbe(engine, workers=concurrent_read_workers)
                probe.start()
                tracemalloc.start()
                try:
                    baseline = _run_snapshot(
                        session=session,
                        engine=engine,
                        root=Path(artifact_root),
                        company=company,
                        rows=rows,
                        changed_count=0,
                        name="baseline_completa",
                        explain_reconcile=explain_reconcile,
                    )
                    changed = _run_snapshot(
                        session=session,
                        engine=engine,
                        root=Path(artifact_root),
                        company=company,
                        rows=rows - removed_count,
                        changed_count=changed_count,
                        name="delta_com_alteracoes_e_remocoes",
                        explain_reconcile=explain_reconcile,
                    )
                finally:
                    if tracemalloc.is_tracing():
                        tracemalloc.stop()
                    concurrent_latency = probe.stop()

        return {
            "benchmark_kind": "synthetic",
            "real_cvm_itr_2024_artifact": False,
            "dataset_shape": "ITR 2024 DRE normalizada sintetica; chaves de conta estaveis",
            "database": _DATABASE_NAME,
            "rows_baseline": rows,
            "change_percent": change_percent,
            "changed_rows_expected": changed_count,
            "remove_percent": remove_percent,
            "removed_rows_expected": removed_count,
            "peak_python_bytes_max_phase": max(
                metric.peak_python_bytes for snapshot in (baseline, changed) for metric in snapshot.phases
            ),
            "artifact_bytes_total": baseline.artifact_bytes + changed.artifact_bytes,
            "wal_bytes_total": (
                baseline.wal_bytes + changed.wal_bytes
                if baseline.wal_bytes is not None and changed.wal_bytes is not None
                else None
            ),
            "concurrent_read_latency": concurrent_latency,
            "snapshots": [asdict(baseline), asdict(changed)],
            "limitations": [
                "Payload sintetico; nao substitui benchmark do ZIP ITR 2024 real.",
                "WAL mede os bytes observados no banco isolado durante cada snapshot.",
                "O tamanho de artefato e local; nao mede latencia nem custo de S3.",
            ],
        }
    finally:
        if engine is not None:
            engine.dispose()
        with admin_engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Benchmark sintetico ITR 2024: artifact tipado, COPY, promocao e reconcile em PostgreSQL isolado."
    )
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--change-percent", type=int, default=1)
    parser.add_argument("--remove-percent", type=int, default=5)
    parser.add_argument("--concurrent-read-workers", type=int, default=0)
    parser.add_argument(
        "--explain-reconcile",
        action="store_true",
        help="captura o plano estimado apos o reconcile cronometrado, sem EXPLAIN ANALYZE",
    )
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows deve ser positivo")
    if not 0 <= args.change_percent <= 100 or not 0 <= args.remove_percent < 100:
        parser.error("percentuais invalidos: change deve estar entre 0 e 100; remove entre 0 e 99")
    if not 0 <= args.concurrent_read_workers <= 4:
        parser.error("--concurrent-read-workers deve estar entre 0 e 4")

    report = run_benchmark(
        rows=args.rows,
        change_percent=args.change_percent,
        remove_percent=args.remove_percent,
        concurrent_read_workers=args.concurrent_read_workers,
        explain_reconcile=args.explain_reconcile,
    )
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
