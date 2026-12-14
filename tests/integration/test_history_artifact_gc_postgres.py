from __future__ import annotations

import hashlib
import io
import ipaddress
import os
import re
import tempfile
from collections.abc import Generator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.base import Base
from app.models import analise, companhia, fca, financeiro, fre, ingestion, sincronizacao, usuario  # noqa: F401
from app.models.ingestion import IngestionRun
from app.services.ingestion import history
from app.services.ingestion.history import HistoryPackageMemberInput
from app.services.ingestion.history_artifact_gc import recolher_artefatos_historico_orfaos
from app.services.ingestion.versioned_artifact_store import (
    ArtifactStoreUnavailable,
    LocalVersionedArtifactStore,
    StoredArtifact,
)


@pytest.fixture()
def postgres_session() -> Generator[tuple[Session, LocalVersionedArtifactStore], None, None]:
    database_url = os.getenv("CVM_TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("CVM_TEST_POSTGRES_URL nao configurado")
    parsed_url = make_url(database_url)
    host = parsed_url.host
    is_local_host = host in {"localhost", "host.docker.internal"}
    if host is not None and not is_local_host:
        try:
            is_local_host = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_local_host = False
    if not is_local_host:
        pytest.fail("CVM_TEST_POSTGRES_URL deve apontar para um host PostgreSQL local")

    engine = create_engine(database_url, pool_pre_ping=True)
    with engine.connect() as connection:
        database_name = connection.scalar(text("SELECT current_database()"))
    if database_name != "cvm_history_test":
        engine.dispose()
        pytest.fail("CVM_TEST_POSTGRES_URL deve conectar ao banco descartavel cvm_history_test")

    schema = f"history_gc_{uuid4().hex}"
    if not re.fullmatch(r"history_gc_[0-9a-f]{32}", schema):
        engine.dispose()
        pytest.fail("nome do schema de teste invalido")
    with engine.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    isolated_engine = engine.execution_options(schema_translate_map={None: schema})
    Base.metadata.create_all(bind=isolated_engine)
    session_factory = sessionmaker(
        bind=isolated_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session = session_factory()
    with tempfile.TemporaryDirectory(prefix="tucano-history-gc-it-") as temp_dir:
        store = LocalVersionedArtifactStore(Path(temp_dir) / "history")
        try:
            yield session, store
        finally:
            session.rollback()
            session.close()
            try:
                Base.metadata.drop_all(bind=isolated_engine)
            finally:
                with engine.begin() as connection:
                    connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            engine.dispose()


def test_postgres_gc_deletes_only_old_unreferenced_artifacts_under_publication_lock(
    postgres_session: tuple[Session, LocalVersionedArtifactStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db, store = postgres_session
    settings = get_settings()
    monkeypatch.setattr(settings, "ingestion_history_enabled_sources", "dfp")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)

    run = IngestionRun(tipo_fonte="dfp", ano=2025, status="sucesso", phase="complete")
    db.add(run)
    db.flush()
    with history.HistoryWriter(
        db,
        run=run,
        member_name="dfp_cia_aberta_2025.csv",
        row_kind="raw_csv",
        source_sha256=hashlib.sha256(b"source member").hexdigest(),
        contract_version="raw-csv-v1",
        logical_file="dfp_2025.zip",
    ) as writer:
        writer.write_rows([{"record_type": "row", "fields": {"id": "1", "value": "persisted"}}])
        version = writer.finalize()
    assert version is not None
    package = history.record_history_package(
        db,
        run=run,
        logical_file="dfp_2025.zip",
        source_sha256=hashlib.sha256(b"source archive").hexdigest(),
        members=[
            HistoryPackageMemberInput(
                member_name="dfp_cia_aberta_2025.csv",
                sha256=hashlib.sha256(b"source member").hexdigest(),
                size_bytes=13,
                header=["id", "value"],
                status="success",
                coverage_status="complete",
                history_version_ids=(version.id,),
            )
        ],
        complete=True,
    )
    assert package is not None
    db.commit()

    old_orphan = store.put_stream(io.BytesIO(b"old orphan"))
    recent_orphan = store.put_stream(io.BytesIO(b"recent orphan"))
    old_path = store._path_for_key(old_orphan.key)
    old_timestamp = (datetime.now(UTC) - timedelta(days=3)).timestamp()
    os.utime(old_path, (old_timestamp, old_timestamp))
    referenced_before = {item.key for item in store.iter_objects()} - {old_orphan.key, recent_orphan.key}

    report = recolher_artefatos_historico_orfaos(
        db,
        store=store,
        grace_period=timedelta(days=1),
        dry_run=False,
    )

    assert report.dry_run is False
    assert report.orphan_objects == 2
    assert report.eligible_objects == 1
    assert report.protected_recent_objects == 1
    assert report.deleted_objects == 1
    remaining = {item.key for item in store.iter_objects()}
    assert old_orphan.key not in remaining
    assert recent_orphan.key in remaining
    assert referenced_before <= remaining
    records = history.iter_history_records(db, str(version.id), version.membro)
    assert records["items"][0]["values"]["fields"]["value"] == "persisted"
    db.rollback()

    failed_orphan = store.put_stream(io.BytesIO(b"must survive inventory failure"))
    failed_orphan_path = store._path_for_key(failed_orphan.key)
    os.utime(failed_orphan_path, (old_timestamp, old_timestamp))

    class FailingInventoryStore(LocalVersionedArtifactStore):
        def __init__(self, root: Path) -> None:
            super().__init__(root)
            self.deleted: list[str] = []

        def iter_objects(self) -> Iterator[StoredArtifact]:
            yield from super().iter_objects()
            raise ArtifactStoreUnavailable("history_s3_list_failed")

        def delete_object(self, key: str) -> None:
            self.deleted.append(key)
            super().delete_object(key)

    failing_store = FailingInventoryStore(store.root)
    with pytest.raises(ArtifactStoreUnavailable, match="history_s3_list_failed"):
        recolher_artefatos_historico_orfaos(
            db,
            store=failing_store,
            grace_period=timedelta(days=1),
            dry_run=False,
        )
    assert failing_store.deleted == []
    assert store.verify(failed_orphan.key, failed_orphan.sha256, failed_orphan.size_bytes)
