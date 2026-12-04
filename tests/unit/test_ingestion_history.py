from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.models.ingestion import IngestionHistoryHead, IngestionRun
from app.services.ingestion import history
from app.services.ingestion.versioned_artifact_store import LocalVersionedArtifactStore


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
) -> history.HistoryWriter:
    return history.HistoryWriter(
        db_session,
        run=run,
        member_name="dfp_cia_aberta_2025.csv",
        row_kind="demo",
        source_sha256="a" * 64,
        contract_version=contract_version,
        logical_file="dfp_2025.zip",
        natural_key_fn=key,
    )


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
        base = writer.finalize()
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
        current = writer.finalize()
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


def test_history_change_pages_are_bounded_and_continue_after_cursor(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    key: Callable[[dict[str, Any]], dict[str, Any]] = _key_by_id

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": str(index), "value": 0} for index in range(4)])
        base = writer.finalize()
    db_session.commit()

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": str(index), "value": 1} for index in range(4)])
        current = writer.finalize()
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


def test_partial_history_does_not_advance_comparable_head(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)

    with _writer(db_session, _run(db_session)) as writer:
        writer.write_rows([{"value": "first"}])
        complete = writer.finalize()
    db_session.commit()

    with _writer(db_session, _run(db_session)) as writer:
        writer.write_rows([{"value": "partial"}])
        partial = writer.finalize(complete=False, coverage_message="rejected rows")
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


def test_contract_change_starts_a_new_comparison_base(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)

    with _writer(db_session, _run(db_session), contract_version="record-v1") as writer:
        writer.write_rows([{"value": "old"}])
        previous = writer.finalize()
    db_session.commit()

    with _writer(db_session, _run(db_session), contract_version="record-v2") as writer:
        writer.write_rows([{"value": "new"}])
        current = writer.finalize()
    db_session.commit()

    assert current.is_base_snapshot is True
    assert current.parent_version_id == previous.id  # lineage is kept separately from comparability
    manifest = history.get_history_version(db_session, str(current.id))
    assert manifest is not None
    assert manifest["parent_version_id"] == str(previous.id)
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
    current = history.record_raw_csv_history(
        db_session,
        run=_run(db_session),
        member_name="sample.csv",
        payload=after_payload,
        source_sha256="c" * 64,
        logical_file="sample.zip",
    )
    db_session.commit()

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
        first = writer.finalize()
    db_session.commit()

    with _writer(db_session, _run(db_session)) as writer:
        empty = writer.finalize()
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
        base = writer.finalize()
    db_session.commit()

    with _writer(db_session, _run(db_session), key=key) as writer:
        writer.write_rows([{"id": "value", "amount": Decimal("100.0")}])
        current = writer.finalize()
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
