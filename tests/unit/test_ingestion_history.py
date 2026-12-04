from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.models.ingestion import (
    IngestionHistoryHead,
    IngestionHistoryPackageObservation,
    IngestionHistoryVersion,
    IngestionRun,
)
from app.services.ingestion import history, ipe
from app.services.ingestion.versioned_artifact_store import (
    ArtifactStoreUnavailable,
    LocalVersionedArtifactStore,
    S3VersionedArtifactStore,
)


def _run(db_session: Session, year: int = 2025) -> IngestionRun:
    run = IngestionRun(tipo_fonte="dfp", ano=year, status="sucesso", phase="complete")
    db_session.add(run)
    db_session.flush()
    return run


def _key_by_id(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": row["id"]}


def _writer(
    db_session: Session,
    run: IngestionRun,
    *,
    key: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    contract_version: str = "normalized-record-v1",
    source_sha256: str = "a" * 64,
) -> history.HistoryWriter:
    return history.HistoryWriter(
        db_session,
        run=run,
        member_name="dfp_cia_aberta_2025.csv",
        row_kind="demo",
        source_sha256=source_sha256,
        contract_version=contract_version,
        logical_file="dfp_2025.zip",
        natural_key_fn=key,
    )


def _finalize(
    writer: history.HistoryWriter,
    *,
    complete: bool = True,
    coverage_message: str | None = None,
) -> IngestionHistoryVersion:
    version = writer.finalize(complete=complete, coverage_message=coverage_message)
    assert version is not None
    return version


def test_history_counts_rows_not_duplicate_ordinals(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    key: Callable[[dict[str, Any]], dict[str, Any]] = _key_by_id

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows(
            [
                {"id": "one", "value": 1},
                {"id": "two", "value": 2},
                {"id": "duplicate", "value": 3},
                {"id": "duplicate", "value": 3},
            ]
        )
        base = _finalize(writer)
    db_session.commit()

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows(
            [
                {"id": "one", "value": 10},
                {"id": "duplicate", "value": 3},
                {"id": "duplicate", "value": 3},
                {"id": "four", "value": 4},
            ]
        )
        current = _finalize(writer)
    db_session.commit()

    assert current.inserted_count == 1
    assert current.removed_count == 1
    assert current.updated_count == 1
    assert current.unchanged_count == 2

    diff = history.iter_history_changes(
        db_session,
        str(current.id),
        current.membro,
        base_version_id=str(base.id),
    )
    assert {item["change_type"] for item in diff["items"]} == {"inserted", "removed", "updated"}


@pytest.mark.parametrize(
    ("artifact_kind", "damage", "message"),
    [
        ("manifest", "missing", "history_artifact_checksum_invalid_or_missing"),
        ("manifest", "corrupted", "history_artifact_checksum_invalid_or_missing"),
        ("partition", "missing", "history_partition_checksum_invalid_or_missing"),
        ("partition", "corrupted", "history_partition_checksum_invalid_or_missing"),
    ],
)
def test_history_reads_reject_missing_or_corrupted_artifacts(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    artifact_kind: str,
    damage: str,
    message: str,
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    with _writer(db_session, _run(db_session)) as writer:
        writer.write_rows([{"id": "one", "value": "persisted"}])
        version = _finalize(writer)
    db_session.commit()

    key = version.manifest_key
    if artifact_kind == "partition":
        with store.open_stream(version.manifest_key) as stream:
            manifest = json.load(stream)
        partition = next(iter(manifest["partitions"].values()))
        key = partition["layers"][0]["key"]
    artifact_path = store._path_for_key(key)
    if damage == "missing":
        artifact_path.unlink()
    else:
        artifact_path.write_bytes(artifact_path.read_bytes() + b"corruption")

    with pytest.raises(OSError, match=message):
        history.iter_history_records(db_session, str(version.id), version.membro)


@pytest.mark.parametrize("failure", ["upload", "readback", "timeout"])
def test_artifact_publication_failure_does_not_publish_history_rows_or_head(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    class FailingS3Client:
        def head_object(self, **_kwargs: Any) -> dict[str, Any]:
            class MissingObject(RuntimeError):
                response = {
                    "Error": {"Code": "NoSuchKey"},
                    "ResponseMetadata": {"HTTPStatusCode": 404},
                }

            raise MissingObject("simulated missing key")

        def put_object(self, **_kwargs: Any) -> None:
            if failure == "upload":
                raise RuntimeError("simulated upload failure")
            if failure == "timeout":
                raise TimeoutError("simulated storage timeout")

        def get_object(self, **_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("simulated readback failure")

    store = S3VersionedArtifactStore(FailingS3Client(), bucket="history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    with _writer(db_session, _run(db_session)) as writer:
        writer.write_rows([{"id": "one", "value": "not yet published"}])
        with pytest.raises(ArtifactStoreUnavailable):
            writer.finalize()

    assert db_session.query(IngestionHistoryVersion).count() == 0
    assert db_session.query(IngestionHistoryHead).count() == 0


def test_database_rollback_after_artifact_upload_leaves_only_unreferenced_objects(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    with _writer(db_session, _run(db_session), key=_key_by_id) as writer:
        writer.write_rows([{"id": "one", "value": "uploaded before commit"}])
        version = _finalize(writer)
        prepared_keys = {item.key for item in store.iter_objects()}

    assert version.manifest_key in prepared_keys
    assert prepared_keys
    db_session.rollback()

    assert db_session.query(IngestionHistoryVersion).count() == 0
    assert db_session.query(IngestionHistoryHead).count() == 0
    assert {item.key for item in store.iter_objects()} == prepared_keys


def test_history_change_pages_are_bounded_and_continue_after_cursor(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    key: Callable[[dict[str, Any]], dict[str, Any]] = _key_by_id

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": str(index), "value": 0} for index in range(4)])
        base = _finalize(writer)
    db_session.commit()

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": str(index), "value": 1} for index in range(4)])
        current = _finalize(writer)
    db_session.commit()

    first = history.iter_history_changes(
        db_session,
        str(current.id),
        current.membro,
        base_version_id=str(base.id),
        limit=2,
    )
    assert len(first["items"]) == 2
    assert first["next_cursor"] is not None

    second = history.iter_history_changes(
        db_session,
        str(current.id),
        current.membro,
        base_version_id=str(base.id),
        cursor=first["next_cursor"],
        limit=2,
    )
    assert len(second["items"]) == 2
    assert {item["identity_hash"] for item in first["items"]}.isdisjoint(
        {item["identity_hash"] for item in second["items"]}
    )
    with pytest.raises(ValueError, match="cursor_historico_contexto_incompativel"):
        history.iter_history_changes(
            db_session,
            str(current.id),
            current.membro,
            base_version_id=str(base.id),
            cursor=first["next_cursor"],
            limit=2,
            change_type="updated",
        )


def test_partial_history_does_not_advance_comparable_head(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)

    with _writer(db_session, _run(db_session)) as writer:
        writer.write_rows([{"value": "first"}])
        complete = _finalize(writer)
    db_session.commit()

    with _writer(db_session, _run(db_session)) as writer:
        writer.write_rows([{"value": "partial"}])
        partial = _finalize(writer, complete=False, coverage_message="rejected rows")
    db_session.commit()

    head = db_session.query(IngestionHistoryHead).one()
    assert str(head.latest_version_id) == str(complete.id)
    with pytest.raises(ValueError, match="cobertura_historica_incompleta"):
        history.iter_history_changes(
            db_session,
            str(partial.id),
            partial.membro,
            base_version_id=str(complete.id),
        )


def test_partial_history_retry_can_publish_complete_version_for_same_run(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    run = _run(db_session)

    with _writer(db_session, run) as writer:
        writer.write_rows([{"value": "recovered"}])
        partial = _finalize(writer, complete=False, coverage_message="temporary parse failure")
    db_session.commit()

    with _writer(db_session, run) as writer:
        writer.write_rows([{"value": "recovered"}])
        complete = _finalize(writer)
    db_session.commit()

    assert partial.id != complete.id
    assert partial.coverage_status == "partial"
    assert complete.coverage_status == "complete"
    head = db_session.query(IngestionHistoryHead).one()
    assert head.latest_version_id == complete.id
    versions = db_session.query(IngestionHistoryVersion).filter_by(ingestion_run_id=run.id).all()
    assert {version.id for version in versions} == {partial.id, complete.id}


def test_late_complete_history_version_does_not_regress_scope_head(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    older_run = _run(db_session)
    older_run.started_at = datetime(2020, 1, 1)
    newer_run = _run(db_session)

    with _writer(db_session, newer_run) as writer:
        writer.write_rows([{"value": "newer"}])
        newer = _finalize(writer)
    db_session.commit()

    with _writer(db_session, older_run) as writer:
        writer.write_rows([{"value": "older"}])
        older = _finalize(writer)
    db_session.commit()

    head = db_session.query(IngestionHistoryHead).one()
    assert head.latest_version_id == newer.id
    assert older.is_base_snapshot is True
    assert older.parent_version_id is None


def test_contract_change_starts_a_new_comparison_base(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)

    with _writer(db_session, _run(db_session), contract_version="record-v1") as writer:
        writer.write_rows([{"value": "old"}])
        previous = _finalize(writer)
    db_session.commit()

    with _writer(db_session, _run(db_session), contract_version="record-v2") as writer:
        writer.write_rows([{"value": "new"}])
        current = _finalize(writer)
    db_session.commit()

    assert current.is_base_snapshot is True
    assert current.parent_version_id == previous.id  # lineage is kept separately from comparability
    manifest = history.get_history_version(db_session, str(current.id))
    assert manifest is not None
    assert manifest["parent_version_id"] == str(previous.id)
    assert manifest["execucao_sincronizacao_id"] is None
    with pytest.raises(ValueError, match="base_historica_ausente"):
        history.iter_history_changes(db_session, str(current.id), current.membro)


def test_raw_csv_history_ignores_line_reordering(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    before_payload = b"id;value\n1;one\n2;two\n"
    after_payload = b"id;value\n2;two\n1;one\n"

    before = history.record_raw_csv_history(
        db_session,
        run=_run(db_session),
        member_name="sample.csv",
        payload=before_payload,
        source_sha256="b" * 64,
        logical_file="sample.zip",
    )
    db_session.commit()
    assert before is not None
    current = history.record_raw_csv_history(
        db_session,
        run=_run(db_session),
        member_name="sample.csv",
        payload=after_payload,
        source_sha256="c" * 64,
        logical_file="sample.zip",
    )
    db_session.commit()
    assert current is not None

    assert current.inserted_count == 0
    assert current.removed_count == 0
    assert current.updated_count == 0
    assert current.unchanged_count == 3  # header is retained as a structural row
    changes = history.iter_history_changes(
        db_session,
        str(current.id),
        "sample.csv",
        base_version_id=str(before.id),
    )
    assert changes["items"] == []


def test_unknown_member_multiset_diff_preserves_duplicate_removal_and_content_changes(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    member = "fca_cia_aberta_future_member_2025.csv"
    versions: list[IngestionHistoryVersion] = []

    for rows, source_hash in (
        ([{"cell": "A"}, {"cell": "A"}, {"cell": "B"}], "1" * 64),
        ([{"cell": "B"}, {"cell": "A"}], "2" * 64),
        ([{"cell": "C"}, {"cell": "B"}], "3" * 64),
    ):
        run = IngestionRun(tipo_fonte="fca", ano=2025, status="sucesso", phase="complete")
        db_session.add(run)
        db_session.flush()
        with history.HistoryWriter(
            db_session,
            run=run,
            member_name=member,
            row_kind="unmapped_member_rows",
            dataset=None,
            source_sha256=source_hash,
            contract_version="normalized-record-v1",
            logical_file="fca_cia_aberta_2025.zip",
        ) as writer:
            writer.write_rows(rows)
            versions.append(_finalize(writer))
        db_session.commit()

    baseline, reduced, changed = versions
    removed = history.iter_history_changes(
        db_session,
        str(reduced.id),
        member,
        base_version_id=str(baseline.id),
    )["items"]
    assert len(removed) == 1
    assert removed[0]["change_type"] == "removed"
    assert removed[0]["before"] == [{"cell": "A"}]

    changed_content = history.iter_history_changes(
        db_session,
        str(changed.id),
        member,
        base_version_id=str(reduced.id),
    )["items"]
    assert {item["change_type"] for item in changed_content} == {"inserted", "removed"}


def test_natural_identity_reports_ambiguous_value_variants_as_sets(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    versions: list[IngestionHistoryVersion] = []

    for rows, source_hash in (
        ([{"protocolo_entrega": "IPE-42", "tipo": "COMUNICADO", "versao": 1, "assunto": "before"}], "4" * 64),
        ([
            {"protocolo_entrega": "IPE-42", "tipo": "COMUNICADO", "versao": 1, "assunto": "after-a"},
            {"protocolo_entrega": "IPE-42", "tipo": "COMUNICADO", "versao": 1, "assunto": "after-b"},
        ], "5" * 64),
    ):
        run = IngestionRun(tipo_fonte="ipe", ano=2025, status="sucesso", phase="complete")
        db_session.add(run)
        db_session.flush()
        with history.HistoryWriter(
            db_session,
            run=run,
            member_name="ipe_cia_aberta_2025.csv",
            row_kind="ipe_documento",
            dataset="original",
            source_sha256=source_hash,
            contract_version="ipe-normalized-v2",
            logical_file="ipe_cia_aberta_2025.csv",
            natural_key_fn=ipe._ipe_history_key,
        ) as writer:
            writer.write_rows(rows)
            versions.append(_finalize(writer))
        db_session.commit()

    previous, current = versions
    changes = history.iter_history_changes(
        db_session,
        str(current.id),
        current.membro,
        base_version_id=str(previous.id),
    )["items"]
    assert len(changes) == 1
    assert changes[0]["change_type"] == "variants_changed"
    assert changes[0]["before"] == [
        {"protocolo_entrega": "IPE-42", "tipo": "COMUNICADO", "versao": 1, "assunto": "before"}
    ]
    assert {item["assunto"] for item in changes[0]["after"]} == {"after-a", "after-b"}


def test_hybrid_identity_reports_missing_protocol_duplicate_as_one_removal(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    versions: list[IngestionHistoryVersion] = []

    for rows, source_hash in (
        ([
            {"protocolo_entrega": None, "tipo": "COMUNICADO", "versao": 1, "assunto": "same"},
            {"protocolo_entrega": None, "tipo": "COMUNICADO", "versao": 1, "assunto": "same"},
        ], "6" * 64),
        ([{"protocolo_entrega": None, "tipo": "COMUNICADO", "versao": 1, "assunto": "same"}], "7" * 64),
    ):
        run = IngestionRun(tipo_fonte="ipe", ano=2025, status="sucesso", phase="complete")
        db_session.add(run)
        db_session.flush()
        with history.HistoryWriter(
            db_session,
            run=run,
            member_name="ipe_cia_aberta_2025.csv",
            row_kind="ipe_documento",
            dataset="original",
            source_sha256=source_hash,
            contract_version="ipe-normalized-v2",
            logical_file="ipe_cia_aberta_2025.csv",
            natural_key_fn=ipe._ipe_history_key,
        ) as writer:
            writer.write_rows(rows)
            versions.append(_finalize(writer))
        db_session.commit()

    previous, current = versions
    changes = history.iter_history_changes(
        db_session,
        str(current.id),
        current.membro,
        base_version_id=str(previous.id),
    )["items"]
    assert len(changes) == 1
    assert changes[0]["change_type"] == "removed"
    assert changes[0]["before"] == [
        {"protocolo_entrega": None, "tipo": "COMUNICADO", "versao": 1, "assunto": "same"}
    ]


def test_history_diff_distinguishes_missing_null_and_decimal_precision() -> None:
    changes = history._field_diff(
        {"decimal": "100.00", "empty": ""},
        {"decimal": "100.0", "empty": None, "new_null": None},
    )

    assert changes["decimal"] == {"before": "100.00", "after": "100.0"}
    assert changes["empty"] == {"before": "", "after": None}
    assert changes["new_null"] == {"before": {"$missing": True}, "after": None}


def test_history_canonical_json_sorts_objects_and_sets_but_preserves_list_order() -> None:
    assert history._canonical_json({"b": 2, "a": 1}) == history._canonical_json({"a": 1, "b": 2})
    assert history._canonical_json({"values": {"b", "a"}}) == history._canonical_json(
        {"values": {"a", "b"}}
    )
    assert history._canonical_json({"values": ["a", "b"]}) != history._canonical_json(
        {"values": ["b", "a"]}
    )


def test_catalog_policy_rejects_writer_identity_or_contract_drift(db_session: Session) -> None:
    run = _run(db_session)

    with pytest.raises(ValueError, match="history_adapter_identity_strategy_mismatches_source_registry"):
        history.HistoryWriter(
            db_session,
            run=run,
            member_name="dfp_cia_aberta_2025.csv",
            row_kind="dfp_documento",
            source_sha256="d" * 64,
            contract_version="financial-normalized-v1",
        )

    with pytest.raises(ValueError, match="history_adapter_contract_version_mismatches_source_registry"):
        history.HistoryWriter(
            db_session,
            run=run,
            member_name="dfp_cia_aberta_2025.csv",
            row_kind="dfp_documento",
            source_sha256="d" * 64,
            contract_version="financial-normalized-v0",
            natural_key_fn=_key_by_id,
        )


def test_empty_snapshot_is_partial_and_does_not_advance_history_head(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)

    with _writer(db_session, _run(db_session)) as writer:
        writer.write_rows([{"value": "baseline"}])
        first = _finalize(writer)
    db_session.commit()

    with _writer(db_session, _run(db_session)) as writer:
        empty = _finalize(writer)
    db_session.commit()

    head = db_session.query(IngestionHistoryHead).one()
    assert empty.coverage_status == "partial"
    assert empty.coverage_message == "empty_snapshot_not_authorized_by_source_contract"
    assert head.latest_version_id == first.id


def test_decimal_scale_is_preserved_in_historical_values_and_changes(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    key: Callable[[dict[str, Any]], dict[str, Any]] = _key_by_id

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": "value", "amount": Decimal("100.00")}])
        base = _finalize(writer)
    db_session.commit()

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": "value", "amount": Decimal("100.0")}])
        current = _finalize(writer)
    db_session.commit()

    changes = history.iter_history_changes(
        db_session,
        str(current.id),
        current.membro,
        base_version_id=str(base.id),
    )
    assert changes["items"][0]["fields"]["amount"] == {"before": "100.00", "after": "100.0"}


def test_raw_csv_column_reordering_does_not_change_every_data_row(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    before = history.record_raw_csv_history(
        db_session,
        run=_run(db_session),
        member_name="sample.csv",
        payload=b"id;value\n1;one\n2;two\n",
        source_sha256="e" * 64,
        logical_file="sample.zip",
    )
    db_session.commit()
    current = history.record_raw_csv_history(
        db_session,
        run=_run(db_session),
        member_name="sample.csv",
        payload=b"value;id\ntwo;2\none;1\n",
        source_sha256="f" * 64,
        logical_file="sample.zip",
    )
    db_session.commit()
    assert before is not None and current is not None

    assert current.inserted_count == 1
    assert current.removed_count == 1
    assert current.unchanged_count == 2
    changes = history.iter_history_changes(
        db_session,
        str(current.id),
        "sample.csv",
        base_version_id=str(before.id),
    )
    assert {item["change_type"] for item in changes["items"]} == {"inserted", "removed"}


def test_complete_member_history_requires_every_required_member(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    history.record_raw_csv_history(
        db_session,
        run=_run(db_session),
        member_name="required.csv",
        payload=b"id;value\n1;one\n",
        source_sha256="d" * 64,
        logical_file="sample.zip",
    )
    db_session.commit()

    assert not history.has_complete_member_history(
        db_session,
        tipo_fonte="dfp",
        ano=2025,
        member_names=("required.csv", "another-required.csv"),
        row_kind="raw_csv",
    )
    assert history.has_complete_member_history(
        db_session,
        tipo_fonte="dfp",
        ano=2025,
        member_names=("required.csv",),
        row_kind="raw_csv",
    )


def test_partitioned_history_reuses_unchanged_partitions_and_records_a_delta(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    key: Callable[[dict[str, Any]], dict[str, Any]] = _key_by_id

    ids_by_prefix: dict[str, list[str]] = {}
    for index in range(20_000):
        value = f"row-{index}"
        prefix = hashlib.sha256(history._canonical_json({"id": value}).encode()).hexdigest()[:2]
        ids_by_prefix.setdefault(prefix, []).append(value)
        if len(ids_by_prefix[prefix]) >= 40 and len(ids_by_prefix) >= 2:
            break
    changed_prefix = next(prefix for prefix, prefix_ids in ids_by_prefix.items() if len(prefix_ids) >= 40)
    stable_prefix = next(prefix for prefix in ids_by_prefix if prefix != changed_prefix)
    changed_ids = ids_by_prefix[changed_prefix][:40]
    stable_id = ids_by_prefix[stable_prefix][0]

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows(
            [
                {"id": value, "value": hashlib.sha256(value.encode()).hexdigest()}
                for value in changed_ids
            ]
            + [{"id": stable_id, "value": "stable"}]
        )
        base = _finalize(writer)
    db_session.commit()

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows(
            [
                {
                    "id": value,
                    "value": "changed" if index == 0 else hashlib.sha256(value.encode()).hexdigest(),
                }
                for index, value in enumerate(changed_ids)
            ]
            + [{"id": stable_id, "value": "stable"}]
        )
        current = _finalize(writer)
    db_session.commit()
    assert base is not None and current is not None

    with store.open_stream(base.manifest_key) as stream:
        base_index = json.load(stream)
    with store.open_stream(current.manifest_key) as stream:
        current_index = json.load(stream)

    assert current_index["version"] == 2
    assert current_index["partitions"][stable_prefix] == base_index["partitions"][stable_prefix]
    assert current_index["partitions"][changed_prefix]["delta_count"] == 1
    assert [layer["kind"] for layer in current_index["partitions"][changed_prefix]["layers"]] == [
        "base",
        "delta",
    ]
    assert current.updated_count == 1
    assert current.unchanged_count == 40
    records = {row["natural_key"]["id"]: row for row in history._version_records(store, current)}
    assert records[changed_ids[0]]["values"] == {"id": changed_ids[0], "value": "changed"}
    assert records[stable_id]["values"] == {"id": stable_id, "value": "stable"}


def test_partitioned_history_preserves_a_b_a_versions_and_reconstructs_each(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    key: Callable[[dict[str, Any]], dict[str, Any]] = _key_by_id
    versions: list[IngestionHistoryVersion] = []

    for value, source_sha256 in (("A", "1" * 64), ("B", "2" * 64), ("A", "1" * 64)):
        with _writer(
            db_session,
            _run(db_session),
            key=key,
            source_sha256=source_sha256,
        ) as writer:
            writer.write_rows([{"id": "stable", "value": value}])
            versions.append(_finalize(writer))
        db_session.commit()

    first, middle, last = versions
    assert len({version.id for version in versions}) == 3
    assert middle.parent_version_id == first.id
    assert last.parent_version_id == middle.id
    for version, expected in ((first, "A"), (middle, "B"), (last, "A")):
        records = list(history._version_records(store, version))
        assert [item["values"]["value"] for item in records] == [expected]

    changes = history.iter_history_changes(
        db_session,
        str(last.id),
        last.membro,
        base_version_id=str(middle.id),
    )
    assert changes["items"][0]["change_type"] == "updated"
    assert changes["items"][0]["before"] == {"id": "stable", "value": "B"}
    assert changes["items"][0]["after"] == {"id": "stable", "value": "A"}


def test_partitioned_history_compacts_after_eight_deltas(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    key: Callable[[dict[str, Any]], dict[str, Any]] = _key_by_id
    ids_by_prefix: dict[str, list[str]] = {}
    for index in range(100_000):
        value = f"compact-{index}"
        prefix = hashlib.sha256(history._canonical_json({"id": value}).encode()).hexdigest()[:2]
        ids_by_prefix.setdefault(prefix, []).append(value)
        if len(ids_by_prefix[prefix]) == 100:
            break
    selected_prefix = next(prefix for prefix, values in ids_by_prefix.items() if len(values) == 100)
    selected_ids = ids_by_prefix[selected_prefix]
    stable_values = {
        value: hashlib.sha256(value.encode()).hexdigest() * 2 for value in selected_ids
    }
    source_hashes = [hashlib.sha256(f"compact-run-{index}".encode()).hexdigest() for index in range(9)]

    with _writer(
        db_session,
        _run(db_session),
        key=key,
        source_sha256=source_hashes[0],
    ) as writer:
        writer.write_rows([{"id": value, "value": stable_values[value]} for value in selected_ids])
        base = _finalize(writer)
    db_session.commit()
    assert base is not None

    current_value = "updated-0"
    for index in range(1, 9):
        with _writer(
            db_session,
            _run(db_session),
            key=key,
            source_sha256=source_hashes[index],
        ) as writer:
            rows = [
                {"id": value, "value": current_value if value == selected_ids[0] else stable_values[value]}
                for value in selected_ids
            ]
            writer.write_rows(rows)
            current = _finalize(writer)
        db_session.commit()
        assert current is not None
        with store.open_stream(current.manifest_key) as stream:
            manifest = json.load(stream)
        partition = manifest["partitions"][selected_prefix]
        if index < 8:
            assert partition["delta_count"] == index
            assert [layer["kind"] for layer in partition["layers"]][-1] == "delta"
        else:
            assert partition["delta_count"] == 0
            assert [layer["kind"] for layer in partition["layers"]] == ["base"]
        current_value = f"updated-{index}"

    latest_records = {row["natural_key"]["id"]: row for row in history._version_records(store, current)}
    assert latest_records[selected_ids[0]]["values"]["value"] == "updated-7"


def test_history_cursor_is_bound_to_version_member_and_filters(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class TrackingStore(LocalVersionedArtifactStore):
        def __init__(self, root: Path) -> None:
            super().__init__(root)
            self.verified_keys: list[str] = []

        def verify(self, key: str, expected_sha256: str, expected_size: int | None = None) -> bool:
            self.verified_keys.append(key)
            return super().verify(key, expected_sha256, expected_size)

    store = TrackingStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    key: Callable[[dict[str, Any]], dict[str, Any]] = _key_by_id
    ids_by_prefix: dict[str, str] = {}
    for index in range(100):
        value = f"cursor-{index}"
        prefix = hashlib.sha256(history._canonical_json({"id": value}).encode()).hexdigest()[:2]
        ids_by_prefix.setdefault(prefix, value)
        if len(ids_by_prefix) == 2:
            break
    ids = list(ids_by_prefix.values())

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": value, "value": value} for value in ids])
        version = _finalize(writer)
    db_session.commit()
    assert version is not None

    page = history.iter_history_records(db_session, str(version.id), version.membro, limit=1)
    assert page["next_cursor"] is not None
    with store.open_stream(version.manifest_key) as stream:
        manifest = json.load(stream)
    first_prefix = sorted(manifest["partitions"])[0]
    first_partition_keys = {
        layer["key"] for layer in manifest["partitions"][first_prefix]["layers"]
    }
    store.verified_keys.clear()
    next_page = history.iter_history_records(
        db_session,
        str(version.id),
        version.membro,
        cursor=page["next_cursor"],
        limit=1,
    )
    assert len(next_page["items"]) == 1
    assert not first_partition_keys.intersection(store.verified_keys)
    with pytest.raises(ValueError, match="cursor_historico_contexto_incompativel"):
        history.iter_history_records(
            db_session,
            str(version.id),
            version.membro,
            cursor=page["next_cursor"],
            limit=1,
            key_filter={"id": "other"},
        )

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": "later", "value": "later"}])
        _finalize(writer)
    db_session.commit()
    version_page = history.list_history_versions(
        db_session,
        file_id="dfp:2025:dfp_2025.zip",
        limit=1,
    )
    assert version_page["next_cursor"] is not None
    with pytest.raises(ValueError, match="cursor_historico_contexto_incompativel"):
        history.list_history_versions(
            db_session,
            file_id="dfp:2025:another.zip",
            cursor=version_page["next_cursor"],
            limit=1,
        )


def test_first_history_page_reads_only_leading_partition_and_returns_cursor(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class TrackingStore(LocalVersionedArtifactStore):
        def __init__(self, root: Path) -> None:
            super().__init__(root)
            self.verified_keys: list[str] = []

        def verify(self, key: str, expected_sha256: str, expected_size: int | None = None) -> bool:
            self.verified_keys.append(key)
            return super().verify(key, expected_sha256, expected_size)

    store = TrackingStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    key: Callable[[dict[str, Any]], dict[str, Any]] = _key_by_id
    ids_by_prefix: dict[str, list[str]] = {}
    for index in range(100_000):
        value = f"first-page-{index}"
        prefix = hashlib.sha256(history._canonical_json({"id": value}).encode()).hexdigest()[:2]
        ids_by_prefix.setdefault(prefix, []).append(value)
        if len(ids_by_prefix) >= 64 and len(ids_by_prefix[min(ids_by_prefix)]) >= 2:
            break
    assert len(ids_by_prefix) >= 64
    first_prefix = min(ids_by_prefix)
    assert len(ids_by_prefix[first_prefix]) >= 2
    selected_ids = ids_by_prefix[first_prefix][:2] + [
        ids_by_prefix[prefix][0] for prefix in sorted(ids_by_prefix) if prefix != first_prefix
    ][:63]

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": value, "value": value} for value in selected_ids])
        version = _finalize(writer)
    db_session.commit()
    assert version is not None
    with store.open_stream(version.manifest_key) as stream:
        manifest = json.load(stream)
    partitions = manifest["partitions"]
    assert len(partitions) >= 64
    leading_partition_keys = {
        layer["key"] for layer in partitions[first_prefix]["layers"]
    }

    store.verified_keys.clear()
    page = history.iter_history_records(db_session, str(version.id), version.membro, limit=1)

    assert len(page["items"]) == 1
    assert page["total"] == version.row_count == len(selected_ids)
    assert page["next_cursor"] is not None
    assert set(store.verified_keys) == {version.manifest_key, *leading_partition_keys}
    assert not any(
        layer["key"] in store.verified_keys
        for prefix, partition in partitions.items()
        if prefix != first_prefix
        for layer in partition["layers"]
    )

    next_page = history.iter_history_records(
        db_session,
        str(version.id),
        version.membro,
        cursor=page["next_cursor"],
        limit=1,
    )
    assert len(next_page["items"]) == 1
    assert next_page["items"][0]["identity_hash"] != page["items"][0]["identity_hash"]


def test_history_noop_when_source_is_not_enabled(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        history,
        "get_settings",
        lambda: SimpleNamespace(ingestion_history_enabled_source_set=frozenset()),
    )
    monkeypatch.setattr(history, "_artifact_store", lambda: pytest.fail("disabled_history_must_not_open_store"))
    monkeypatch.setattr(
        tempfile,
        "NamedTemporaryFile",
        lambda **_kwargs: pytest.fail("disabled_history_must_not_create_staging_file"),
    )
    run = _run(db_session)

    with history.HistoryWriter(
        db_session,
        run=run,
        member_name="member.csv",
        row_kind="raw_csv",
        source_sha256="a" * 64,
        contract_version="raw-csv-v1",
    ) as writer:
        assert writer.write_rows([{"value": 1}]) == 0
        assert writer.finalize() is None
    assert history.record_history_package(
        db_session,
        run=run,
        logical_file="dfp_2025.zip",
        source_sha256="a" * 64,
        members=(),
        complete=True,
    ) is None
    assert history.record_raw_csv_history(
        db_session,
        run=run,
        member_name="member.csv",
        payload=b"value\n1\n",
        source_sha256="a" * 64,
    ) is None
    assert db_session.query(IngestionHistoryHead).count() == 0


def test_history_s3_configuration_does_not_fall_back_to_radar_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    boto3_module = ModuleType("boto3")
    boto3_module.client = lambda _service, **kwargs: captured.update(kwargs) or object()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "boto3", boto3_module)
    monkeypatch.setattr(
        history,
        "get_settings",
        lambda: SimpleNamespace(
            ingestion_history_storage_backend="s3",
            ingestion_history_s3_bucket="history-bucket",
            ingestion_history_s3_endpoint_url="",
            ingestion_history_s3_region="",
            ingestion_history_s3_access_key_id="",
            ingestion_history_s3_secret_access_key="",
            ingestion_history_storage_prefix="versions",
            radar_cvm_r2_bucket="radar-bucket",
            radar_cvm_r2_endpoint_url="https://radar.invalid",
            radar_cvm_r2_region="radar-region",
            radar_cvm_r2_access_key_id="radar-key",
            radar_cvm_r2_secret_access_key="radar-secret",
        ),
    )

    store = history._artifact_store()

    assert isinstance(store, S3VersionedArtifactStore)
    assert captured == {
        "endpoint_url": None,
        "region_name": None,
        "aws_access_key_id": None,
        "aws_secret_access_key": None,
    }


def test_package_inventory_separates_observed_and_complete_heads(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    run = _run(db_session)
    raw_version = history.record_history_rows(
        db_session,
        run=run,
        member_name="cvm.csv",
        row_kind="raw_csv",
        rows=[{"value": "raw"}],
        source_sha256="a" * 64,
        contract_version="raw-csv-v1",
        logical_file="annual.zip",
    )
    normalized_version = history.record_history_rows(
        db_session,
        run=run,
        member_name="cvm.csv",
        row_kind="unmapped-normalized",
        rows=[{"value": "normalized"}],
        source_sha256="a" * 64,
        logical_file="annual.zip",
    )
    assert raw_version is not None and normalized_version is not None
    assert not history.history_package_matches_source(
        db_session,
        tipo_fonte="dfp",
        ano=2025,
        logical_file="annual.zip",
        source_sha256="a" * 64,
    )

    complete_package = history.record_history_package(
        db_session,
        run=run,
        logical_file="annual.zip",
        source_sha256="a" * 64,
        members=(
            history.HistoryPackageMemberInput(
                member_name="cvm.csv",
                sha256="b" * 64,
                size_bytes=100,
                header=["value"],
                status="captured",
                coverage_status="complete",
                history_version_ids=(raw_version.id, normalized_version.id),
            ),
            history.HistoryPackageMemberInput(
                member_name="unknown.bin",
                sha256="c" * 64,
                size_bytes=40,
                header=None,
                status="non_tabular",
                coverage_status="complete",
            ),
            history.HistoryPackageMemberInput(
                member_name="stable.txt",
                sha256="1" * 64,
                size_bytes=5,
                header=None,
                status="non_tabular",
                coverage_status="complete",
            ),
        ),
        complete=True,
    )
    db_session.commit()
    assert complete_package is not None
    assert history.history_package_matches_source(
        db_session,
        tipo_fonte="dfp",
        ano=2025,
        logical_file="annual.zip",
        source_sha256="a" * 64,
    )
    package_members = history.list_history_package_members(db_session, complete_package.id)
    assert package_members[0]["member_name"] == "cvm.csv"
    assert set(package_members[0]["history_version_ids"]) == {str(raw_version.id), str(normalized_version.id)}

    changed_package = history.record_history_package(
        db_session,
        run=_run(db_session),
        logical_file="annual.zip",
        source_sha256="e" * 64,
        members=(
            history.HistoryPackageMemberInput(
                member_name="cvm.csv",
                sha256="e" * 64,
                size_bytes=120,
                header=["value", "new_column"],
                status="captured",
                coverage_status="complete",
            ),
            history.HistoryPackageMemberInput(
                member_name="new.bin",
                sha256="f" * 64,
                size_bytes=20,
                header=None,
                status="non_tabular",
                coverage_status="complete",
            ),
            history.HistoryPackageMemberInput(
                member_name="stable.txt",
                sha256="1" * 64,
                size_bytes=5,
                header=None,
                status="non_tabular",
                coverage_status="complete",
            ),
        ),
        complete=True,
    )
    db_session.commit()
    assert changed_package is not None
    assert changed_package.added_member_count == 1
    assert changed_package.removed_member_count == 1
    assert changed_package.updated_member_count == 1
    assert changed_package.unchanged_member_count == 1

    partial_package = history.record_history_package(
        db_session,
        run=_run(db_session),
        logical_file="annual.zip",
        source_sha256="d" * 64,
        members=(
            history.HistoryPackageMemberInput(
                member_name="cvm.csv",
                sha256="d" * 64,
                size_bytes=10,
                header=["value"],
                status="partial",
                coverage_status="partial",
            ),
        ),
        complete=False,
        coverage_message="truncated",
    )
    db_session.commit()
    assert partial_package is not None
    current = history.get_current_history_package(
        db_session, tipo_fonte="dfp", ano=2025, logical_file="annual.zip"
    )
    observed = history.get_observed_history_package(
        db_session, tipo_fonte="dfp", ano=2025, logical_file="annual.zip"
    )
    assert current is not None and current.id == changed_package.id
    assert observed is not None and observed.id == partial_package.id
    assert not history.history_package_matches_source(
        db_session,
        tipo_fonte="dfp",
        ano=2025,
        logical_file="annual.zip",
        source_sha256="d" * 64,
    )


def test_hybrid_natural_key_and_content_fallback_share_a_stable_snapshot_strategy(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.services.ingestion.ipe import _ipe_history_key

    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    run = IngestionRun(tipo_fonte="ipe", ano=2025, status="sucesso", phase="complete")
    db_session.add(run)
    db_session.flush()
    values: list[dict[str, Any]] = [
        {"protocolo_entrega": "P-1", "tipo": "IPE", "versao": 1, "subject": "one"},
        {"protocolo_entrega": None, "tipo": "IPE", "versao": 1, "subject": "fallback"},
        {"protocolo_entrega": None, "tipo": "IPE", "versao": 1, "subject": "fallback"},
    ]

    with history.HistoryWriter(
        db_session,
        run=run,
        member_name="ipe_cia_aberta_2025.csv",
        row_kind="ipe_documento",
        source_sha256="e" * 64,
        contract_version="ipe-normalized-v2",
        natural_key_fn=_ipe_history_key,
    ) as writer:
        writer.write_rows(values)
        version = _finalize(writer)
    db_session.commit()
    assert version is not None
    assert version.identity_strategy == "natural_key_or_content_hash_multiset"

    rows = list(history.iter_history_records(db_session, str(version.id), version.membro, limit=10)["items"])
    assert len(rows) == 3
    natural_row = next(row for row in rows if row["natural_key"].get("protocolo_entrega") == "P-1")
    fallback_rows = [row for row in rows if "content_hash" in row["natural_key"]]
    assert len(fallback_rows) == 2
    assert len({row["identity_hash"] for row in fallback_rows}) == 1
    assert fallback_rows[0]["identity_hash"] != natural_row["identity_hash"]

    fallback_content_hash = hashlib.sha256(history._canonical_json(values[1]).encode()).hexdigest()
    by_content = history.iter_history_records(
        db_session,
        str(version.id),
        version.membro,
        key_filter={"content_hash": fallback_content_hash},
        limit=10,
    )
    assert len(by_content["items"]) == 2


def test_partial_package_retry_can_publish_complete_version_for_same_run(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    run = _run(db_session)
    partial_members = (
        history.HistoryPackageMemberInput(
            member_name="data.csv",
            sha256=None,
            size_bytes=None,
            header=None,
            status="failed",
            coverage_status="partial",
        ),
    )
    partial = history.record_history_package(
        db_session,
        run=run,
        logical_file="annual.zip",
        source_sha256="a" * 64,
        members=partial_members,
        complete=False,
        coverage_message="temporary extraction failure",
    )
    db_session.commit()
    assert partial is not None

    complete_members = (
        history.HistoryPackageMemberInput(
            member_name="data.csv",
            sha256="b" * 64,
            size_bytes=20,
            header=["id", "value"],
            status="captured",
            coverage_status="complete",
        ),
    )
    complete = history.record_history_package(
        db_session,
        run=run,
        logical_file="annual.zip",
        source_sha256="a" * 64,
        members=complete_members,
        complete=True,
    )
    db_session.commit()
    assert complete is not None and complete.id != partial.id
    assert complete.coverage_status == "complete"
    assert history.get_current_history_package(
        db_session, tipo_fonte="dfp", ano=2025, logical_file="annual.zip"
    ) == complete

    replay = history.record_history_package(
        db_session,
        run=run,
        logical_file="annual.zip",
        source_sha256="a" * 64,
        members=complete_members,
        complete=True,
    )
    assert replay is not None and replay.id == complete.id


def test_package_observation_bootstraps_from_complete_head_after_rollout(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    first_run = _run(db_session)
    current = history.record_history_package(
        db_session,
        run=first_run,
        logical_file="annual.zip",
        source_sha256="a" * 64,
        members=(),
        complete=True,
    )
    assert current is not None
    db_session.commit()

    db_session.query(IngestionHistoryPackageObservation).delete(synchronize_session=False)
    db_session.commit()
    older_run = _run(db_session)
    older_run.started_at = datetime(2020, 1, 1)
    partial = history.record_history_package(
        db_session,
        run=older_run,
        logical_file="annual.zip",
        source_sha256="b" * 64,
        members=(),
        complete=False,
    )
    assert partial is not None
    db_session.commit()

    observed = history.get_observed_history_package(
        db_session,
        tipo_fonte="dfp",
        ano=2025,
        logical_file="annual.zip",
    )
    assert observed is not None and observed.id == current.id
