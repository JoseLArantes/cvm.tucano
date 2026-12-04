from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
from collections.abc import Generator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.base import Base
from app.models import analise, companhia, fca, financeiro, fre, ingestion, sincronizacao, usuario  # noqa: F401
from app.models.companhia import Companhia
from app.models.financeiro import DemonstracaoFinanceira
from app.models.ingestion import IngestionFile, IngestionFileMember, IngestionFinanceiroStageRow, IngestionRun
from app.services.ingestion.change_tracking import reconcile_promoted_rows
from app.services.ingestion.financeiro import _promote_financeiro_stage_row_kind_postgresql
from app.services.ingestion.normalized_artifacts import NormalizedArtifactWriter
from app.services.ingestion.typed_staging import load_financeiro_artifact_to_stage


@pytest.fixture()
def postgres_session() -> Generator[Session, None, None]:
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

    admin_engine = create_engine(database_url, pool_pre_ping=True)
    with admin_engine.connect() as connection:
        database_name = connection.scalar(text("SELECT current_database()"))
    if database_name != "cvm_history_test":
        admin_engine.dispose()
        pytest.fail("CVM_TEST_POSTGRES_URL deve conectar ao banco descartavel cvm_history_test")

    schema = f"financeiro_staging_{uuid4().hex}"
    if not re.fullmatch(r"financeiro_staging_[0-9a-f]{32}", schema):
        admin_engine.dispose()
        pytest.fail("nome do schema de teste invalido")
    with admin_engine.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"options": f"-csearch_path={schema}", "prepare_threshold": None},
    ).execution_options(schema_translate_map={None: schema})
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        try:
            Base.metadata.drop_all(bind=engine)
        finally:
            engine.dispose()
            with admin_engine.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            admin_engine.dispose()


def _normalized_row(
    *,
    line: int,
    account: str,
    value: str,
    company_id: str,
) -> dict[str, Any]:
    natural_key = {
        "tipo_formulario": "ITR",
        "tipo_demonstracao": "DRE",
        "escopo_demonstracao": "CON",
        "cnpj_companhia": "08773135000100",
        "data_referencia": "2024-03-31",
        "versao": "1",
        "grupo_demonstracao": "DF Consolidado - Demonstração do Resultado",
        "ordem_exercicio": "ULTIMO",
        "data_inicio_exercicio": "2024-01-01",
        "data_fim_exercicio": "2024-03-31",
        "codigo_conta": account,
        "coluna_df": "VL_CONTA",
    }
    natural_key_json = json.dumps(natural_key, ensure_ascii=True, sort_keys=True)
    natural_key_hash = hashlib.sha256(natural_key_json.encode()).hexdigest()
    value_hash = hashlib.sha256(f"{natural_key_json}:{value}".encode()).hexdigest()
    return {
        "row_kind": "itr_demonstracao",
        "arquivo_origem": "itr_cia_aberta_DRE_con_2024.csv",
        "ano_origem": "2024",
        "linha_origem": str(line),
        "normalized_hash": value_hash,
        "hash_origem": value_hash,
        "companhia_id": company_id,
        "codigo_cvm": "25224",
        "chave_negocio": natural_key_hash,
        "natural_key": natural_key_json,
        **natural_key,
        "denominacao_companhia": "EMPRESA TESTE",
        "moeda": "REAL",
        "escala_moeda": "UNIDADE",
        "descricao_conta": f"Conta {account}",
        "valor_conta": value,
        "conta_fixa": "S",
    }


def _write_artifact(base_dir: Path, *, member_id: str, rows: list[dict[str, Any]]) -> str:
    writer = NormalizedArtifactWriter(
        run_id="integration-test",
        member_id=member_id,
        member_name="itr_cia_aberta_DRE_con_2024.csv",
        row_kind="itr_demonstracao",
        base_dir=str(base_dir),
        artifact_format="typed_csv",
    )
    for row in rows:
        writer.write_row(row)
    return str(writer.close()["uri"])


def _company() -> Companhia:
    now = datetime.now(UTC)
    return Companhia(
        cnpj_companhia="08773135000100",
        codigo_cvm=25224,
        denominacao_social="EMPRESA TESTE",
        denominacao_comercial="EMPRESA TESTE",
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
        responsavel={"nome_responsavel": "Responsavel Teste"},
        auditor="Auditoria Teste",
        cnpj_auditor="10830108000165",
        tipo_emissor="aberta",
        fonte_identidade_principal="cad_cia_aberta",
        qualidade_identidade="alta",
        arquivo_origem="cad_cia_aberta.csv",
        ano_origem=None,
        linha_origem=2,
        hash_origem=hashlib.sha256(b"synthetic company").hexdigest(),
        criado_em=now,
        sincronizado_em=now,
        alterado_em=now,
    )


def test_financeiro_typed_stage_uses_postgres_copy_and_replaces_member_rows(
    postgres_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "ingestion_history_enabled_sources", "")
    company = _company()
    postgres_session.add(company)
    postgres_session.flush()
    run = IngestionRun(tipo_fonte="itr", ano=2024, status="em_execucao", phase="load_typed_staging")
    postgres_session.add(run)
    postgres_session.flush()
    source_file = IngestionFile(
        ingestion_run_id=run.id,
        source_url="https://cvm.test/itr_cia_aberta_2024.zip",
        source_filename="itr_cia_aberta_2024.zip",
        content_sha256=hashlib.sha256(b"synthetic archive").hexdigest(),
        content_length_bytes=16,
        is_zip=True,
    )
    postgres_session.add(source_file)
    postgres_session.flush()
    member = IngestionFileMember(
        ingestion_file_id=source_file.id,
        member_name="itr_cia_aberta_DRE_con_2024.csv",
        member_sha256=hashlib.sha256(b"synthetic member").hexdigest(),
        member_size_bytes=128,
        delimiter=";",
        header=["CD_CONTA", "VL_CONTA"],
        row_count=2,
        schema_status="ok",
    )
    postgres_session.add(member)
    postgres_session.flush()

    artifact_uri = _write_artifact(
        tmp_path,
        member_id=str(member.id),
        rows=[
            _normalized_row(line=2, account="3.01", value="1000.25", company_id=str(company.id)),
            _normalized_row(line=3, account="3.02", value="250.50", company_id=str(company.id)),
        ],
    )
    result = load_financeiro_artifact_to_stage(
        postgres_session,
        ingestion_run_id=run.id,
        ingestion_file_member_id=member.id,
        artifact_uri=artifact_uri,
        use_copy=True,
    )
    assert result.copy_used is True
    assert result.rows_loaded == 2
    assert result.rows_replaced == 0
    staged = postgres_session.scalars(
        select(IngestionFinanceiroStageRow)
        .where(IngestionFinanceiroStageRow.ingestion_file_member_id == member.id)
        .order_by(IngestionFinanceiroStageRow.linha_origem)
    ).all()
    assert [row.valor_conta for row in staged] == [Decimal("1000.25"), Decimal("250.50")]
    first_natural_key = staged[0].natural_key
    second_natural_key = staged[1].natural_key
    assert first_natural_key is not None
    assert second_natural_key is not None
    assert [first_natural_key["codigo_conta"], second_natural_key["codigo_conta"]] == ["3.01", "3.02"]

    first_promotion = _promote_financeiro_stage_row_kind_postgresql(
        postgres_session,
        member_id=member.id,
        row_kind="itr_demonstracao",
    )
    assert first_promotion == {"inserted": 2, "updated": 0, "unchanged": 0}
    assert reconcile_promoted_rows(
        postgres_session,
        model=DemonstracaoFinanceira,
        ingestion_run_id=run.id,
        ingestion_file_member_id=member.id,
        arquivo_origem=member.member_name,
        ano_origem=2024,
        row_kinds={"itr_demonstracao"},
        normalized_artifact_uri=artifact_uri,
        use_typed_staging=True,
    ) == 0

    replacement_uri = _write_artifact(
        tmp_path,
        member_id=str(member.id),
        rows=[_normalized_row(line=2, account="3.01", value="1100.75", company_id=str(company.id))],
    )
    replacement = load_financeiro_artifact_to_stage(
        postgres_session,
        ingestion_run_id=run.id,
        ingestion_file_member_id=member.id,
        artifact_uri=replacement_uri,
        use_copy=True,
    )
    assert replacement.copy_used is True
    assert replacement.rows_loaded == 1
    assert replacement.rows_replaced == 2
    assert postgres_session.scalars(
        select(IngestionFinanceiroStageRow).where(
            IngestionFinanceiroStageRow.ingestion_file_member_id == member.id
        )
    ).all()[0].valor_conta == Decimal("1100.75")

    second_promotion = _promote_financeiro_stage_row_kind_postgresql(
        postgres_session,
        member_id=member.id,
        row_kind="itr_demonstracao",
    )
    assert second_promotion == {"inserted": 0, "updated": 1, "unchanged": 0}
    executed_sql: list[str] = []
    connection = postgres_session.connection()

    def capture_sql(
        _connection: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        executed_sql.append(statement)

    event.listen(connection, "before_cursor_execute", capture_sql)
    try:
        removed_rows = reconcile_promoted_rows(
            postgres_session,
            model=DemonstracaoFinanceira,
            ingestion_run_id=run.id,
            ingestion_file_member_id=member.id,
            arquivo_origem=member.member_name,
            ano_origem=2024,
            row_kinds={"itr_demonstracao"},
            normalized_artifact_uri=replacement_uri,
            use_typed_staging=True,
        )
    finally:
        event.remove(connection, "before_cursor_execute", capture_sql)
    assert removed_rows == 1

    normalized_sql = [statement.strip().lower() for statement in executed_sql]
    target_analyze = next(
        index
        for index, statement in enumerate(normalized_sql)
        if statement.startswith("analyze demonstracoes_financeiras ")
    )
    stage_analyze = next(
        index
        for index, statement in enumerate(normalized_sql)
        if statement.startswith("analyze ingestion_financeiro_stage_rows ")
    )
    target_delete = next(
        index
        for index, statement in enumerate(normalized_sql)
        if statement.startswith("delete from") and "demonstracoes_financeiras" in statement
    )
    assert target_analyze < target_delete
    assert stage_analyze < target_delete
    canonical = postgres_session.scalars(
        select(DemonstracaoFinanceira).where(
            DemonstracaoFinanceira.arquivo_origem == member.member_name,
            DemonstracaoFinanceira.ano_origem == 2024,
        )
    ).all()
    assert len(canonical) == 1
    assert canonical[0].codigo_conta == "3.01"
    assert canonical[0].valor_conta == Decimal("1100.75")
