from __future__ import annotations

import hashlib
import io
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.ingestion import IngestionHistoryPackageVersion, IngestionHistoryVersion, IngestionRun
from app.services.ingestion import history
from app.services.ingestion.history import HistoryPackageMemberInput
from app.services.ingestion.history_artifact_gc import recolher_artefatos_historico_orfaos
from app.services.ingestion.versioned_artifact_store import (
    ArtifactStoreUnavailable,
    LocalVersionedArtifactStore,
)


def _published_history(db_session: Session, store: LocalVersionedArtifactStore) -> tuple[IngestionRun, Any]:
    run = IngestionRun(tipo_fonte="dfp", ano=2025, status="sucesso", phase="complete")
    db_session.add(run)
    db_session.flush()
    with history.HistoryWriter(
        db_session,
        run=run,
        member_name="dfp_cia_aberta_2025.csv",
        row_kind="raw_csv",
        source_sha256=hashlib.sha256(b"source member").hexdigest(),
        contract_version="raw-csv-v1",
        logical_file="dfp_2025.zip",
    ) as writer:
        writer.write_rows([{"record_type": "row", "fields": {"id": "1", "value": "stable"}}])
        version = writer.finalize()
    assert version is not None
    package = history.record_history_package(
        db_session,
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
    db_session.commit()
    return run, version


def test_history_gc_defaults_to_report_and_protects_recent_orphans(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(get_settings(), "ingestion_history_enabled_sources", "dfp")
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    _published_history(db_session, store)

    old_orphan = store.put_stream(io.BytesIO(b"old orphan"))
    recent_orphan = store.put_stream(io.BytesIO(b"recent orphan"))
    old_path = store._path_for_key(old_orphan.key)
    old_timestamp = (datetime.now(UTC) - timedelta(days=3)).timestamp()
    os.utime(old_path, (old_timestamp, old_timestamp))
    before = {item.key for item in store.iter_objects()}

    report = recolher_artefatos_historico_orfaos(
        db_session,
        store=store,
        grace_period=timedelta(days=1),
        now=datetime.now(UTC),
    )

    assert report.dry_run is True
    assert report.orphan_objects == 2
    assert report.eligible_objects == 1
    assert report.protected_recent_objects == 1
    assert report.deleted_objects == 0
    assert {item.key for item in store.iter_objects()} == before
    with pytest.raises(RuntimeError, match="history_gc_apply_requires_postgresql"):
        recolher_artefatos_historico_orfaos(
            db_session,
            store=store,
            grace_period=timedelta(days=1),
            dry_run=False,
        )
    assert store.verify(old_orphan.key, old_orphan.sha256, old_orphan.size_bytes)
    assert store.verify(recent_orphan.key, recent_orphan.sha256, recent_orphan.size_bytes)


def test_history_gc_fails_closed_if_a_published_manifest_is_corrupt(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(get_settings(), "ingestion_history_enabled_sources", "dfp")
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    _, version = _published_history(db_session, store)
    orphan = store.put_stream(io.BytesIO(b"orphan must not be deleted"))
    store._path_for_key(version.manifest_key).write_bytes(b"corrupt")

    with pytest.raises(ArtifactStoreUnavailable, match="history_gc_referenced_manifest_invalid"):
        recolher_artefatos_historico_orfaos(
            db_session,
            store=store,
            grace_period=timedelta(days=1),
        )

    assert store.verify(orphan.key, orphan.sha256, orphan.size_bytes)


def test_history_gc_fails_closed_for_a_manifest_partition_without_a_base_layer(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(get_settings(), "ingestion_history_enabled_sources", "dfp")
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    _, version = _published_history(db_session, store)
    with store.open_stream(version.manifest_key) as stream:
        manifest = json.load(stream)
    partition = next(iter(manifest["partitions"].values()))
    partition["layers"] = []
    encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    replacement = store.put_stream(
        io.BytesIO(encoded),
        content_type="application/vnd.tucano.ingestion-history-index+json",
    )
    db_session.execute(
        update(IngestionHistoryVersion)
        .where(IngestionHistoryVersion.id == version.id)
        .values(
            manifest_key=replacement.key,
            manifest_sha256=replacement.sha256,
            manifest_size_bytes=replacement.size_bytes,
        )
    )
    db_session.commit()

    orphan = store.put_stream(io.BytesIO(b"must survive invalid partition manifest"))
    orphan_path = store._path_for_key(orphan.key)
    old_timestamp = (datetime.now(UTC) - timedelta(days=3)).timestamp()
    os.utime(orphan_path, (old_timestamp, old_timestamp))

    with pytest.raises(ArtifactStoreUnavailable, match="history_gc_referenced_manifest_invalid"):
        recolher_artefatos_historico_orfaos(
            db_session,
            store=store,
            grace_period=timedelta(days=1),
        )

    assert store.verify(orphan.key, orphan.sha256, orphan.size_bytes)


def test_history_gc_fails_closed_for_a_dangling_package_version_reference(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(get_settings(), "ingestion_history_enabled_sources", "dfp")
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    _published_history(db_session, store)
    package = db_session.scalar(select(IngestionHistoryPackageVersion))
    assert package is not None
    with store.open_stream(package.manifest_key) as stream:
        manifest = json.load(stream)
    manifest["members"][0]["history_version_ids"] = [str(uuid4())]
    encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    replacement = store.put_stream(
        io.BytesIO(encoded),
        content_type="application/vnd.tucano.ingestion-package+json",
    )
    db_session.execute(
        update(IngestionHistoryPackageVersion)
        .where(IngestionHistoryPackageVersion.id == package.id)
        .values(
            manifest_key=replacement.key,
            manifest_sha256=replacement.sha256,
            manifest_size_bytes=replacement.size_bytes,
        )
    )
    db_session.commit()

    orphan = store.put_stream(io.BytesIO(b"must survive dangling package reference"))
    orphan_path = store._path_for_key(orphan.key)
    old_timestamp = (datetime.now(UTC) - timedelta(days=3)).timestamp()
    os.utime(orphan_path, (old_timestamp, old_timestamp))

    with pytest.raises(ArtifactStoreUnavailable, match="history_gc_package_reference_invalid"):
        recolher_artefatos_historico_orfaos(
            db_session,
            store=store,
            grace_period=timedelta(days=1),
        )

    assert store.verify(orphan.key, orphan.sha256, orphan.size_bytes)
