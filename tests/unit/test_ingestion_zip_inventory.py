from __future__ import annotations

import hashlib
import stat
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.ingestion import IngestionFile, IngestionFileMember, IngestionRow, IngestionRun
from app.models.sincronizacao import ExecucaoSincronizacao
from app.services.ingestion import history
from app.services.ingestion.versioned_artifact_store import LocalVersionedArtifactStore
from app.worker.tasks import (
    _build_zip_history_package_inputs,
    _capture_generic_tabular_member_history,
    _inspect_zip_inventory,
    _member_has_complete_history_for_hash,
    _record_reused_zip_package_observation,
    _verify_prepared_checksum,
)


def _write_zip(path: Path, entries: list[tuple[str | zipfile.ZipInfo, bytes]]) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, payload in entries:
            archive.writestr(name, payload)


def test_zip_inventory_hashes_all_file_entries_and_detects_text_tables(tmp_path: Path) -> None:
    csv_payload = b"codigo;nome\n1;Companhia\n"
    txt_payload = b"codigo|nome\nBR1|Companhia\n"
    binary_payload = b"\x89PNG\x00\xff"
    archive_path = tmp_path / "sample.zip"
    _write_zip(
        archive_path,
        [
            ("docs/", b""),
            ("docs/sample.csv", csv_payload),
            ("referencias.txt", txt_payload),
            ("imagem.png", binary_payload),
        ],
    )

    inventory = _inspect_zip_inventory(str(archive_path))

    assert [item.member_name for item in inventory] == [
        "docs/sample.csv",
        "referencias.txt",
        "imagem.png",
    ]
    csv_entry, txt_entry, binary_entry = inventory
    assert csv_entry.sha256 == hashlib.sha256(csv_payload).hexdigest()
    assert csv_entry.size_bytes == len(csv_payload)
    assert csv_entry.header == ["codigo", "nome"]
    assert csv_entry.tabular is True
    assert txt_entry.header == ["codigo", "nome"]
    assert txt_entry.delimiter == "|"
    assert txt_entry.tabular is True
    assert binary_entry.header is None
    assert binary_entry.tabular is False
    assert binary_entry.sha256 == hashlib.sha256(binary_payload).hexdigest()
    # Non-ingested binary attachments are inventoried by identity and size only.
    assert binary_entry.size_bytes == len(binary_payload)


@pytest.mark.parametrize("member_name", ["../outside.csv", "/absolute.csv", "folder\\outside.csv"])
def test_zip_inventory_rejects_unsafe_member_paths(tmp_path: Path, member_name: str) -> None:
    archive_path = tmp_path / "unsafe.zip"
    _write_zip(archive_path, [(member_name, b"a;b\n1;2\n")])

    with pytest.raises(ValueError, match="zip_member_path_invalid"):
        _inspect_zip_inventory(str(archive_path))


def test_zip_inventory_rejects_duplicate_member_names(tmp_path: Path) -> None:
    archive_path = tmp_path / "duplicate.zip"
    _write_zip(
        archive_path,
        [("same.csv", b"a;b\n1;2\n"), ("same.csv", b"a;b\n3;4\n")],
    )

    with pytest.raises(ValueError, match="zip_member_duplicate_name:same.csv"):
        _inspect_zip_inventory(str(archive_path))


def test_zip_inventory_rejects_symlink_entries(tmp_path: Path) -> None:
    symlink = zipfile.ZipInfo("link.csv")
    symlink.create_system = 3
    symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
    archive_path = tmp_path / "symlink.zip"
    _write_zip(archive_path, [(symlink, b"target.csv")])

    with pytest.raises(ValueError, match="zip_member_symlink_not_allowed"):
        _inspect_zip_inventory(str(archive_path))


def test_zip_inventory_rejects_corrupt_member_checksum(tmp_path: Path) -> None:
    archive_path = tmp_path / "corrupt.zip"
    _write_zip(archive_path, [("sample.csv", b"a;b\n1;2\n")])
    corrupted = bytearray(archive_path.read_bytes())
    local_header_offset = corrupted.index(b"PK\x03\x04")
    name_length = int.from_bytes(corrupted[local_header_offset + 26 : local_header_offset + 28], "little")
    extra_length = int.from_bytes(corrupted[local_header_offset + 28 : local_header_offset + 30], "little")
    payload_offset = local_header_offset + 30 + name_length + extra_length
    corrupted[payload_offset] ^= 0x01
    archive_path.write_bytes(corrupted)

    with pytest.raises(ValueError, match="zip_archive_invalid_or_corrupt"):
        _inspect_zip_inventory(str(archive_path))


def test_prepared_artifact_checksums_are_required_and_exact() -> None:
    _verify_prepared_checksum(artifact="parent_zip", expected="sha-a", actual="sha-a")

    with pytest.raises(ValueError, match="parent_zip_sha256_mismatch_with_prepared_acquisition"):
        _verify_prepared_checksum(artifact="parent_zip", expected="sha-a", actual="sha-b")
    with pytest.raises(ValueError, match="parent_zip_sha256_missing_for_prepared_acquisition"):
        _verify_prepared_checksum(artifact="parent_zip", expected=None, actual="sha-a")


def test_zip_inventory_invalid_archive_is_not_returned_as_empty(tmp_path: Path) -> None:
    archive_path = tmp_path / "not-a-zip.zip"
    archive_path.write_bytes(b"invalid zip bytes")

    with pytest.raises(ValueError, match="zip_archive_invalid_or_corrupt"):
        _inspect_zip_inventory(str(archive_path))


def test_generic_tabular_history_streams_values_without_domain_staging(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    run = IngestionRun(tipo_fonte="fca", ano=2025, status="em_execucao", phase="stage")
    db_session.add(run)
    db_session.flush()
    archive_store = LocalVersionedArtifactStore(tmp_path / "history-artifacts")
    monkeypatch.setattr(history, "_artifact_store", lambda: archive_store)
    member_path = tmp_path / "unmapped.txt"
    member_path.write_text("codigo|nome\n1|Companhia\n", encoding="utf-8")

    version = _capture_generic_tabular_member_history(
        db_session,
        run=run,
        member_name="unmapped.txt",
        file_path=str(member_path),
        source_sha256=hashlib.sha256(member_path.read_bytes()).hexdigest(),
        logical_file="fca_cia_aberta_2025.zip",
        encoding="utf-8",
        delimiter="|",
    )

    assert version.coverage_status == "complete"
    assert version.row_count == 2
    assert version.identity_strategy == "content_hash_multiset"
    assert db_session.scalar(select(func.count()).select_from(IngestionRow)) == 0


def test_zip_package_inventory_links_every_row_kind_version_for_reused_bytes(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "package-history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    archive_sha = "a" * 64
    member_sha = "b" * 64
    parent_execution = ExecucaoSincronizacao(
        tipo_execucao="arquivo_zip",
        tipo_fonte="fca",
        ano=2025,
        arquivo="fca_cia_aberta_2025.zip",
        url="https://cvm.test/fca.zip",
        hash_arquivo=archive_sha,
        status="sucesso",
    )
    child_execution = ExecucaoSincronizacao(
        parent_execucao_id=parent_execution.id,
        tipo_execucao="arquivo_membro",
        tipo_fonte="fca",
        ano=2025,
        arquivo="extra.csv",
        url="https://cvm.test/fca.zip",
        hash_arquivo=member_sha,
        status="skipped",
    )
    db_session.add_all([parent_execution, child_execution])
    db_session.flush()
    parent_run = IngestionRun(
        execucao_sincronizacao_id=parent_execution.id,
        tipo_fonte="fca",
        ano=2025,
        status="sucesso",
        phase="complete",
    )
    child_run = IngestionRun(
        execucao_sincronizacao_id=child_execution.id,
        tipo_fonte="fca",
        ano=2025,
        status="skipped",
        phase="complete",
        quality_summary={"skip_reason": "member_sha256_reused"},
    )
    db_session.add_all([parent_run, child_run])
    db_session.flush()
    ingestion_file = IngestionFile(
        ingestion_run_id=parent_run.id,
        source_url="https://cvm.test/fca.zip",
        source_filename="fca_cia_aberta_2025.zip",
        content_sha256=archive_sha,
        content_length_bytes=200,
        is_zip=True,
    )
    db_session.add(ingestion_file)
    db_session.flush()
    db_session.add(
        IngestionFileMember(
            ingestion_file_id=ingestion_file.id,
            member_name="extra.csv",
            member_sha256=member_sha,
            member_size_bytes=20,
            encoding="utf-8",
            delimiter=";",
            header=["id", "value"],
            row_count=1,
            schema_status="ok",
        )
    )
    db_session.flush()

    raw_version = history.record_history_rows(
        db_session,
        run=parent_run,
        member_name="extra.csv",
        row_kind="raw_csv",
        rows=[{"id": "1", "value": "raw"}],
        source_sha256=member_sha,
        contract_version="raw-csv-v1",
    )
    normalized_version = history.record_history_rows(
        db_session,
        run=parent_run,
        member_name="extra.csv",
        row_kind="extra_normalized",
        rows=[{"id": "1", "value": "normalized"}],
        source_sha256=member_sha,
    )
    assert raw_version is not None and normalized_version is not None
    assert _member_has_complete_history_for_hash(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        member_name="extra.csv",
        source_sha256=member_sha,
    ) is True
    assert _member_has_complete_history_for_hash(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        member_name="extra.csv",
        source_sha256="c" * 64,
    ) is False

    package_members, complete, message = _build_zip_history_package_inputs(
        db_session,
        ingestion_file=ingestion_file,
        parent_run=parent_run,
        children=[child_execution],
        child_run_map={child_execution.id: child_run},
        datasets=[],
        parent_status="sucesso",
        ano=2025,
    )

    assert complete is True
    assert message is None
    assert len(package_members) == 1
    assert package_members[0].status == "reused"
    assert package_members[0].coverage_status == "complete"
    assert set(package_members[0].history_version_ids) == {raw_version.id, normalized_version.id}


def test_zip_package_is_partial_when_a_required_member_is_missing(db_session: Session) -> None:
    parent_run = IngestionRun(tipo_fonte="fca", ano=2025, status="sucesso", phase="complete")
    db_session.add(parent_run)
    db_session.flush()
    parent_execution = ExecucaoSincronizacao(
        tipo_execucao="arquivo_zip",
        tipo_fonte="fca",
        ano=2025,
        arquivo="fca_cia_aberta_2025.zip",
        url="https://cvm.test/fca.zip",
        hash_arquivo="a" * 64,
        status="sucesso",
    )
    db_session.add(parent_execution)
    db_session.flush()
    ingestion_file = IngestionFile(
        ingestion_run_id=parent_run.id,
        source_url="https://cvm.test/fca.zip",
        source_filename="fca_cia_aberta_2025.zip",
        content_sha256="a" * 64,
        content_length_bytes=100,
        is_zip=True,
    )
    db_session.add(ingestion_file)
    db_session.flush()

    class RequiredDataset:
        obrigatorio = True

        def render_member_name(self, *, ano: int | None) -> str:
            assert ano == 2025
            return "required.csv"

    package_members, complete, message = _build_zip_history_package_inputs(
        db_session,
        ingestion_file=ingestion_file,
        parent_run=parent_run,
        children=[],
        child_run_map={},
        datasets=[RequiredDataset()],
        parent_status="sucesso",
        ano=2025,
    )

    assert complete is False
    assert message == "missing_required:required.csv"
    assert package_members[0].status == "missing_required"
    assert package_members[0].coverage_status == "partial"


def test_hash_skip_records_new_observation_only_for_exact_complete_package(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    store = LocalVersionedArtifactStore(tmp_path / "observed-package-history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    first_run = IngestionRun(tipo_fonte="fca", ano=2025, status="sucesso", phase="complete")
    db_session.add(first_run)
    db_session.flush()
    package = history.record_history_package(
        db_session,
        run=first_run,
        logical_file="fca_cia_aberta_2025.zip",
        source_sha256="a" * 64,
        members=(
            history.HistoryPackageMemberInput(
                member_name="reference.bin",
                sha256="b" * 64,
                size_bytes=8,
                header=None,
                status="metadata_only",
                coverage_status="metadata_only",
            ),
        ),
        complete=True,
    )
    assert package is not None

    retry_run = IngestionRun(tipo_fonte="fca", ano=2025, status="em_execucao", phase="acquire")
    db_session.add(retry_run)
    db_session.flush()
    assert _record_reused_zip_package_observation(
        db_session,
        run=retry_run,
        tipo_fonte="fca",
        ano=2025,
        logical_file="fca_cia_aberta_2025.zip",
        source_sha256="a" * 64,
    ) is True
    db_session.flush()

    current = history.get_current_history_package(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        logical_file="fca_cia_aberta_2025.zip",
    )
    observed = history.get_observed_history_package(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        logical_file="fca_cia_aberta_2025.zip",
    )
    assert current is not None and current.id != package.id
    assert current.source_sha256 == "a" * 64
    assert observed is not None and observed.ingestion_run_id == retry_run.id

    assert _record_reused_zip_package_observation(
        db_session,
        run=retry_run,
        tipo_fonte="fca",
        ano=2025,
        logical_file="fca_cia_aberta_2025.zip",
        source_sha256="c" * 64,
    ) is False


def test_zip_package_retry_can_advance_partial_capture_to_complete(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(get_settings(), "ingestion_history_enabled_sources", "fca")
    store = LocalVersionedArtifactStore(tmp_path / "partial-retry-history")
    monkeypatch.setattr(history, "_artifact_store", lambda: store)
    archive_sha = "a" * 64
    member_sha = "b" * 64
    run = IngestionRun(tipo_fonte="fca", ano=2025, status="sucesso", phase="complete")
    db_session.add(run)
    db_session.flush()
    ingestion_file = IngestionFile(
        ingestion_run_id=run.id,
        source_url="https://cvm.test/fca.zip",
        source_filename="fca_cia_aberta_2025.zip",
        content_sha256=archive_sha,
        content_length_bytes=100,
        is_zip=True,
    )
    db_session.add(ingestion_file)
    db_session.flush()
    db_session.add(
        IngestionFileMember(
            ingestion_file_id=ingestion_file.id,
            member_name="extra.csv",
            member_sha256=member_sha,
            member_size_bytes=20,
            encoding="utf-8",
            delimiter=";",
            header=["id", "value"],
            row_count=1,
            schema_status="ok",
        )
    )
    db_session.flush()

    partial_members, initially_complete, partial_message = _build_zip_history_package_inputs(
        db_session,
        ingestion_file=ingestion_file,
        parent_run=run,
        children=[],
        child_run_map={},
        datasets=[],
        parent_status="sucesso",
        ano=2025,
    )
    assert initially_complete is False
    partial_package = history.record_history_package(
        db_session,
        run=run,
        logical_file="fca_cia_aberta_2025.zip",
        source_sha256=archive_sha,
        members=partial_members,
        complete=False,
        coverage_message=partial_message,
    )
    assert partial_package is not None

    member_version = history.record_history_rows(
        db_session,
        run=run,
        member_name="extra.csv",
        row_kind="raw_csv",
        rows=[{"id": "1", "value": "captured"}],
        source_sha256=member_sha,
        contract_version="raw-csv-v1",
        logical_file="fca_cia_aberta_2025.zip",
    )
    assert member_version is not None
    complete_members, is_complete, complete_message = _build_zip_history_package_inputs(
        db_session,
        ingestion_file=ingestion_file,
        parent_run=run,
        children=[],
        child_run_map={},
        datasets=[],
        parent_status="sucesso",
        ano=2025,
    )
    assert is_complete is True
    assert complete_message is None
    complete_package = history.record_history_package(
        db_session,
        run=run,
        logical_file="fca_cia_aberta_2025.zip",
        source_sha256=archive_sha,
        members=complete_members,
        complete=True,
    )
    assert complete_package is not None
    assert complete_package.id != partial_package.id
    db_session.flush()
    assert history.history_package_matches_source(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        logical_file="fca_cia_aberta_2025.zip",
        source_sha256=archive_sha,
    ) is True
    assert complete_members[0].history_version_ids == (member_version.id,)
