from __future__ import annotations

import os
import re
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier, Event
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.base import Base
from app.models import analise, companhia, fca, financeiro, fre, ingestion, sincronizacao, usuario  # noqa: F401
from app.models.ingestion import IngestionHistoryHead, IngestionHistoryVersion, IngestionRun
from app.services.ingestion import history
from app.services.ingestion.history import HistoryWriter
from app.services.ingestion.versioned_artifact_store import LocalVersionedArtifactStore

_LOCAL_DATABASE_HOSTS = {
    "127.0.0.1",
    "::1",
    "localhost",
    "host.docker.internal",
}


@pytest.fixture()
def postgres_factory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Generator[sessionmaker[Session], None, None]:
    database_url = os.getenv("CVM_TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("CVM_TEST_POSTGRES_URL nao configurado")

    parsed_url = make_url(database_url)
    if parsed_url.host not in _LOCAL_DATABASE_HOSTS:
        pytest.fail("CVM_TEST_POSTGRES_URL deve apontar para um host local de teste")

    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=4,
        max_overflow=0,
        connect_args={"prepare_threshold": None},
    )
    try:
        with engine.connect() as connection:
            database_name = connection.scalar(text("SELECT current_database()"))
        if database_name != "cvm_history_test":
            pytest.fail("CVM_TEST_POSTGRES_URL deve conectar ao banco descartavel cvm_history_test")

        schema = f"history_concurrency_{uuid4().hex}"
        if not re.fullmatch(r"history_concurrency_[0-9a-f]{32}", schema):
            pytest.fail("nome do schema de teste invalido")
        with engine.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')

        isolated_engine = engine.execution_options(schema_translate_map={None: schema})
        Base.metadata.create_all(bind=isolated_engine)
        factory = sessionmaker(
            bind=isolated_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
        monkeypatch.setattr(get_settings(), "ingestion_history_enabled_sources", "fca")
        monkeypatch.setattr(
            history,
            "_artifact_store",
            lambda: LocalVersionedArtifactStore(tmp_path / "history-artifacts"),
        )
        yield factory
    finally:
        if "schema" in locals():
            try:
                Base.metadata.drop_all(bind=engine.execution_options(schema_translate_map={None: schema}))
            finally:
                with engine.begin() as connection:
                    connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        engine.dispose()


@pytest.mark.parametrize("lock_order", ["older_first", "newer_first", "race"])
def test_concurrent_history_writers_publish_both_versions_and_keep_latest_run(
    postgres_factory: sessionmaker[Session],
    lock_order: str,
) -> None:
    logical_file = "fca_concurrency_test.zip"
    member_name = "unknown_member.csv"
    barrier = Barrier(2)
    first_published = Event()
    run_started_at = {
        "older": datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        "newer": datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
    }

    def publish(label: str) -> tuple[str, str]:
        session = postgres_factory()
        try:
            run = IngestionRun(
                tipo_fonte="fca",
                ano=2025,
                status="sucesso",
                phase="complete",
                started_at=run_started_at[label],
            )
            session.add(run)
            session.commit()
            assert run.id is not None

            with HistoryWriter(
                session,
                run=run,
                member_name=member_name,
                row_kind="raw_csv",
                source_sha256=("a" if label == "older" else "b") * 64,
                contract_version="raw-csv-v1",
                logical_file=logical_file,
            ) as writer:
                writer.write_rows([{"record_type": "row", "fields": {"value": label}}])
                barrier.wait(timeout=20)
                first_label = lock_order.removesuffix("_first")
                if lock_order != "race" and label != first_label:
                    if not first_published.wait(timeout=20):
                        raise TimeoutError("first concurrent publisher did not finish")
                version = writer.finalize(complete=True)
            assert version is not None
            version_id = str(version.id)
            run_id = str(run.id)
            session.commit()
            if lock_order != "race" and label == first_label:
                first_published.set()
            return label, f"{run_id}:{version_id}"
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(publish, label) for label in ("older", "newer")]
        published = dict(future.result(timeout=60) for future in futures)

    run_ids: list[str] = []
    version_ids: dict[str, str] = {}
    for label, result in published.items():
        run_id, version_id = result.split(":", maxsplit=1)
        run_ids.append(run_id)
        version_ids[label] = version_id

    verification_session = postgres_factory()
    try:
        versions = verification_session.scalars(
            select(IngestionHistoryVersion).where(IngestionHistoryVersion.ingestion_run_id.in_(run_ids))
        ).all()
        assert len(versions) == 2
        assert {str(version.id) for version in versions} == set(version_ids.values())

        heads = verification_session.scalars(
            select(IngestionHistoryHead).where(
                IngestionHistoryHead.scope_key == versions[0].scope_key,
            )
        ).all()
        assert len(heads) == 1
        assert str(heads[0].latest_version_id) == version_ids["newer"]

        records_by_version: dict[str, list[dict[str, Any]]] = {}
        for version in versions:
            page = history.iter_history_records(
                verification_session,
                str(version.id),
                member_name,
                limit=10,
            )
            records_by_version[str(version.id)] = page["items"]
        assert [row["values"]["fields"]["value"] for row in records_by_version[version_ids["older"]]] == [
            "older"
        ]
        assert [row["values"]["fields"]["value"] for row in records_by_version[version_ids["newer"]]] == [
            "newer"
        ]
    finally:
        verification_session.close()
