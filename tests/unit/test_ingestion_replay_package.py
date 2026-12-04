from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.models.ingestion_queue import IngestionQueueBatch, IngestionQueueItem
from app.models.sincronizacao import ExecucaoSincronizacao
from app.services.ingestion.replay import _schedule_parent_zip_finalizer_if_ready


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
