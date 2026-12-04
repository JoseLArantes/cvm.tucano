from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models.ingestion import (
    IngestionFile,
    IngestionFileMember,
    IngestionHistoryPackageVersion,
    IngestionRun,
)
from app.models.ingestion_queue import IngestionQueueBatch, IngestionQueueItem
from app.models.sincronizacao import ExecucaoSincronizacao
from app.services.ingestion import history
from app.services.ingestion.replay import _schedule_parent_zip_finalizer_if_ready
from app.services.ingestion.staging import create_run
from app.services.ingestion.versioned_artifact_store import LocalVersionedArtifactStore
from app.worker import tasks as worker_tasks


@dataclass(frozen=True)
class _PackageDataset:
    member_name: str
    obrigatorio: bool

    def render_member_name(self, *, ano: int | None) -> str:
        return self.member_name


def _executions(db: Session, *, child_status: str) -> ExecucaoSincronizacao:
    parent = ExecucaoSincronizacao(
        tipo_execucao="arquivo_zip",
        tipo_fonte="fca",
        ano=2025,
        arquivo="fca_cia_aberta_2025.zip",
        url="https://cvm.test/fca.zip",
        status="falha",
    )
    db.add(parent)
    db.flush()
    db.add(
        ExecucaoSincronizacao(
            parent_execucao_id=parent.id,
            tipo_execucao="arquivo_membro",
            tipo_fonte="fca",
            ano=2025,
            arquivo="cad_fca.csv",
            url="https://cvm.test/fca.zip",
            status=child_status,
        )
    )
    db.flush()
    return parent


def test_member_replay_queues_parent_finalizer_after_all_children_are_terminal(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = _executions(db_session, child_status="sucesso")
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "app.worker.tasks._capturar_na_fila",
        lambda _task_self, **kwargs: captured.append(kwargs),
    )

    queued = _schedule_parent_zip_finalizer_if_ready(
        db_session,
        parent_execucao_id=parent.id,
    )

    assert queued is True
    assert len(captured) == 1
    assert captured[0]["task_name"] == "app.worker.tasks.finalizar_sincronizacao_zip_task"
    assert captured[0]["task_args"] == [str(parent.id)]
    assert captured[0]["execution_id"] == str(parent.id)
    assert captured[0]["kind"] == "continuation"
    assert captured[0]["task_id_override"]


def test_repeated_member_replay_keeps_one_parent_finalizer_queue_item(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = _executions(db_session, child_status="falha")
    db_session.commit()
    session_factory = sessionmaker(
        bind=db_session.get_bind(),
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(worker_tasks, "SessionLocal", session_factory)
    monkeypatch.setattr(worker_tasks.despachar_fila_ingestao_task, "delay", lambda: None)

    first = _schedule_parent_zip_finalizer_if_ready(db_session, parent_execucao_id=parent.id)
    second = _schedule_parent_zip_finalizer_if_ready(db_session, parent_execucao_id=parent.id)

    items = db_session.scalars(
        select(IngestionQueueItem).where(
            IngestionQueueItem.execucao_sincronizacao_id == parent.id
        )
    ).all()
    assert first is True
    assert second is True
    assert len(items) == 1
    assert items[0].kind == "continuation"
    assert items[0].task_name == "app.worker.tasks.finalizar_sincronizacao_zip_task"


def test_cancelled_parent_never_queues_zip_finalizer(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = _executions(db_session, child_status="sucesso")
    parent.status = "cancelada"
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "app.worker.tasks._capturar_na_fila",
        lambda _task_self, **kwargs: captured.append(kwargs),
    )

    queued = _schedule_parent_zip_finalizer_if_ready(db_session, parent_execucao_id=parent.id)

    assert queued is False
    assert captured == []
    assert db_session.scalars(
        select(IngestionQueueItem).where(
            IngestionQueueItem.execucao_sincronizacao_id == parent.id
        )
    ).all() == []


def test_out_of_order_complete_package_replay_does_not_regress_current_head(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(get_settings(), "ingestion_history_enabled_sources", "fca")
    monkeypatch.setattr(history, "_artifact_store", lambda: LocalVersionedArtifactStore(tmp_path / "history"))
    older_run = IngestionRun(
        tipo_fonte="fca",
        ano=2025,
        status="sucesso",
        phase="complete",
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    newer_run = IngestionRun(
        tipo_fonte="fca",
        ano=2025,
        status="sucesso",
        phase="complete",
        started_at=datetime(2026, 1, 2, tzinfo=UTC),
    )
    db_session.add_all([older_run, newer_run])
    db_session.flush()
    older_members = (
        history.HistoryPackageMemberInput(
            member_name="data.csv",
            sha256="a" * 64,
            size_bytes=10,
            header=["id"],
            status="captured",
            coverage_status="complete",
        ),
    )
    newer_members = (
        history.HistoryPackageMemberInput(
            member_name="data.csv",
            sha256="b" * 64,
            size_bytes=10,
            header=["id"],
            status="captured",
            coverage_status="complete",
        ),
    )

    newer = history.record_history_package(
        db_session,
        run=newer_run,
        logical_file="fca_cia_aberta_2025.zip",
        source_sha256="c" * 64,
        members=newer_members,
        complete=True,
    )
    assert newer is not None
    db_session.commit()

    older = history.record_history_package(
        db_session,
        run=older_run,
        logical_file="fca_cia_aberta_2025.zip",
        source_sha256="d" * 64,
        members=older_members,
        complete=True,
    )
    assert older is not None
    db_session.commit()

    assert older.parent_version_id is None
    assert history.get_current_history_package(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        logical_file="fca_cia_aberta_2025.zip",
    ) == newer
    assert history.get_observed_history_package(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        logical_file="fca_cia_aberta_2025.zip",
    ) == newer


@pytest.mark.parametrize(
    ("expected", "actual", "error"),
    [
        (None, "a" * 64, "member_sha256_missing_for_prepared_acquisition"),
        ("a" * 64, "b" * 64, "member_sha256_mismatch_with_prepared_acquisition"),
    ],
)
def test_replay_rejects_missing_or_changed_prepared_member_checksum(
    expected: str | None,
    actual: str,
    error: str,
) -> None:
    with pytest.raises(ValueError, match=error):
        worker_tasks._verify_prepared_checksum(artifact="member", expected=expected, actual=actual)


def test_zip_finalizer_retry_after_ack_failure_publishes_partial_then_complete_package_once(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "ingestion_history_enabled_sources", "fca")
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    archive_store = LocalVersionedArtifactStore(tmp_path / "history")
    monkeypatch.setattr(history, "_artifact_store", lambda: archive_store)
    datasets = [
        _PackageDataset(member_name="required.csv", obrigatorio=True),
        _PackageDataset(member_name="optional.csv", obrigatorio=False),
    ]
    monkeypatch.setattr(
        "app.services.ingestion.source_registry.listar_datasets",
        lambda _source: datasets,
    )

    parent = ExecucaoSincronizacao(
        tipo_execucao="arquivo_zip",
        tipo_fonte="fca",
        ano=2025,
        arquivo="fca_cia_aberta_2025.zip",
        url="https://cvm.test/fca.zip",
        hash_arquivo=hashlib.sha256(b"zip bytes").hexdigest(),
        status="em_execucao",
        iniciada_em=datetime.now(UTC),
    )
    db_session.add(parent)
    db_session.flush()
    parent_run = create_run(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        execucao_sincronizacao_id=parent.id,
        status="em_execucao",
        phase="stage",
    )
    ingestion_file = IngestionFile(
        ingestion_run_id=parent_run.id,
        source_url=parent.url,
        source_filename=parent.arquivo,
        content_sha256=parent.hash_arquivo,
        content_length_bytes=10,
        is_zip=True,
    )
    db_session.add(ingestion_file)
    db_session.commit()

    session_factory = sessionmaker(
        bind=db_session.get_bind(),
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr("app.db.session.SessionLocal", session_factory)
    monkeypatch.setattr(worker_tasks, "_iniciar_reserva", lambda _item, _token: True)
    monkeypatch.setattr(worker_tasks, "_liberar_reserva", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(worker_tasks.despachar_fila_ingestao_task, "delay", lambda: None)
    monkeypatch.setattr(worker_tasks._settings, "storage_dir", str(tmp_path))

    acknowledgements = 0

    def _acknowledge_finalizer(_item: str, _token: str) -> None:
        nonlocal acknowledgements
        acknowledgements += 1
        if acknowledgements == 1:
            raise RuntimeError("simulated_ack_failure_after_commit")

    monkeypatch.setattr(worker_tasks, "_concluir_reserva", _acknowledge_finalizer)

    with pytest.raises(RuntimeError, match="simulated_ack_failure_after_commit"):
        worker_tasks.finalizar_sincronizacao_zip_task.run(
            str(parent.id),
            _queue_item_id="queue-first",
            _queue_reservation_token="token-first",
        )

    db_session.expire_all()
    partial_versions = db_session.scalars(
        select(IngestionHistoryPackageVersion).where(
            IngestionHistoryPackageVersion.ingestion_run_id == parent_run.id
        )
    ).all()
    assert len(partial_versions) == 1
    assert partial_versions[0].coverage_status == "partial"
    assert history.get_current_history_package(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        logical_file=parent.arquivo,
    ) is None
    partial_members = history.list_history_package_members(db_session, partial_versions[0].id)
    assert {member["member_name"]: member["coverage_status"] for member in partial_members} == {
        "required.csv": "partial",
        "optional.csv": "not_present",
    }

    member_payload = b"id;value\n1;first\n"
    member_sha = hashlib.sha256(member_payload).hexdigest()
    child = ExecucaoSincronizacao(
        parent_execucao_id=parent.id,
        tipo_execucao="arquivo_membro",
        tipo_fonte="fca",
        ano=2025,
        arquivo="required.csv",
        url=parent.url,
        hash_arquivo=member_sha,
        status="sucesso",
        iniciada_em=datetime.now(UTC),
        finalizada_em=datetime.now(UTC),
    )
    db_session.add(child)
    db_session.flush()
    child_run = create_run(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        execucao_sincronizacao_id=child.id,
        status="sucesso",
        phase="complete",
    )
    child_run.finished_at = datetime.now(UTC)
    db_session.add(
        IngestionFileMember(
            ingestion_file_id=ingestion_file.id,
            member_name="required.csv",
            member_sha256=member_sha,
            member_size_bytes=len(member_payload),
            encoding="utf-8",
            delimiter=";",
            header=["id", "value"],
            row_count=1,
            schema_status="ok",
        )
    )
    version = history.record_history_rows(
        db_session,
        run=child_run,
        member_name="required.csv",
        row_kind="raw_csv",
        rows=[
            {"record_type": "header", "fields": ["id", "value"]},
            {"record_type": "row", "fields": {"id": "1", "value": "first"}},
        ],
        source_sha256=member_sha,
        contract_version="raw-csv-v1",
        logical_file=parent.arquivo,
    )
    assert version is not None
    db_session.commit()

    second_result = worker_tasks.finalizar_sincronizacao_zip_task.run(
        str(parent.id),
        _queue_item_id="queue-second",
        _queue_reservation_token="token-second",
    )
    assert second_result["status"] == "sucesso"

    complete = history.get_current_history_package(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        logical_file=parent.arquivo,
    )
    assert complete is not None
    assert complete.coverage_status == "complete"
    complete_members = history.list_history_package_members(db_session, complete.id)
    assert {member["member_name"]: member["coverage_status"] for member in complete_members} == {
        "required.csv": "complete",
        "optional.csv": "not_present",
    }

    repeated_result = worker_tasks.finalizar_sincronizacao_zip_task.run(
        str(parent.id),
        _queue_item_id="queue-third",
        _queue_reservation_token="token-third",
    )
    assert repeated_result["status"] == "sucesso"
    db_session.expire_all()
    published_versions = db_session.scalars(
        select(IngestionHistoryPackageVersion).where(
            IngestionHistoryPackageVersion.ingestion_run_id == parent_run.id
        )
    ).all()
    assert len(published_versions) == 2
    current_after_replay = history.get_current_history_package(
        db_session,
        tipo_fonte="fca",
        ano=2025,
        logical_file=parent.arquivo,
    )
    assert current_after_replay is not None
    assert current_after_replay.id == complete.id


def test_member_replay_does_not_finalize_while_another_child_is_active(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = _executions(db_session, child_status="aguardando_ingestao")
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "app.worker.tasks._capturar_na_fila",
        lambda _task_self, **kwargs: captured.append(kwargs),
    )

    queued = _schedule_parent_zip_finalizer_if_ready(
        db_session,
        parent_execucao_id=parent.id,
    )

    assert queued is False
    assert captured == []


def test_member_replay_does_not_override_manual_queue_pause(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = _executions(db_session, child_status="sucesso")
    batch = IngestionQueueBatch(source="replay_test", status="queued")
    db_session.add(batch)
    db_session.flush()
    db_session.add(
        IngestionQueueItem(
            execucao_sincronizacao_id=parent.id,
            batch_id=batch.id,
            sequence=0,
            kind="continuation",
            task_name="app.worker.tasks.finalizar_sincronizacao_zip_task",
            task_id="paused-finalizer",
            task_args=[str(parent.id)],
            task_kwargs={},
            status="waiting_manual",
        )
    )
    db_session.flush()
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "app.worker.tasks._capturar_na_fila",
        lambda _task_self, **kwargs: captured.append(kwargs),
    )

    queued = _schedule_parent_zip_finalizer_if_ready(
        db_session,
        parent_execucao_id=parent.id,
    )

    assert queued is False
    assert captured == []
