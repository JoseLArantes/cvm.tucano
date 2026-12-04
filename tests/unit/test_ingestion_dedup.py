from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models.sincronizacao import ExecucaoSincronizacao
from app.services.ingestion.dedup import buscar_execucao_hash_existente


def _execution(
    db: Session,
    *,
    source: str,
    year: int,
    digest: str,
    started_at: datetime,
    status: str = "sucesso",
) -> ExecucaoSincronizacao:
    execution = ExecucaoSincronizacao(
        tipo_execucao="arquivo_zip",
        tipo_fonte=source,
        ano=year,
        arquivo=f"{source}_cia_aberta_{year}.zip",
        url=f"https://cvm.test/{source}/{year}.zip",
        hash_arquivo=digest,
        iniciada_em=started_at,
        status=status,
    )
    db.add(execution)
    db.flush()
    return execution


def test_hash_dedup_only_reuses_latest_successful_source_version(db_session: Session) -> None:
    _execution(
        db_session,
        source="itr",
        year=2024,
        digest="sha-a",
        started_at=datetime(2025, 1, 1, tzinfo=UTC),
    )
    _execution(
        db_session,
        source="itr",
        year=2024,
        digest="sha-b",
        started_at=datetime(2025, 2, 1, tzinfo=UTC),
    )
    current_id = uuid4()

    assert buscar_execucao_hash_existente(
        db_session,
        tipo_fonte="itr",
        ano=2024,
        hash_arquivo="sha-a",
        execucao_atual_id=current_id,
    ) is None


def test_hash_dedup_reuses_latest_match_after_a_b_a_reimport(db_session: Session) -> None:
    _execution(
        db_session,
        source="itr",
        year=2024,
        digest="sha-a",
        started_at=datetime(2025, 1, 1, tzinfo=UTC),
    )
    _execution(
        db_session,
        source="itr",
        year=2024,
        digest="sha-b",
        started_at=datetime(2025, 2, 1, tzinfo=UTC),
    )
    restored = _execution(
        db_session,
        source="itr",
        year=2024,
        digest="sha-a",
        started_at=datetime(2025, 3, 1, tzinfo=UTC),
    )

    match = buscar_execucao_hash_existente(
        db_session,
        tipo_fonte="itr",
        ano=2024,
        hash_arquivo="sha-a",
        execucao_atual_id=uuid4(),
    )

    assert match is not None
    assert match.id == restored.id


def test_hash_dedup_is_scoped_by_source_and_year(db_session: Session) -> None:
    _execution(
        db_session,
        source="dfp",
        year=2024,
        digest="same-sha",
        started_at=datetime(2025, 1, 1, tzinfo=UTC),
    )
    current_id = uuid4()

    assert buscar_execucao_hash_existente(
        db_session,
        tipo_fonte="itr",
        ano=2024,
        hash_arquivo="same-sha",
        execucao_atual_id=current_id,
    ) is None
    assert buscar_execucao_hash_existente(
        db_session,
        tipo_fonte="dfp",
        ano=2025,
        hash_arquivo="same-sha",
        execucao_atual_id=current_id,
    ) is None
