import json
import tempfile
import uuid
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.db.base import Base
from app.models import companhia, identidade, ingestion, sincronizacao  # noqa: F401
from app.models.companhia import Companhia
from app.models.financeiro import DocumentoFinanceiro
from app.models.ingestion import (
    IngestionFile,
    IngestionFileMember,
    IngestionFinanceiroStageRow,
    IngestionHistoryHead,
    IngestionHistoryVersion,
    IngestionRow,
    IngestionRun,
)
from app.models.sincronizacao import ExecucaoSincronizacao
from app.services.ingestion.change_tracking import reconcile_promoted_rows
from app.services.ingestion.financeiro import (
    _filtrar_payload_promocao_por_modelo,
    _promote_financeiro_member_from_stage,
    process_financeiro_member_direct_from_disk,
)
from app.services.ingestion.history import iter_history_records
from app.services.ingestion.normalized_artifacts import NormalizedArtifactWriter
from app.services.ingestion.typed_staging import (
    _STAGE_COLUMNS,
    _copy_financeiro_stage_rows_postgres,
    load_financeiro_artifact_to_stage,
)


def _session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    local_session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return local_session()


def test_load_financeiro_artifact_to_stage_persists_typed_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session()
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            monkeypatch.setattr(get_settings(), "storage_dir", tmp_dir)
            run = IngestionRun(
                id=uuid.uuid4(),
                tipo_fonte="itr",
                ano=2026,
                status="em_execucao",
                phase="promote",
                started_at=datetime.now(UTC),
            )
            session.add(run)
            session.flush()
            ingestion_file = IngestionFile(
                id=uuid.uuid4(),
                ingestion_run_id=run.id,
                source_url="https://example.test/itr.zip",
                source_filename="itr_cia_aberta_2026.zip",
                content_sha256="zip-hash",
                content_length_bytes=10,
                is_zip=True,
                already_seen_success=False,
            )
            session.add(ingestion_file)
            session.flush()
            member = IngestionFileMember(
                id=uuid.uuid4(),
                ingestion_file_id=ingestion_file.id,
                member_name="itr_cia_aberta_BPA_con_2026.csv",
                member_sha256="member-hash",
                member_size_bytes=100,
                encoding="utf-8",
                delimiter=";",
                header=["row_kind"],
                row_count=1,
                schema_status="ok",
            )
            session.add(member)
            session.flush()

            writer = NormalizedArtifactWriter(
                run_id=str(run.id),
                member_id=str(member.id),
                member_name=member.member_name,
                row_kind="itr_demonstracao",
            )
            writer.write_row(
                {
                    "row_kind": "itr_demonstracao",
                    "linha_origem": 2,
                    "arquivo_origem": member.member_name,
                    "ano_origem": 2026,
                    "companhia_id": "",
                    "normalized_hash": "hash-a",
                    "natural_key": {"codigo_conta": "1.01"},
                    "tipo_formulario": "ITR",
                    "cnpj_companhia": "00000000000191",
                    "codigo_cvm": 1023,
                    "data_referencia": "2026-03-31",
                    "versao": 1,
                    "denominacao_companhia": "Banco do Brasil",
                    "tipo_demonstracao": "BPA",
                    "escopo_demonstracao": "consolidado",
                    "grupo_demonstracao": "DF Consolidado",
                    "moeda": "BRL",
                    "escala_moeda": "MIL",
                    "ordem_exercicio": "ULT",
                    "data_inicio_exercicio": "2026-01-01",
                    "data_fim_exercicio": "2026-03-31",
                    "codigo_conta": "1.01",
                    "coluna_df": "valor",
                    "descricao_conta": "Caixa",
                    "valor_conta": "100.50",
                    "conta_fixa": "true",
                }
            )
            artifact = writer.close()

            load_result = load_financeiro_artifact_to_stage(
                session,
                ingestion_run_id=run.id,
                ingestion_file_member_id=member.id,
                artifact_uri=str(artifact["uri"]),
                use_copy=False,
            )
            session.commit()

            row = session.scalar(select(IngestionFinanceiroStageRow))

            assert load_result.rows_loaded == 1
            assert load_result.rows_replaced == 0
            assert load_result.bytes_loaded > 0
            assert load_result.copy_used is False
            assert row is not None
            assert row.row_kind == "itr_demonstracao"
            assert row.cnpj_companhia == "00000000000191"
            assert row.codigo_cvm == 1023
            assert row.escala_moeda == "MIL"
            assert str(row.valor_conta) == "100.5000000000"
            assert row.natural_key == {"codigo_conta": "1.01"}
    finally:
        session.close()


def test_load_financeiro_artifact_to_stage_replaces_previous_member_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session()
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            monkeypatch.setattr(get_settings(), "storage_dir", tmp_dir)
            run = IngestionRun(
                id=uuid.uuid4(),
                tipo_fonte="itr",
                ano=2026,
                status="em_execucao",
                phase="promote",
                started_at=datetime.now(UTC),
            )
            session.add(run)
            session.flush()
            ingestion_file = IngestionFile(
                id=uuid.uuid4(),
                ingestion_run_id=run.id,
                source_url="https://example.test/itr.zip",
                source_filename="itr_cia_aberta_2026.zip",
                content_sha256="zip-hash",
                content_length_bytes=10,
                is_zip=True,
                already_seen_success=False,
            )
            session.add(ingestion_file)
            session.flush()
            member = IngestionFileMember(
                id=uuid.uuid4(),
                ingestion_file_id=ingestion_file.id,
                member_name="itr_cia_aberta_BPA_con_2026.csv",
                member_sha256="member-hash",
                member_size_bytes=100,
                encoding="utf-8",
                delimiter=";",
                header=["row_kind"],
                row_count=1,
                schema_status="ok",
            )
            session.add(member)
            session.flush()

            first_writer = NormalizedArtifactWriter(
                run_id=str(run.id),
                member_id=str(member.id),
                member_name=member.member_name,
                row_kind="itr_documento",
            )
            first_writer.write_row(
                {
                    "row_kind": "itr_documento",
                    "linha_origem": 2,
                    "arquivo_origem": member.member_name,
                    "ano_origem": 2026,
                    "normalized_hash": "hash-a",
                    "tipo_formulario": "ITR",
                }
            )
            first_artifact = first_writer.close()
            first_load = load_financeiro_artifact_to_stage(
                session,
                ingestion_run_id=run.id,
                ingestion_file_member_id=member.id,
                artifact_uri=str(first_artifact["uri"]),
                use_copy=False,
            )

            second_writer = NormalizedArtifactWriter(
                run_id=str(run.id),
                member_id=str(member.id),
                member_name=member.member_name,
                row_kind="itr_documento",
            )
            second_writer.write_row(
                {
                    "row_kind": "itr_documento",
                    "linha_origem": 3,
                    "arquivo_origem": member.member_name,
                    "ano_origem": 2026,
                    "normalized_hash": "hash-b",
                    "tipo_formulario": "ITR",
                }
            )
            second_artifact = second_writer.close()
            second_load = load_financeiro_artifact_to_stage(
                session,
                ingestion_run_id=run.id,
                ingestion_file_member_id=member.id,
                artifact_uri=str(second_artifact["uri"]),
                use_copy=False,
            )
            session.commit()

            assert first_load.rows_loaded == 1
            assert first_load.rows_replaced == 0
            assert second_load.rows_loaded == 1
            assert second_load.rows_replaced == 1
            rows = list(
                session.execute(
                    select(IngestionFinanceiroStageRow).order_by(IngestionFinanceiroStageRow.linha_origem.asc())
                ).scalars()
            )

            assert len(rows) == 1
            assert rows[0].normalized_hash == "hash-b"
            assert rows[0].linha_origem == 3
    finally:
        session.close()


def test_promote_financeiro_member_from_stage_inserts_documentos(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session()
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            monkeypatch.setattr(get_settings(), "storage_dir", tmp_dir)
            run = IngestionRun(
                id=uuid.uuid4(),
                tipo_fonte="itr",
                ano=2026,
                status="em_execucao",
                phase="promote",
                started_at=datetime.now(UTC),
            )
            session.add(run)
            session.flush()
            company = Companhia(
                id=uuid.uuid4(),
                cnpj_companhia="00000000000191",
                codigo_cvm=1023,
                denominacao_social="Banco do Brasil",
                denominacao_comercial="Banco do Brasil",
                situacao_registro="ATIVA",
                data_registro=datetime(2020, 1, 1, tzinfo=UTC).date(),
                data_constituicao=datetime(1908, 10, 12, tzinfo=UTC).date(),
                data_inicio_situacao=datetime(2020, 1, 1, tzinfo=UTC).date(),
                setor_atividade="Bancos",
                tipo_mercado="Categoria A",
                categoria_registro="Categoria A",
                data_inicio_categoria=datetime(2020, 1, 1, tzinfo=UTC).date(),
                situacao_emissor="ATIVO",
                data_inicio_situacao_emissor=datetime(2020, 1, 1, tzinfo=UTC).date(),
                controle_acionario="ESTATAL",
                endereco={"municipio": "Brasilia"},
                responsavel={"nome_responsavel": "Fulano"},
                auditor="KPMG",
                cnpj_auditor="57755217001281",
                arquivo_origem="cad.csv",
                ano_origem=None,
                linha_origem=2,
                hash_origem="companhia-hash",
                criado_em=datetime.now(UTC),
                sincronizado_em=datetime.now(UTC),
                alterado_em=datetime.now(UTC),
            )
            session.add(company)
            session.flush()
            ingestion_file = IngestionFile(
                id=uuid.uuid4(),
                ingestion_run_id=run.id,
                source_url="https://example.test/itr.zip",
                source_filename="itr_cia_aberta_2026.zip",
                content_sha256="zip-hash",
                content_length_bytes=10,
                is_zip=True,
                already_seen_success=False,
            )
            session.add(ingestion_file)
            session.flush()
            member = IngestionFileMember(
                id=uuid.uuid4(),
                ingestion_file_id=ingestion_file.id,
                member_name="itr_cia_aberta_2026.csv",
                member_sha256="member-hash",
                member_size_bytes=100,
                encoding="utf-8",
                delimiter=";",
                header=["row_kind"],
                row_count=1,
                schema_status="ok",
            )
            session.add(member)
            session.flush()

            writer = NormalizedArtifactWriter(
                run_id=str(run.id),
                member_id=str(member.id),
                member_name=member.member_name,
                row_kind="itr_documento",
            )
            writer.write_row(
                {
                    "row_kind": "itr_documento",
                    "linha_origem": 2,
                    "arquivo_origem": member.member_name,
                    "ano_origem": 2026,
                    "companhia_id": str(company.id),
                    "normalized_hash": "hash-doc",
                    "natural_key": {"id_documento": 123},
                    "tipo_formulario": "ITR",
                    "cnpj_companhia": "00000000000191",
                    "codigo_cvm": 1023,
                    "data_referencia": "2026-03-31",
                    "versao": 1,
                    "denominacao_companhia": "Banco do Brasil",
                    "categoria_documento": "ITR",
                    "id_documento": 123,
                    "data_recebimento": "2026-04-01",
                    "link_documento": "http://exemplo",
                }
            )
            artifact = writer.close()
            load_financeiro_artifact_to_stage(
                session,
                ingestion_run_id=run.id,
                ingestion_file_member_id=member.id,
                artifact_uri=str(artifact["uri"]),
                use_copy=False,
            )

            contadores = {"inseridos": 0, "atualizados": 0, "inalterados": 0, "rejeitados": 0}
            _promote_financeiro_member_from_stage(
                session,
                member_id=member.id,
                execucao_id=uuid.uuid4(),
                contadores=contadores,
                chunk_size=100,
            )
            session.commit()

            documento = session.scalar(select(DocumentoFinanceiro))

            assert documento is not None
            assert documento.id_documento == 123
            assert documento.companhia_id == company.id
            assert contadores["inseridos"] == 1
    finally:
        session.close()


def test_process_financeiro_member_direct_from_disk_nao_grava_ingestion_rows_validas(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    session = _session()
    try:
        monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
        company = Companhia(
            id=uuid.uuid4(),
            cnpj_companhia="00000000000191",
            codigo_cvm=1023,
            denominacao_social="Banco do Brasil",
            denominacao_comercial="Banco do Brasil",
            situacao_registro="ATIVA",
            data_registro=datetime(2020, 1, 1, tzinfo=UTC).date(),
            data_constituicao=datetime(1908, 10, 12, tzinfo=UTC).date(),
            data_inicio_situacao=datetime(2020, 1, 1, tzinfo=UTC).date(),
            setor_atividade="Bancos",
            tipo_mercado="Categoria A",
            categoria_registro="Categoria A",
            data_inicio_categoria=datetime(2020, 1, 1, tzinfo=UTC).date(),
            situacao_emissor="ATIVO",
            data_inicio_situacao_emissor=datetime(2020, 1, 1, tzinfo=UTC).date(),
            controle_acionario="ESTATAL",
            endereco={"municipio": "Brasilia"},
            responsavel={"nome_responsavel": "Fulano"},
            auditor="KPMG",
            cnpj_auditor="57755217001281",
            arquivo_origem="cad.csv",
            ano_origem=None,
            linha_origem=2,
            hash_origem="companhia-hash",
            criado_em=datetime.now(UTC),
            sincronizado_em=datetime.now(UTC),
            alterado_em=datetime.now(UTC),
        )
        execucao = ExecucaoSincronizacao(
            tipo_fonte="itr",
            ano=2026,
            arquivo="itr_cia_aberta_2026.csv",
            url="https://example.test/itr_cia_aberta_2026.csv",
            status="em_execucao",
        )
        session.add_all([company, execucao])
        session.flush()
        run = IngestionRun(
            id=uuid.uuid4(),
            execucao_sincronizacao_id=execucao.id,
            tipo_fonte="itr",
            ano=2026,
            status="em_execucao",
            phase="profile",
            started_at=datetime.now(UTC),
        )
        session.add(run)
        session.flush()
        ingestion_file = IngestionFile(
            id=uuid.uuid4(),
            ingestion_run_id=run.id,
            source_url="https://example.test/itr.zip",
            source_filename="itr_cia_aberta_2026.zip",
            content_sha256="zip-hash",
            content_length_bytes=10,
            is_zip=True,
            already_seen_success=False,
        )
        session.add(ingestion_file)
        session.flush()
        member_path = tmp_path / "itr_cia_aberta_2026.csv"
        member_path.write_text(
            "\n".join(
                [
                    "CNPJ_CIA;CD_CVM;DT_REFER;VERSAO;DENOM_CIA;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC",
                    "00.000.000/0001-91;1023;2026-03-31;1;Banco do Brasil;ITR;123;2026-04-01;http://exemplo",
                ]
            ),
            encoding="utf-8",
        )

        def assert_history_ready_for_reconcile(*args: object, **kwargs: object) -> int:
            version = session.scalar(
                select(IngestionHistoryVersion).where(IngestionHistoryVersion.ingestion_run_id == run.id)
            )
            assert version is not None
            assert version.coverage_status == "complete"
            return 0

        complete_reconcile_spy = MagicMock(side_effect=assert_history_ready_for_reconcile)
        monkeypatch.setattr("app.services.ingestion.financeiro.reconcile_promoted_rows", complete_reconcile_spy)
        process_financeiro_member_direct_from_disk(
            session,
            execucao=execucao,
            run=run,
            ingestion_file=ingestion_file,
            file_path=str(member_path),
            member_name=member_path.name,
            row_kind="itr_documento",
            member_sha256="member-hash",
            member_size_bytes=member_path.stat().st_size,
            encoding="utf-8",
            delimiter=";",
            reconcile_required=True,
            prefixo="itr",
            tipo_formulario="ITR",
            ano=2026,
            promote_enabled=True,
            contadores={"lidas": 0, "inseridos": 0, "atualizados": 0, "inalterados": 0, "rejeitados": 0},
            quality_counters={
                "reason_counts": Counter(),
                "resolver_methods": Counter(),
                "top_quarantine_files": Counter(),
                "provisional_company_count": 0,
            },
            seen_by_row_kind={},
            header_map={},
            chunk_size=100,
        )
        session.commit()

        assert session.query(IngestionRow).count() == 0
        complete_reconcile_spy.assert_called_once()
        documento = session.scalar(select(DocumentoFinanceiro))
        assert documento is not None
        assert documento.id_documento == 123
        assert documento.companhia_id == company.id

        complete_version = session.scalar(
            select(IngestionHistoryVersion).where(IngestionHistoryVersion.ingestion_run_id == run.id)
        )
        assert complete_version is not None
        assert complete_version.coverage_status == "complete"
        assert complete_version.source_sha256 == "member-hash"
        complete_record = iter_history_records(
            session,
            str(complete_version.id),
            "itr_cia_aberta_2026.csv",
        )["items"][0]
        assert complete_record["natural_key"] == {
            "tipo_formulario": "ITR",
            "id_documento": 123,
            "versao": 1,
            "data_referencia": "2026-03-31",
        }
        assert "linha_origem" not in complete_record["values"]
        assert "arquivo_origem" not in complete_record["values"]
        complete_head = session.scalar(
            select(IngestionHistoryHead).where(IngestionHistoryHead.scope_key == complete_version.scope_key)
        )
        assert complete_head is not None
        assert complete_head.latest_version_id == complete_version.id

        partial_execucao = ExecucaoSincronizacao(
            tipo_fonte="itr",
            ano=2026,
            arquivo="itr_cia_aberta_2026.csv",
            url="https://example.test/itr_cia_aberta_2026.csv",
            status="em_execucao",
        )
        session.add(partial_execucao)
        session.flush()
        partial_run = IngestionRun(
            id=uuid.uuid4(),
            execucao_sincronizacao_id=partial_execucao.id,
            tipo_fonte="itr",
            ano=2026,
            status="em_execucao",
            phase="profile",
            started_at=datetime.now(UTC),
        )
        session.add(partial_run)
        session.flush()
        partial_file = IngestionFile(
            id=uuid.uuid4(),
            ingestion_run_id=partial_run.id,
            source_url="https://example.test/itr.zip",
            source_filename="itr_cia_aberta_2026.zip",
            content_sha256="partial-zip-hash",
            content_length_bytes=10,
            is_zip=True,
            already_seen_success=False,
        )
        session.add(partial_file)
        session.flush()
        partial_path = tmp_path / "itr_cia_aberta_2026_partial.csv"
        partial_path.write_text(
            "\n".join(
                [
                    "CNPJ_CIA;CD_CVM;DT_REFER;VERSAO;DENOM_CIA;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC",
                    "00.000.000/0001-91;1023;2026-03-31;1;Banco do Brasil;ITR;124;2026-04-01;http://exemplo",
                    ";;2026-03-31;1;;;125;2026-04-01;http://exemplo",
                ]
            ),
            encoding="utf-8",
        )
        reconcile_spy = MagicMock(return_value=0)
        monkeypatch.setattr("app.services.ingestion.financeiro.reconcile_promoted_rows", reconcile_spy)
        partial_counters = {
            "lidas": 0,
            "inseridos": 0,
            "atualizados": 0,
            "inalterados": 0,
            "rejeitados": 0,
        }
        process_financeiro_member_direct_from_disk(
            session,
            execucao=partial_execucao,
            run=partial_run,
            ingestion_file=partial_file,
            file_path=str(partial_path),
            member_name="itr_cia_aberta_2026.csv",
            row_kind="itr_documento",
            member_sha256="member-hash-partial",
            member_size_bytes=partial_path.stat().st_size,
            encoding="utf-8",
            delimiter=";",
            reconcile_required=True,
            prefixo="itr",
            tipo_formulario="ITR",
            ano=2026,
            promote_enabled=True,
            contadores=partial_counters,
            quality_counters={
                "reason_counts": Counter(),
                "resolver_methods": Counter(),
                "top_quarantine_files": Counter(),
                "provisional_company_count": 0,
            },
            seen_by_row_kind={},
            header_map={},
            chunk_size=100,
        )

        assert partial_counters["rejeitados"] == 1
        reconcile_spy.assert_not_called()
        partial_version = session.scalar(
            select(IngestionHistoryVersion).where(IngestionHistoryVersion.ingestion_run_id == partial_run.id)
        )
        assert partial_version is not None
        assert partial_version.coverage_status == "partial"
        assert partial_version.source_sha256 == "member-hash-partial"
        latest_head = session.scalar(
            select(IngestionHistoryHead).where(IngestionHistoryHead.scope_key == complete_version.scope_key)
        )
        assert latest_head is not None
        assert latest_head.latest_version_id == complete_version.id
    finally:
        session.close()


def test_filtrar_payload_promocao_financeiro_remove_colunas_estranhas_por_modelo() -> None:
    payload = {
        "tipo_formulario": "DFP",
        "id_documento": 123,
        "versao": 1,
        "data_referencia": "2025-12-31",
        "categoria_documento": "Categoria X",
        "tipo_demonstracao": "DRE",
        "escopo_demonstracao": "consolidado",
        "codigo_conta": "1.01",
        "valor_conta": "100.00",
        "arquivo_origem": "dfp_cia_aberta_2025.csv",
    }

    filtrado = _filtrar_payload_promocao_por_modelo(DocumentoFinanceiro, payload)

    assert "tipo_formulario" in filtrado
    assert "id_documento" in filtrado
    assert "categoria_documento" in filtrado
    assert "arquivo_origem" in filtrado
    assert "tipo_demonstracao" not in filtrado
    assert "escopo_demonstracao" not in filtrado
    assert "codigo_conta" not in filtrado
    assert "valor_conta" not in filtrado


def test_copy_financeiro_stage_rows_postgres_serializes_dict() -> None:
    mock_db = MagicMock()
    mock_connection = MagicMock()
    mock_raw_connection = MagicMock()
    mock_cursor = MagicMock()
    mock_copy = MagicMock()

    mock_db.connection.return_value = mock_connection
    mock_connection.connection = mock_connection
    mock_connection.driver_connection = mock_raw_connection
    mock_raw_connection.cursor.return_value = mock_cursor
    mock_cursor.copy.return_value.__enter__.return_value = mock_copy

    payload = [
        {
            "id": uuid.UUID("3531e7e8-d661-4b08-becf-5d49be7d3c2e"),
            "natural_key": {"codigo_conta": "1.01"},
            "valor_conta": 100.5,
            "conta_fixa": True,
        }
    ]

    _copy_financeiro_stage_rows_postgres(mock_db, payload=payload)

    assert mock_copy.write_row.called
    written_row = mock_copy.write_row.call_args[0][0]

    natural_key_idx = _STAGE_COLUMNS.index("natural_key")
    assert isinstance(written_row[natural_key_idx], str)
    assert json.loads(written_row[natural_key_idx]) == {"codigo_conta": "1.01"}

    id_idx = _STAGE_COLUMNS.index("id")
    assert isinstance(written_row[id_idx], uuid.UUID)

    conta_fixa_idx = _STAGE_COLUMNS.index("conta_fixa")
    assert written_row[conta_fixa_idx] is True


def test_financeiro_reconcile_uses_scoped_typed_stage_hashes_without_loading_hash_sets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    session = _session()
    try:
        monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
        run = IngestionRun(
            id=uuid.uuid4(),
            tipo_fonte="dfp",
            ano=2025,
            status="em_execucao",
            phase="reconcile",
            started_at=datetime.now(UTC),
        )
        session.add(run)
        session.flush()
        ingestion_file = IngestionFile(
            id=uuid.uuid4(),
            ingestion_run_id=run.id,
            source_url="https://example.test/dfp.zip",
            source_filename="dfp_cia_aberta_2025.zip",
            content_sha256="zip-hash",
            content_length_bytes=10,
            is_zip=True,
            already_seen_success=False,
        )
        session.add(ingestion_file)
        session.flush()
        member = IngestionFileMember(
            id=uuid.uuid4(),
            ingestion_file_id=ingestion_file.id,
            member_name="dfp_cia_aberta_2025.csv",
            member_sha256="member-hash",
            member_size_bytes=100,
            encoding="utf-8",
            delimiter=";",
            header=["ID_DOC"],
            row_count=1,
            schema_status="ok",
        )
        session.add(member)
        session.flush()

        artifact_writer = NormalizedArtifactWriter(
            run_id=str(run.id),
            member_id=str(member.id),
            member_name=member.member_name,
            row_kind="dfp_documento",
        )
        artifact_writer.write_row(
            {
                "row_kind": "dfp_documento",
                "arquivo_origem": member.member_name,
                "ano_origem": 2025,
                "linha_origem": 2,
                "normalized_hash": "normalized-value-hash",
                "hash_origem": "promoted-value-hash",
            }
        )
        artifact = artifact_writer.close()
        load_financeiro_artifact_to_stage(
            session,
            ingestion_run_id=run.id,
            ingestion_file_member_id=member.id,
            artifact_uri=str(artifact["uri"]),
        )

        def document(
            *,
            document_id: int,
            source_file: str,
            source_year: int,
            source_hash: str,
            form: str = "DFP",
        ) -> DocumentoFinanceiro:
            return DocumentoFinanceiro(
                tipo_formulario=form,
                cnpj_companhia="00000000000191",
                data_referencia=date(2025, 12, 31),
                versao=1,
                id_documento=document_id,
                arquivo_origem=source_file,
                ano_origem=source_year,
                linha_origem=2,
                hash_origem=source_hash,
            )

        current = document(
            document_id=1,
            source_file=member.member_name,
            source_year=2025,
            source_hash="promoted-value-hash",
        )
        removed = document(
            document_id=2,
            source_file=member.member_name,
            source_year=2025,
            source_hash="removed-value-hash",
        )
        other_file = document(
            document_id=3,
            source_file="dfp_cia_aberta_2024.csv",
            source_year=2025,
            source_hash="other-file-hash",
        )
        other_year = document(
            document_id=4,
            source_file=member.member_name,
            source_year=2024,
            source_hash="other-year-hash",
        )
        other_form = document(
            document_id=5,
            source_file=member.member_name,
            source_year=2025,
            source_hash="other-form-hash",
            form="ITR",
        )
        session.add_all([current, removed, other_file, other_year, other_form])
        session.flush()

        deleted = reconcile_promoted_rows(
            session,
            model=DocumentoFinanceiro,
            ingestion_run_id=run.id,
            ingestion_file_member_id=member.id,
            arquivo_origem=member.member_name,
            ano_origem=2025,
            row_kinds={"dfp_documento"},
            normalized_artifact_uri=str(artifact["uri"]),
            use_typed_staging=True,
        )
        session.flush()

        assert deleted == 1
        remaining_hashes = set(session.scalars(select(DocumentoFinanceiro.hash_origem)))
        assert remaining_hashes == {
            "promoted-value-hash",
            "other-file-hash",
            "other-year-hash",
            "other-form-hash",
        }
    finally:
        session.close()


def test_financeiro_empty_direct_member_does_not_authorize_reconcile(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    session = _session()
    try:
        monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
        execucao = ExecucaoSincronizacao(
            tipo_fonte="itr",
            ano=2026,
            arquivo="itr_cia_aberta_2026.csv",
            url="https://example.test/itr.csv",
            status="em_execucao",
        )
        session.add(execucao)
        session.flush()
        run = IngestionRun(
            id=uuid.uuid4(),
            execucao_sincronizacao_id=execucao.id,
            tipo_fonte="itr",
            ano=2026,
            status="em_execucao",
            phase="profile",
            started_at=datetime.now(UTC),
        )
        session.add(run)
        session.flush()
        ingestion_file = IngestionFile(
            id=uuid.uuid4(),
            ingestion_run_id=run.id,
            source_url="https://example.test/itr.zip",
            source_filename="itr_cia_aberta_2026.zip",
            content_sha256="zip-hash",
            content_length_bytes=10,
            is_zip=True,
            already_seen_success=False,
        )
        session.add(ingestion_file)
        previous = DocumentoFinanceiro(
            tipo_formulario="ITR",
            cnpj_companhia="00000000000191",
            data_referencia=date(2026, 3, 31),
            versao=1,
            id_documento=999,
            arquivo_origem="itr_cia_aberta_2026.csv",
            ano_origem=2026,
            linha_origem=2,
            hash_origem="previous-hash",
        )
        session.add(previous)
        session.flush()

        member_path = tmp_path / "itr_cia_aberta_2026.csv"
        member_path.write_text(
            "CNPJ_CIA;CD_CVM;DT_REFER;VERSAO;DENOM_CIA;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC\n",
            encoding="utf-8",
        )
        reconcile_spy = MagicMock(return_value=1)
        monkeypatch.setattr("app.services.ingestion.financeiro.reconcile_promoted_rows", reconcile_spy)

        process_financeiro_member_direct_from_disk(
            session,
            execucao=execucao,
            run=run,
            ingestion_file=ingestion_file,
            file_path=str(member_path),
            member_name=member_path.name,
            row_kind="itr_documento",
            member_sha256="empty-member-hash",
            member_size_bytes=member_path.stat().st_size,
            encoding="utf-8",
            delimiter=";",
            reconcile_required=True,
            prefixo="itr",
            tipo_formulario="ITR",
            ano=2026,
            promote_enabled=True,
            contadores={"lidas": 0, "inseridos": 0, "atualizados": 0, "inalterados": 0, "rejeitados": 0},
            quality_counters={
                "reason_counts": Counter(),
                "resolver_methods": Counter(),
                "top_quarantine_files": Counter(),
                "provisional_company_count": 0,
            },
            seen_by_row_kind={},
            header_map={},
            chunk_size=100,
        )

        reconcile_spy.assert_not_called()
        version = session.scalar(
            select(IngestionHistoryVersion).where(IngestionHistoryVersion.ingestion_run_id == run.id)
        )
        assert version is not None
        assert version.coverage_status == "partial"
        assert version.coverage_message == "Arquivo vazio nao comprova cobertura completa deste membro."
        assert session.scalar(select(DocumentoFinanceiro).where(DocumentoFinanceiro.id_documento == 999)) is not None
    finally:
        session.close()
