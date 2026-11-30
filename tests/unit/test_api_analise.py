import os
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from _pytest.monkeypatch import MonkeyPatch
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.api import analise_matriz as matrix_api
from app.api.routers import analise as analise_router
from app.core.config import get_settings
from app.db.base import Base
from app.models.analise import (
    AnaliseContextoRevision,
    AnaliseFatoRevision,
    AnaliseMaterializacaoCampanha,
    AnaliseMaterializacaoCampanhaItem,
    AnaliseMaterializacaoChunkExecucao,
    AnaliseMaterializacaoControle,
    AnaliseMaterializacaoExecucao,
    AnaliseMaterializacaoReconciliacao,
)
from app.models.analise_matriz import MatrixProjection, MatrixProjectionJob
from app.models.cgvn import CgvnDocumento, CgvnPratica
from app.models.companhia import Companhia
from app.models.financeiro import DemonstracaoFinanceira, DocumentoFinanceiro
from app.models.fre import FreEmpregadoPosicaoGenero, FreRemuneracaoTotalOrgao
from app.models.ipe import IpeDocumento
from app.models.sincronizacao import ExecucaoSincronizacao
from app.models.vlmo import VlmoConsolidado
from app.services import analise_matriz_projection as projection
from app.services.analise import materializar_analise_companhia
from app.services.analise_materializacao_operacional import (
    reconcile_completion_pending_executions,
)
from app.worker import matrix_projection as projection_worker
from app.worker.celery_app import celery_app


def _ops_headers(client: TestClient) -> dict[str, str]:
    criado = client.post(
        "/usuarios",
        json={
            "username": "operador-materializacao",
            "password": "senha-operador",
            "nome": "Operador Materializacao",
            "is_admin": False,
            "pode_operar_materializacao": True,
            "ativo": True,
        },
    )
    assert criado.status_code == 201
    login = client.post(
        "/auth/login",
        json={"username": "operador-materializacao", "password": "senha-operador"},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _doc(
    cia: Companhia,
    agora: datetime,
    *,
    form: str,
    ref: date,
    version: int,
    document_id: int,
    filed_at: date,
) -> DocumentoFinanceiro:
    return DocumentoFinanceiro(
        companhia_id=cia.id,
        tipo_formulario=form,
        cnpj_companhia=cia.cnpj_companhia,
        codigo_cvm=cia.codigo_cvm,
        data_referencia=ref,
        versao=version,
        id_documento=document_id,
        data_recebimento=filed_at,
        link_documento=f"https://dados.cvm.gov.br/{form.lower()}/{ref.isoformat()}/v{version}.zip",
        arquivo_origem=f"{form.lower()}.csv",
        hash_origem=f"{form}-{ref.isoformat()}-{version}",
        ano_origem=ref.year,
        criado_em=agora,
        sincronizado_em=agora,
        alterado_em=agora,
    )


def _row(
    cia: Companhia,
    agora: datetime,
    *,
    form: str,
    ref: date,
    version: int,
    account: str,
    value: str,
    scale: str = "MIL",
    order: str = "ÚLTIMO",
    start: date | None = None,
    end: date | None = None,
    statement_type: str = "demonstracao_resultado",
) -> DemonstracaoFinanceira:
    return DemonstracaoFinanceira(
        companhia_id=cia.id,
        tipo_formulario=form,
        tipo_demonstracao=statement_type,
        escopo_demonstracao="consolidado",
        cnpj_companhia=cia.cnpj_companhia,
        codigo_cvm=cia.codigo_cvm,
        data_referencia=ref,
        versao=version,
        codigo_conta=account,
        valor_conta=Decimal(value),
        escala_moeda=scale,
        ordem_exercicio=order,
        data_inicio_exercicio=start,
        data_fim_exercicio=end,
        coluna_df="VALOR",
        arquivo_origem=f"{form.lower()}_{account}.csv",
        hash_origem=f"{form}-{ref.isoformat()}-{version}-{account}-{order}-{start}",
        ano_origem=ref.year,
        criado_em=agora,
        sincronizado_em=agora,
        alterado_em=agora,
    )


def _seed_analise_v2(db: Session) -> Companhia:
    agora = datetime.now(UTC)
    cia = Companhia(
        cnpj_companhia="33000167000101",
        codigo_cvm=9512,
        denominacao_social="PETROLEO BRASILEIRO S.A. PETROBRAS",
        denominacao_comercial="PETROBRAS",
        situacao_registro="ATIVO",
        arquivo_origem="cad_cia_aberta.csv",
        hash_origem="companhia",
        criado_em=agora,
        sincronizado_em=agora,
        alterado_em=agora,
    )
    db.add(cia)
    db.commit()

    docs = [
        _doc(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, document_id=8998, filed_at=date(2022, 3, 15)),
        _doc(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, document_id=8999, filed_at=date(2023, 3, 15)),
        _doc(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, document_id=9000, filed_at=date(2024, 3, 15)),
        _doc(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, document_id=9001, filed_at=date(2025, 3, 15)),
        _doc(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, document_id=9002, filed_at=date(2026, 3, 1)),
        _doc(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, document_id=9002, filed_at=date(2026, 3, 10)),
        _doc(cia, agora, form="ITR", ref=date(2025, 3, 31), version=1, document_id=9101, filed_at=date(2025, 5, 10)),
        _doc(cia, agora, form="ITR", ref=date(2025, 6, 30), version=1, document_id=9102, filed_at=date(2025, 8, 8)),
        _doc(cia, agora, form="ITR", ref=date(2025, 9, 30), version=1, document_id=9103, filed_at=date(2025, 11, 8)),
        _doc(cia, agora, form="ITR", ref=date(2024, 9, 30), version=1, document_id=8103, filed_at=date(2024, 11, 8)),
    ]
    db.add_all(docs)
    db.commit()

    rows = [
        _row(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, account="3.01", value="390000000", start=date(2021, 1, 1), end=date(2021, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, account="3.05", value="64000000", start=date(2021, 1, 1), end=date(2021, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, account="3.11", value="21000000", start=date(2021, 1, 1), end=date(2021, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, account="6.01.01", value="78000000", statement_type="demonstracao_fluxo_caixa", start=date(2021, 1, 1), end=date(2021, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, account="6.01.01.02", value="11000000", statement_type="demonstracao_fluxo_caixa", start=date(2021, 1, 1), end=date(2021, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, account="6.02.01", value="-30000000", statement_type="demonstracao_fluxo_caixa", start=date(2021, 1, 1), end=date(2021, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, account="1.01.01", value="25000000", statement_type="balanco_patrimonial_ativo", start=None, end=date(2021, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, account="2.01.04", value="22000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2021, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2021, 12, 31), version=1, account="2.02.01", value="68000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2021, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, account="3.01", value="420000000", start=date(2022, 1, 1), end=date(2022, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, account="3.05", value="70000000", start=date(2022, 1, 1), end=date(2022, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, account="3.11", value="25000000", start=date(2022, 1, 1), end=date(2022, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, account="6.01.01", value="81000000", statement_type="demonstracao_fluxo_caixa", start=date(2022, 1, 1), end=date(2022, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, account="6.01.01.02", value="13000000", statement_type="demonstracao_fluxo_caixa", start=date(2022, 1, 1), end=date(2022, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, account="6.02.01", value="-32000000", statement_type="demonstracao_fluxo_caixa", start=date(2022, 1, 1), end=date(2022, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, account="1.01.01", value="27000000", statement_type="balanco_patrimonial_ativo", start=None, end=date(2022, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, account="2.01.04", value="26000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2022, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2022, 12, 31), version=1, account="2.02.01", value="70000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2022, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, account="3.01", value="455000000", start=date(2023, 1, 1), end=date(2023, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, account="3.05", value="76000000", start=date(2023, 1, 1), end=date(2023, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, account="3.11", value="31000000", start=date(2023, 1, 1), end=date(2023, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, account="6.01.01", value="86000000", statement_type="demonstracao_fluxo_caixa", start=date(2023, 1, 1), end=date(2023, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, account="6.01.01.02", value="14000000", statement_type="demonstracao_fluxo_caixa", start=date(2023, 1, 1), end=date(2023, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, account="6.02.01", value="-35000000", statement_type="demonstracao_fluxo_caixa", start=date(2023, 1, 1), end=date(2023, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, account="1.01.01", value="29000000", statement_type="balanco_patrimonial_ativo", start=None, end=date(2023, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, account="2.01.04", value="30000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2023, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2023, 12, 31), version=1, account="2.02.01", value="72000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2023, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="3.01", value="490829000", start=date(2024, 1, 1), end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="3.05", value="80000000", start=date(2024, 1, 1), end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="3.11", value="36734000", start=date(2024, 1, 1), end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="6.01.01", value="90000000", statement_type="demonstracao_fluxo_caixa", start=date(2024, 1, 1), end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="6.01.01.02", value="15000000", statement_type="demonstracao_fluxo_caixa", start=date(2024, 1, 1), end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="6.02.01", value="-40000000", statement_type="demonstracao_fluxo_caixa", start=date(2024, 1, 1), end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="1.01", value="150000000", statement_type="balanco_patrimonial_ativo", start=None, end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="1.01.01", value="32000000", statement_type="balanco_patrimonial_ativo", start=None, end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="2.01", value="140000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="2.01.04", value="35000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2024, 12, 31), version=1, account="2.02.01", value="85000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="3.01", value="490829000", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="3.01", value="480000000", order="PENÚLTIMO", start=date(2024, 1, 1), end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="3.05", value="81000000", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="3.11", value="38000000", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="6.01.01", value="95000000", statement_type="demonstracao_fluxo_caixa", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="6.01.01.02", value="16000000", statement_type="demonstracao_fluxo_caixa", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="6.02.01", value="-42000000", statement_type="demonstracao_fluxo_caixa", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="1.01", value="130000000", statement_type="balanco_patrimonial_ativo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="1.01.01", value="33000000", statement_type="balanco_patrimonial_ativo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="2.01", value="160000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="2.01.04", value="36000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=1, account="2.02.01", value="86000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="3.01", value="497549000", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="3.01", value="490829000", order="PENÚLTIMO", start=date(2024, 1, 1), end=date(2024, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="3.05", value="82000000", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="3.11", value="38100000", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="6.01.01", value="98000000", statement_type="demonstracao_fluxo_caixa", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="6.01.01.02", value="17000000", statement_type="demonstracao_fluxo_caixa", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="6.02.01", value="-43000000", statement_type="demonstracao_fluxo_caixa", start=date(2025, 1, 1), end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="1.01", value="130000000", statement_type="balanco_patrimonial_ativo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="1.01.01", value="34000000", statement_type="balanco_patrimonial_ativo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="2.01", value="160000000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="2.01.04", value="36500000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="DFP", ref=date(2025, 12, 31), version=2, account="2.02.01", value="87500000", statement_type="balanco_patrimonial_passivo", start=None, end=date(2025, 12, 31)),
        _row(cia, agora, form="ITR", ref=date(2025, 3, 31), version=1, account="3.01", value="123144000", start=date(2025, 1, 1), end=date(2025, 3, 31)),
        _row(cia, agora, form="ITR", ref=date(2025, 3, 31), version=1, account="3.11", value="9000000", start=date(2025, 1, 1), end=date(2025, 3, 31)),
        _row(cia, agora, form="ITR", ref=date(2025, 6, 30), version=1, account="3.01", value="242272000", start=date(2025, 1, 1), end=date(2025, 6, 30)),
        _row(cia, agora, form="ITR", ref=date(2025, 6, 30), version=1, account="3.01", value="119128000", start=date(2025, 4, 1), end=date(2025, 6, 30)),
        _row(cia, agora, form="ITR", ref=date(2025, 6, 30), version=1, account="3.11", value="17000000", start=date(2025, 1, 1), end=date(2025, 6, 30)),
        _row(cia, agora, form="ITR", ref=date(2025, 6, 30), version=1, account="3.11", value="8000000", start=date(2025, 4, 1), end=date(2025, 6, 30)),
        _row(cia, agora, form="ITR", ref=date(2025, 9, 30), version=1, account="3.01", value="370178000", start=date(2025, 1, 1), end=date(2025, 9, 30)),
        _row(cia, agora, form="ITR", ref=date(2025, 9, 30), version=1, account="3.01", value="127906000", start=date(2025, 7, 1), end=date(2025, 9, 30)),
        _row(cia, agora, form="ITR", ref=date(2025, 9, 30), version=1, account="3.01", value="360000000", order="PENÚLTIMO", start=date(2024, 1, 1), end=date(2024, 9, 30)),
        _row(cia, agora, form="ITR", ref=date(2025, 9, 30), version=1, account="3.01", value="120000000", order="PENÚLTIMO", start=date(2024, 7, 1), end=date(2024, 9, 30)),
        _row(cia, agora, form="ITR", ref=date(2025, 9, 30), version=1, account="3.11", value="24000000", start=date(2025, 1, 1), end=date(2025, 9, 30)),
        _row(cia, agora, form="ITR", ref=date(2025, 9, 30), version=1, account="3.11", value="7000000", start=date(2025, 7, 1), end=date(2025, 9, 30)),
        _row(cia, agora, form="ITR", ref=date(2024, 9, 30), version=1, account="3.01", value="120000000", start=date(2024, 7, 1), end=date(2024, 9, 30)),
        _row(cia, agora, form="ITR", ref=date(2024, 9, 30), version=1, account="3.11", value="18000000", start=date(2024, 7, 1), end=date(2024, 9, 30)),
    ]
    db.add_all(rows)

    db.add(
        IpeDocumento(
            companhia_id=cia.id,
            cnpj_companhia=cia.cnpj_companhia,
            codigo_cvm=cia.codigo_cvm,
            data_referencia=date(2025, 9, 30),
            versao=1,
            data_entrega=date(2025, 11, 20),
            categoria="Fato Relevante",
            tipo="Comunicado",
            assunto="Atualização operacional",
            link_download="https://dados.cvm.gov.br/ipe/2025-11-20.pdf",
            arquivo_origem="ipe.csv",
            hash_origem="ipe-1",
            ano_origem=2025,
            criado_em=agora,
            sincronizado_em=agora,
            alterado_em=agora,
        )
    )
    db.add(
        VlmoConsolidado(
            companhia_id=cia.id,
            cnpj_companhia=cia.cnpj_companhia,
            data_referencia=date(2025, 9, 30),
            versao=1,
            tipo_operacao="COMPRA",
            tipo_ativo="AÇÕES",
            quantidade=10000,
            preco_unitario=Decimal("12.00"),
            volume=Decimal("120000.00"),
            tipo_cargo="Diretor",
            data_movimentacao=date(2025, 10, 10),
            indice_ocorrencia=1,
            arquivo_origem="vlmo.csv",
            hash_origem="vlmo-1",
            ano_origem=2025,
            criado_em=agora,
            sincronizado_em=agora,
            alterado_em=agora,
        )
    )
    db.add_all(
        [
            CgvnDocumento(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                codigo_cvm=cia.codigo_cvm,
                nome_companhia=cia.denominacao_social,
                data_referencia=date(2024, 12, 31),
                data_entrega=date(2025, 3, 20),
                data_inicio_exercicio_social=date(2024, 1, 1),
                data_fim_exercicio_social=date(2024, 12, 31),
                id_documento=7001,
                versao=1,
                link_download="https://dados.cvm.gov.br/cgvn/2024-v1.zip",
                categoria="CGVN",
                motivo_reapresentacao=None,
                arquivo_origem="cgvn.csv",
                ano_origem=2024,
                linha_origem=1,
                hash_origem="cgvn-2024-v1",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
            CgvnDocumento(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                codigo_cvm=cia.codigo_cvm,
                nome_companhia=cia.denominacao_social,
                data_referencia=date(2025, 12, 31),
                data_entrega=date(2026, 3, 21),
                data_inicio_exercicio_social=date(2025, 1, 1),
                data_fim_exercicio_social=date(2025, 12, 31),
                id_documento=7002,
                versao=2,
                link_download="https://dados.cvm.gov.br/cgvn/2025-v2.zip",
                categoria="CGVN",
                motivo_reapresentacao="Atualização de práticas",
                arquivo_origem="cgvn.csv",
                ano_origem=2025,
                linha_origem=1,
                hash_origem="cgvn-2025-v2",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
            CgvnPratica(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                nome_companhia=cia.denominacao_social,
                data_referencia=date(2024, 12, 31),
                id_documento=7001,
                versao=1,
                id_item="1.1",
                pratica_recomendada="Prática 1",
                pratica_adotada="SIM",
                capitulo="1",
                principio="A",
                explicacao=None,
                arquivo_origem="cgvn_praticas.csv",
                ano_origem=2024,
                linha_origem=10,
                hash_origem="cgvn-pratica-2024-1",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
            CgvnPratica(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                nome_companhia=cia.denominacao_social,
                data_referencia=date(2024, 12, 31),
                id_documento=7001,
                versao=1,
                id_item="1.2",
                pratica_recomendada="Prática 2",
                pratica_adotada="NAO",
                capitulo="1",
                principio="B",
                explicacao="Explicação 2024",
                arquivo_origem="cgvn_praticas.csv",
                ano_origem=2024,
                linha_origem=11,
                hash_origem="cgvn-pratica-2024-2",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
            CgvnPratica(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                nome_companhia=cia.denominacao_social,
                data_referencia=date(2025, 12, 31),
                id_documento=7002,
                versao=2,
                id_item="1.1",
                pratica_recomendada="Prática 1",
                pratica_adotada="SIM",
                capitulo="1",
                principio="A",
                explicacao=None,
                arquivo_origem="cgvn_praticas.csv",
                ano_origem=2025,
                linha_origem=20,
                hash_origem="cgvn-pratica-2025-1",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
            CgvnPratica(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                nome_companhia=cia.denominacao_social,
                data_referencia=date(2025, 12, 31),
                id_documento=7002,
                versao=2,
                id_item="1.2",
                pratica_recomendada="Prática 2",
                pratica_adotada="SIM",
                capitulo="1",
                principio="B",
                explicacao=None,
                arquivo_origem="cgvn_praticas.csv",
                ano_origem=2025,
                linha_origem=21,
                hash_origem="cgvn-pratica-2025-2",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
            FreRemuneracaoTotalOrgao(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                data_referencia=date(2024, 12, 31),
                versao=1,
                id_documento=6001,
                nome_companhia=cia.denominacao_social,
                data_inicio_exercicio_social=date(2024, 1, 1),
                data_fim_exercicio_social=date(2024, 12, 31),
                total_remuneracao=Decimal("120000000"),
                orgao_administracao="Conselho de Administração",
                numero_membros=10,
                total_remuneracao_orgao=Decimal("120000000"),
                numero_membros_remunerados=10,
                arquivo_origem="fre_remuneracao.csv",
                ano_origem=2024,
                linha_origem=1,
                hash_origem="fre-rem-2024",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
            FreRemuneracaoTotalOrgao(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                data_referencia=date(2025, 12, 31),
                versao=2,
                id_documento=6002,
                nome_companhia=cia.denominacao_social,
                data_inicio_exercicio_social=date(2025, 1, 1),
                data_fim_exercicio_social=date(2025, 12, 31),
                total_remuneracao=Decimal("150000000"),
                orgao_administracao="Conselho de Administração",
                numero_membros=11,
                total_remuneracao_orgao=Decimal("150000000"),
                numero_membros_remunerados=11,
                arquivo_origem="fre_remuneracao.csv",
                ano_origem=2025,
                linha_origem=1,
                hash_origem="fre-rem-2025",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
            FreEmpregadoPosicaoGenero(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                data_referencia=date(2024, 12, 31),
                versao=1,
                id_documento=6101,
                nome_companhia=cia.denominacao_social,
                posicao="Consolidado",
                quantidade_feminino=12000,
                quantidade_masculino=28000,
                quantidade_nao_binario=100,
                quantidade_outros=50,
                quantidade_sem_resposta=20,
                arquivo_origem="fre_empregados.csv",
                ano_origem=2024,
                linha_origem=1,
                hash_origem="fre-emp-2024",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
            FreEmpregadoPosicaoGenero(
                companhia_id=cia.id,
                cnpj_companhia=cia.cnpj_companhia,
                data_referencia=date(2025, 12, 31),
                versao=2,
                id_documento=6102,
                nome_companhia=cia.denominacao_social,
                posicao="Consolidado",
                quantidade_feminino=12500,
                quantidade_masculino=28200,
                quantidade_nao_binario=120,
                quantidade_outros=60,
                quantidade_sem_resposta=25,
                arquivo_origem="fre_empregados.csv",
                ano_origem=2025,
                linha_origem=1,
                hash_origem="fre-emp-2025",
                criado_em=agora,
                sincronizado_em=agora,
                alterado_em=agora,
            ),
        ]
    )

    db.commit()
    return cia


def _materializacao_execucao(
    cia: Companhia,
    *,
    status: str,
    escopo: str = "consolidated",
    source: str = "post_ingestion",
    materialization_mode: str = "full",
    invalidated_from: date | None = None,
    campanha_id: uuid.UUID | None = None,
    campanha_item_id: uuid.UUID | None = None,
    chunk_execucao_id: uuid.UUID | None = None,
    queue_name: str | None = None,
    task_id: str | None = None,
    position_in_chunk: int | None = None,
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
    updated_at: datetime | None = None,
    coverage_complete: bool = False,
    summary: dict[str, object] | None = None,
) -> AnaliseMaterializacaoExecucao:
    agora = datetime.now(UTC)
    return AnaliseMaterializacaoExecucao(
        id=uuid.uuid4(),
        companhia_id=cia.id,
        codigo_cvm=cia.codigo_cvm,
        escopo=escopo,
        calculation_version="2026.4",
        status=status,
        coverage_complete=coverage_complete,
        source=source,
        materialization_mode=materialization_mode,
        invalidated_from=invalidated_from,
        campanha_id=campanha_id,
        campanha_item_id=campanha_item_id,
        chunk_execucao_id=chunk_execucao_id,
        queue_name=queue_name,
        task_id=task_id,
        position_in_chunk=position_in_chunk,
        summary=summary or {},
        started_at=started_at or agora,
        finished_at=finished_at,
        created_at=agora,
        updated_at=updated_at or started_at or agora,
    )


def _materializacao_campanha(
    *,
    source: str = "post_ingestion",
    status: str = "running",
    chunk_size: int = 25,
    started_at: datetime | None = None,
    updated_at: datetime | None = None,
    total_items: int = 0,
    pending_items: int = 0,
    running_items: int = 0,
    success_items: int = 0,
    failed_items: int = 0,
    skipped_items: int = 0,
    summary: dict[str, object] | None = None,
) -> AnaliseMaterializacaoCampanha:
    agora = datetime.now(UTC)
    return AnaliseMaterializacaoCampanha(
        source=source,
        status=status,
        chunk_size=chunk_size,
        total_items=total_items,
        pending_items=pending_items,
        running_items=running_items,
        success_items=success_items,
        failed_items=failed_items,
        skipped_items=skipped_items,
        summary=summary or {},
        started_at=started_at,
        updated_at=updated_at or agora,
    )


def _materializacao_campanha_item(
    campanha: AnaliseMaterializacaoCampanha,
    cia: Companhia,
    *,
    escopo: str,
    status: str,
    ordem: int,
    invalidated_from: date | None = None,
    chunk_execucao_id: uuid.UUID | None = None,
    started_at: datetime | None = None,
) -> AnaliseMaterializacaoCampanhaItem:
    agora = datetime.now(UTC)
    return AnaliseMaterializacaoCampanhaItem(
        campanha_id=campanha.id,
        codigo_cvm=cia.codigo_cvm,
        companhia_id=cia.id,
        escopo=escopo,
        status=status,
        ordem=ordem,
        invalidated_from=invalidated_from,
        chunk_execucao_id=chunk_execucao_id,
        started_at=started_at,
        updated_at=agora,
    )


def _materializacao_chunk_execucao(
    campanha: AnaliseMaterializacaoCampanha,
    *,
    status: str,
    lease_expires_at: datetime | None = None,
    heartbeat_at: datetime | None = None,
    item_count: int = 1,
    processed_items: int = 0,
    success_items: int = 0,
    failed_items: int = 0,
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> AnaliseMaterializacaoChunkExecucao:
    agora = datetime.now(UTC)
    return AnaliseMaterializacaoChunkExecucao(
        campanha_id=campanha.id,
        status=status,
        lease_owner="celery-task-id",
        lease_expires_at=lease_expires_at,
        heartbeat_at=heartbeat_at,
        item_count=item_count,
        processed_items=processed_items,
        success_items=success_items,
        failed_items=failed_items,
        summary={},
        started_at=started_at,
        finished_at=finished_at,
        updated_at=updated_at or agora,
    )


def test_metricas_catalogo(client: TestClient) -> None:
    resp = client.get("/analise/metricas")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["calculation_version"] == "2026.4"
    margem = next(item for item in payload["metricas"] if item["id"] == "margem_liquida")
    assert margem["type"] == "ratio"
    assert margem["unit"] == "ratio"
    assert margem["formula"] == "lucro_liquido / receita_liquida"
    metric_ids = {item["id"] for item in payload["metricas"]}
    assert {"lucro_liquido_controladora", "margem_liquida_controladora", "capex_receita", "giro_ativo"}.issubset(metric_ids)


def test_analise_manifesto(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["companhia"]["codigo_cvm"] == 9512
    assert payload["contexto_padrao"]["periodo_id"] == "FY2025"
    assert payload["qualidade"]["restatements"] == 1
    assert payload["resolution"]["mode"] == "runtime_fallback"
    assert payload["links"]["series"] == "/analise/companhias/9512/series"
    assert any(periodo["period_id"] == "2025-Q3" for periodo in payload["periodos_disponiveis"])
    availability = {item["metric_id"]: item["period_ids"] for item in payload["periodos_disponiveis_por_metrica"]}
    assert "FY2025" in availability["receita_liquida"]


def test_analise_coverage_explica_raw_vs_canonico(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)

    resp_runtime = client.get("/analise/companhias/9512/coverage?escopo=consolidated")
    assert resp_runtime.status_code == 200
    runtime_payload = resp_runtime.json()
    fy2025_runtime = next(item for item in runtime_payload["periodos"] if item["period_id"] == "FY2025")
    assert runtime_payload["resolution"]["mode"] == "runtime_fallback"
    assert fy2025_runtime["has_raw_data"] is True
    assert fy2025_runtime["has_canonical_context"] is False
    assert fy2025_runtime["has_series"] is False

    execucao = materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")
    assert execucao.status == "success"

    resp_canonical = client.get("/analise/companhias/9512/coverage?escopo=consolidated")
    assert resp_canonical.status_code == 200
    canonical_payload = resp_canonical.json()
    fy2025 = next(item for item in canonical_payload["periodos"] if item["period_id"] == "FY2025")
    assert canonical_payload["resolution"]["mode"] == "canonical"
    assert fy2025["has_raw_data"] is True
    assert fy2025["has_canonical_context"] is True
    assert fy2025["has_series"] is True
    assert "receita_liquida" in fy2025["metrics_available"]
    assert fy2025["latest_execution_id"] == str(execucao.id)


def test_analise_series_diagnostico_retorna_lacunas_por_periodo(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get(
        "/analise/companhias/9512/series/diagnostico?metricas=receita_liquida,liquidez_corrente&periodicidade=annual&base_periodo=fy&horizonte_anos=5"
    )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["requested_metrics"] == ["receita_liquida", "liquidez_corrente"]
    assert "FY2025" in payload["candidate_periods"]
    assert "FY2025" in payload["returned_periods"]
    assert "unavailable_reasons" in payload
    assert all("materialization_mismatch" in item for item in payload["rejected_periods"])


def test_analise_series_diagnostico_explica_fatos_canonicos_ausentes(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    execucao = materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")
    assert execucao.status == "success"
    db_session.execute(
        delete(AnaliseFatoRevision).where(
            AnaliseFatoRevision.codigo_cvm == cia.codigo_cvm,
            AnaliseFatoRevision.escopo == "consolidated",
            AnaliseFatoRevision.fiscal_year.in_([2021, 2022, 2023]),
        )
    )
    db_session.commit()

    series = client.get(
        "/analise/companhias/9512/series?metricas=receita_liquida,ebitda,lucro_liquido&periodicidade=annual&base_periodo=fy&horizonte_anos=5"
    )
    assert series.status_code == 200
    series_periods = {item["period_id"] for item in series.json()["observacoes"]}
    assert series_periods == {"FY2024", "FY2025"}

    diagnostico = client.get(
        "/analise/companhias/9512/series/diagnostico?metricas=receita_liquida,ebitda,lucro_liquido&periodicidade=annual&base_periodo=fy&horizonte_anos=5"
    )
    assert diagnostico.status_code == 200
    payload = diagnostico.json()
    rejected = {item["period_id"]: item for item in payload["rejected_periods"]}
    assert {"FY2021", "FY2022", "FY2023"}.issubset(rejected)
    fy2023 = rejected["FY2023"]
    assert fy2023["has_raw_data"] is True
    assert fy2023["has_canonical_context"] is True
    assert fy2023["has_canonical_facts"] is False
    assert fy2023["has_materialized_metrics"] is False
    assert fy2023["metrics_count"] == 0
    assert fy2023["unavailable_count"] == 0
    reason_by_metric = {item["metric_id"]: item for item in fy2023["metric_reasons"]}
    assert reason_by_metric["receita_liquida"]["reason_code"] == "CANONICAL_FACTS_MISSING"
    assert reason_by_metric["receita_liquida"]["layer"] == "canonical_fact"
    assert reason_by_metric["receita_liquida"]["remediation_code"] == "RUN_MATERIALIZATION"


def test_analise_coverage_e_diagnostico_usam_mesma_janela(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")

    coverage = client.get(
        "/analise/companhias/9512/coverage?escopo=consolidated&periodicidade=annual&base_periodo=fy&horizonte_anos=3"
    )
    diagnostico = client.get(
        "/analise/companhias/9512/series/diagnostico?metricas=receita_liquida&periodicidade=annual&base_periodo=fy&escopo=consolidated&horizonte_anos=3"
    )

    assert coverage.status_code == 200
    assert diagnostico.status_code == 200
    coverage_periods = [item["period_id"] for item in coverage.json()["periodos"]]
    diag_periods = diagnostico.json()["candidate_periods"]
    assert set(coverage_periods) == set(diag_periods)
    assert all(item["periodicidade"] == "annual" and item["base_periodo"] == "fy" for item in coverage.json()["periodos"])


def test_analise_series_annual_selects_latest_current_exercise(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/series?metricas=receita_liquida&periodicidade=annual&base_periodo=fy")
    assert resp.status_code == 200
    payload = resp.json()

    fy2025 = next(obs for obs in payload["observacoes"] if obs["metric_id"] == "receita_liquida" and obs["period_id"] == "FY2025")
    assert fy2025["value"] == "497549000000"
    assert fy2025["form"] == "DFP"
    assert fy2025["version"] == 2
    assert fy2025["provenance"][0]["order"] == "ÚLTIMO"


def test_analise_series_annual_history_respects_horizonte_anos(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/series?metricas=receita_liquida&periodicidade=annual&base_periodo=fy&horizonte_anos=5")
    assert resp.status_code == 200
    payload = resp.json()

    period_ids = [obs["period_id"] for obs in payload["observacoes"] if obs["metric_id"] == "receita_liquida"]
    assert payload["horizonte_anos"] == 5
    assert period_ids == ["FY2021", "FY2022", "FY2023", "FY2024", "FY2025"]


def test_analise_series_quarterly_prefers_direct_quarter_over_ytd(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/series?metricas=receita_liquida&periodicidade=quarterly&base_periodo=quarter")
    assert resp.status_code == 200
    payload = resp.json()

    q3 = next(obs for obs in payload["observacoes"] if obs["metric_id"] == "receita_liquida" and obs["period_id"] == "2025-Q3")
    assert q3["value"] == "127906000000"
    assert q3["value_source"] == "reported"
    assert q3["form"] == "ITR"
    assert q3["start_date"] == "2025-07-01"
    assert q3["end_date"] == "2025-09-30"


def test_analise_series_q4_derives_from_dfp_minus_q3_ytd(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/series?metricas=receita_liquida&periodicidade=quarterly&base_periodo=quarter")
    assert resp.status_code == 200
    payload = resp.json()

    q4 = next(obs for obs in payload["observacoes"] if obs["metric_id"] == "receita_liquida" and obs["period_id"] == "2025-Q4")
    assert q4["value"] == "127371000000"
    assert q4["value_source"] == "derived_from_dfp_minus_ytd"
    assert q4["form"] == "DERIVED"
    assert len(q4["provenance"]) == 2


def test_analise_comparacoes_marks_qoq_unavailable_for_ytd_flow(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/comparacoes?metricas=receita_liquida&periodicidade=quarterly&base_periodo=ytd")
    assert resp.status_code == 200
    payload = resp.json()

    q3_qoq = next(
        item
        for item in payload["comparacoes"]
        if item["metric_id"] == "receita_liquida" and item["period_id"] == "2025-YTDQ3" and item["comparison_kind"] == "QoQ"
    )
    assert q3_qoq["status"] == "unavailable"
    assert q3_qoq["reason_code"] == "QOQ_NOT_SUPPORTED_FOR_YTD_FLOW"


def test_analise_comparacoes_base100_exposes_metric_and_comparison_units(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/comparacoes?metricas=receita_liquida&periodicidade=annual&base_periodo=fy&tipos=BASE100&horizonte_anos=5")
    assert resp.status_code == 200
    payload = resp.json()

    item = next(
        comp
        for comp in payload["comparacoes"]
        if comp["metric_id"] == "receita_liquida" and comp["period_id"] == "FY2025" and comp["comparison_kind"] == "BASE100"
    )
    assert payload["horizonte_anos"] == 5
    assert item["metric_unit"] == "BRL"
    assert item["comparison_unit"] == "index"
    assert item["current_value"] == "497549000000"
    assert item["comparable_value"] == "390000000000"


def test_analise_series_supports_derived_financial_metrics(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get(
        "/analise/companhias/9512/series?metricas=ebitda,caixa_livre,divida_bruta,divida_liquida,alavancagem,conversao_lucro_caixa&periodicidade=annual&base_periodo=fy&horizonte_anos=2"
    )
    assert resp.status_code == 200
    payload = resp.json()

    by_metric_period = {(obs["metric_id"], obs["period_id"]): obs for obs in payload["observacoes"]}
    assert by_metric_period[("ebitda", "FY2025")]["value"] == "99000000000"
    assert by_metric_period[("caixa_livre", "FY2025")]["value"] == "55000000000"
    assert by_metric_period[("divida_bruta", "FY2025")]["value"] == "124000000000"
    assert by_metric_period[("divida_liquida", "FY2025")]["value"] == "90000000000"
    assert by_metric_period[("alavancagem", "FY2025")]["value"] == "0.9090909090909090909090909091"
    assert by_metric_period[("conversao_lucro_caixa", "FY2025")]["value"] == "2.572178477690288713910761155"


def test_analise_restatements_reports_changed_accounts(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/restatements")
    assert resp.status_code == 200
    payload = resp.json()

    assert len(payload["restatements"]) == 1
    item = payload["restatements"][0]
    assert item["form"] == "DFP"
    assert item["period_id"] == "FY2025"
    account = next(
        changed for changed in item["changed_accounts"] if changed["account_code"] == "3.01" and changed["order"] == "ÚLTIMO"
    )
    assert account["before_value"] == "490829000000"
    assert account["after_value"] == "497549000000"
    assert account["absolute_change"] == "6720000000"


def test_analise_eventos_returns_structured_timeline(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/eventos")
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["companhia"]["codigo_cvm"] == 9512
    families = {evento["family"] for evento in payload["eventos"]}
    assert "IPE" in families
    assert "VLMO" in families
    assert all(evento["event_id"] for evento in payload["eventos"])


def test_analise_governanca_returns_temporal_contract(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/governanca?horizonte_anos=2")
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["horizonte_anos"] == 2
    ratio_2025 = next(obs for obs in payload["observacoes"] if obs["metric_id"] == "governanca_praticas_adotadas_ratio" and obs["period_id"] == "FY2025")
    explicacoes_2024 = next(obs for obs in payload["observacoes"] if obs["metric_id"] == "governanca_praticas_com_explicacao" and obs["period_id"] == "FY2024")
    assert ratio_2025["value"] == "1"
    assert ratio_2025["restated"] is True
    assert explicacoes_2024["value"] == "1"


def test_analise_pessoas_returns_temporal_contract(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/pessoas?horizonte_anos=2")
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["horizonte_anos"] == 2
    remuneracao_2025 = next(obs for obs in payload["observacoes"] if obs["metric_id"] == "pessoas_remuneracao_total_orgao" and obs["period_id"] == "FY2025")
    empregados_2025 = next(obs for obs in payload["observacoes"] if obs["metric_id"] == "pessoas_empregados_total" and obs["period_id"] == "FY2025")
    assert remuneracao_2025["value"] == "150000000"
    assert remuneracao_2025["restated"] is True
    assert empregados_2025["value"] == "40905"


def test_analise_brief_returns_reference_periods_and_metrics(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    resp = client.get("/analise/companhias/9512/brief?metricas=receita_liquida,lucro_liquido")
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["periodos_referencia"]["quarter_current"] == "2025-Q4"
    assert payload["periodos_referencia"]["quarter_previous"] == "2025-Q3"
    assert payload["periodos_referencia"]["quarter_yoy"] == "2024-Q4"
    assert payload["periodos_referencia"]["fy_current"] == "FY2025"
    assert payload["periodos_referencia"]["fy_previous"] == "FY2024"
    assert any(obs["period_id"] == "FY2025" for obs in payload["metricas"])
    assert any(comp["period_id"] == "FY2025" for comp in payload["comparacoes"])



def test_analise_removed_endpoints_return_404(client: TestClient, db_session: Session) -> None:
    _seed_analise_v2(db_session)

    for path in (
        "/companhias/9512/analise/v2",
        "/companhias/9512/analise/v2/series",
        "/companhias/9512/analise/v2/comparacoes",
        "/companhias/9512/analise/v2/qualidade",
        "/companhias/9512/analise/v2/sinais",
        "/companhias/9512/analise/v2/eventos",
        "/companhias/9512/analise/v2/restatements",
        "/companhias/9512/analise",
        "/companhias/9512/analise/overview",
        "/companhias/9512/analise/financeiro",
        "/companhias/9512/analise/comparativo?ano_base=2025&ano_comparacao=2024",
        "/companhias/9512/analise/eventos",
        "/companhias/9512/analise/pessoas-remuneracao",
        "/companhias/9512/analise/mercado-insiders",
    ):
        resp = client.get(path)
        assert resp.status_code == 404


def test_analise_series_reads_from_canonical_materialization(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    execucao = materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")
    assert execucao.status == "success"

    db_session.query(DemonstracaoFinanceira).delete()
    db_session.query(DocumentoFinanceiro).delete()
    db_session.commit()

    resp = client.get("/analise/companhias/9512/series?metricas=receita_liquida&periodicidade=annual&base_periodo=fy")
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["resolution"]["mode"] == "canonical"
    assert payload["resolution"]["materialization_execution_id"] == str(execucao.id)
    fy2025 = next(obs for obs in payload["observacoes"] if obs["metric_id"] == "receita_liquida" and obs["period_id"] == "FY2025")
    assert fy2025["value"] == "497549000000"


def test_analise_series_coverage_diagnostico_e_repair_sao_consistentes_para_periodos_materializados(
    client: TestClient,
    db_session: Session,
) -> None:
    cia = _seed_analise_v2(db_session)
    execucao = materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")
    assert execucao.status == "success"

    params = "periodicidade=annual&base_periodo=fy&escopo=consolidated&horizonte_anos=20"
    coverage = client.get(f"/analise/companhias/9512/coverage?{params}")
    series = client.get(f"/analise/companhias/9512/series?{params}")
    diagnostico = client.get(f"/analise/companhias/9512/series/diagnostico?metricas=receita_liquida&{params}")
    repair = client.post(
        "/analise/materializacoes/companhias/9512/repair",
        headers=_ops_headers(client),
        json={
            "escopo": "consolidated",
            "period_ids": ["FY2021"],
            "metricas": ["receita_liquida"],
            "mode": "missing_only",
        },
    )

    assert coverage.status_code == 200
    assert series.status_code == 200
    assert diagnostico.status_code == 200
    assert repair.status_code == 200

    coverage_by_period = {item["period_id"]: item for item in coverage.json()["periodos"]}
    for period_id in ["FY2021", "FY2022", "FY2023", "FY2024", "FY2025"]:
        assert coverage_by_period[period_id]["has_series"] is True
        assert coverage_by_period[period_id]["metrics_count"] > 0

    series_periods = {item["period_id"] for item in series.json()["observacoes"]}
    assert {"FY2021", "FY2022", "FY2023", "FY2024", "FY2025"}.issubset(series_periods)
    assert any(item["period_id"] == "FY2021" and item["metric_id"] == "receita_liquida" for item in series.json()["observacoes"])

    repair_payload = repair.json()
    assert repair_payload["status"] == "rejected"
    assert repair_payload["rejected_items"][0]["period_id"] == "FY2021"
    assert repair_payload["rejected_items"][0]["reason_code"] == "NO_MISSING_METRICS"

    rejected_by_period = {item["period_id"]: item for item in diagnostico.json()["rejected_periods"]}
    assert "FY2021" not in rejected_by_period
    assert all(
        reason["reason_code"] != "MATERIALIZATION_MISSING" and reason["remediation_code"] != "RUN_MATERIALIZATION"
        for item in diagnostico.json()["rejected_periods"]
        for reason in item["metric_reasons"]
    )


def test_materializar_analise_companhia_pula_cancelada_por_padrao(db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    cia.situacao_registro = "CANCELADA"
    db_session.commit()

    execucao = materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")

    assert execucao.status == "success"
    assert execucao.coverage_complete is False
    assert execucao.summary is not None
    assert execucao.summary["skipped_reason"] == "COMPANY_NOT_ACTIVE"
    assert execucao.summary["company_status"] == "CANCELADA"


def test_materializar_analise_companhia_nao_permite_bypass_para_cancelada(db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    cia.situacao_registro = "CANCELADA"
    db_session.commit()

    execucao = materializar_analise_companhia(
        db_session,
        cia,
        scope="consolidated",
        source="test",
        incluir_canceladas=True,
    )

    assert execucao.status == "success"
    assert execucao.coverage_complete is False
    assert execucao.summary is not None
    assert execucao.summary["skipped_reason"] == "COMPANY_NOT_ACTIVE"
    assert execucao.summary["company_status"] == "CANCELADA"
    assert int(execucao.summary["knowledge_dates"]) == 0


def test_analise_series_as_of_uses_canonical_timeline(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")

    db_session.query(DemonstracaoFinanceira).delete()
    db_session.query(DocumentoFinanceiro).delete()
    db_session.commit()

    resp = client.get(
        "/analise/companhias/9512/series?metricas=receita_liquida&periodicidade=annual&base_periodo=fy&as_of=2026-03-05"
    )
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["resolution"]["mode"] == "canonical"
    fy2025 = next(obs for obs in payload["observacoes"] if obs["metric_id"] == "receita_liquida" and obs["period_id"] == "FY2025")
    assert fy2025["value"] == "490829000000"
    assert fy2025["version"] == 1


def test_matrix_uses_canonical_series_and_revalidates_cached_generation(
    client: TestClient, db_session: Session, monkeypatch: MonkeyPatch
) -> None:
    cia = _seed_analise_v2(db_session)
    path = "/analise/companhias/9512/series/matriz"
    params = {"as_of": "2026-03-05"}
    assert client.get(path, params=params).json()["status"] == "not_materialized"
    execution = materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")
    cached: dict[str, str] = {}

    def save(key: str, value: str, ttl: int) -> bool:
        assert ttl == 1800
        cached[key] = value
        return True

    monkeypatch.setattr(matrix_api._cache, "get", cached.get)
    monkeypatch.setattr(matrix_api._cache, "set", save)
    monkeypatch.setattr(matrix_api._cache, "acquire_lock", lambda *_: "owner")
    monkeypatch.setattr(matrix_api._cache, "release_lock", lambda *_: None)
    initial = client.get(path, params=params)
    assert initial.status_code == 200
    payload = initial.json()
    assert payload["generation"] == str(execution.id)
    row = next(row for row in payload["rows"] if row["period_id"] == "FY2025")
    assert row["cells"]["receita_liquida"]["value"] == "490829000000"
    assert row["cells"]["receita_liquida"]["evidence"][0]["version"] == 1
    assert payload["averages"]["full"]["receita_liquida"]["count"] >= 1
    newer = client.get(path, params={"as_of": "2026-04-01"})
    assert newer.json()["rows"][0]["cells"]["receita_liquida"]["value"] == "497549000000"
    assert newer.headers["etag"] != initial.headers["etag"]
    assert client.get(path, params={**params, "escopo": "individual"}).json()["status"] == "not_materialized"
    new_generation = materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")
    assert client.get(path, params=params, headers={"If-None-Match": initial.headers["etag"]}).json()["generation"] == str(new_generation.id)
    latest = client.get(path, params=params)

    def unexpected_build(*args: object) -> None:
        raise AssertionError("Redis hits must not rebuild the matrix")

    monkeypatch.setattr(matrix_api, "build_canonical_matrix", unexpected_build)
    conditional = client.get(path, params=params, headers={"If-None-Match": latest.headers["etag"]})
    assert conditional.status_code == 304
    assert conditional.content == b""
    assert conditional.headers["x-analise-source"] == "redis_cache"


def _enable_projection(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "analise_matriz_projection_write_enabled", True)
    monkeypatch.setattr(get_settings(), "analise_matriz_projection_read_enabled", True)
    monkeypatch.setattr(projection, "signal_projection_dispatch", lambda: None)


def _exercise_projection_jobs(db: Session, monkeypatch: MonkeyPatch) -> None:
    _enable_projection(monkeypatch)
    company = _seed_analise_v2(db)
    key = projection.scope_key(9512, "consolidated")
    today = datetime.now(projection.SAO_PAULO).date()
    first_id = materializar_analise_companhia(db, company, source="test").id
    token = projection.claim_batch(db, datetime.now(UTC))
    assert token is not None
    db.commit()
    assert projection.claim_batch(db, datetime.now(UTC)) is None
    db.rollback()

    second_id = materializar_analise_companhia(db, company, source="test").id
    pending = db.get(MatrixProjectionJob, key, populate_existing=True)
    assert pending is not None and pending.generation == second_id
    db.rollback()
    assert projection.build_and_publish(db, key, token, first_id, today) == "superseded"
    db.rollback()
    assert projection.build_and_publish(db, key, token, second_id, today) == "published"
    db.rollback()
    assert db.scalars(select(MatrixProjection)).all() == []
    db.rollback()

    assert projection.build_and_publish(db, key, token, second_id, today) == "published"
    projection.release_batch(db, token)
    db.commit()
    before = {row.periodicidade: (row.content_hash, row.published_at) for row in db.scalars(select(MatrixProjection))}
    assert set(before) == {"annual", "quarterly"}
    third = materializar_analise_companhia(db, company, source="test")
    token = projection.claim_batch(db, datetime.now(UTC))
    assert token is not None
    db.commit()
    assert projection.build_and_publish(db, key, token, third.id, today) == "verified"
    projection.release_batch(db, token)
    db.commit()
    rows = db.scalars(select(MatrixProjection).execution_options(populate_existing=True)).all()
    assert {row.generation for row in rows} == {third.id}
    assert {row.periodicidade: (row.content_hash, row.published_at) for row in rows} == before
    assert projection.claim_batch(db, datetime.now(UTC)) is None


def test_matrix_projection_defers_a_known_future_transition(db_session: Session, monkeypatch: MonkeyPatch) -> None:
    _enable_projection(monkeypatch)
    company = _seed_analise_v2(db_session)
    today = datetime.now(projection.SAO_PAULO).date()
    tomorrow = today + timedelta(days=1)
    generation = materializar_analise_companhia(db_session, company, source="test").id
    context = db_session.scalar(select(AnaliseContextoRevision).where(
        AnaliseContextoRevision.codigo_cvm == 9512, AnaliseContextoRevision.known_to.is_(None),
    ))
    assert context is not None
    context.known_to = tomorrow
    db_session.commit()
    token = projection.claim_batch(db_session, datetime.now(UTC))
    assert token is not None
    db_session.commit()
    key = projection.scope_key(9512, "consolidated")
    assert projection.build_and_publish(db_session, key, token, generation, today) == "published"
    projection.release_batch(db_session, token)
    db_session.commit()
    rows = db_session.scalars(select(MatrixProjection)).all()
    assert len(rows) == 2 and all(row.valid_until == tomorrow for row in rows)
    job = db_session.get(MatrixProjectionJob, key)
    assert job is not None and job.ready_at is not None
    assert job.ready_at.replace(tzinfo=UTC).astimezone(projection.SAO_PAULO).date() == tomorrow
    assert projection.claim_batch(db_session, datetime.now(UTC)) is None
    assert projection.claim_batch(db_session, job.ready_at.replace(tzinfo=UTC)) is not None


def test_matrix_projection_recovers_commit_and_fences_older_work(db_session: Session, monkeypatch: MonkeyPatch) -> None:
    _exercise_projection_jobs(db_session, monkeypatch)


def test_matrix_generation_and_outbox_roll_back_together(db_session: Session, monkeypatch: MonkeyPatch) -> None:
    _enable_projection(monkeypatch)
    company = _seed_analise_v2(db_session)
    initial = materializar_analise_companhia(db_session, company, source="test").id

    enqueue = projection.enqueue_generation

    def fail_before_commit(db: Session, execution: AnaliseMaterializacaoExecucao) -> bool:
        enqueue(db, execution)
        raise RuntimeError("publication aborted")

    monkeypatch.setattr(projection, "enqueue_generation", fail_before_commit)
    with pytest.raises(RuntimeError, match="publication aborted"):
        materializar_analise_companhia(db_session, company, source="test")
    job = db_session.get(MatrixProjectionJob, projection.scope_key(9512, "consolidated"))
    assert job is not None and job.generation == initial
    statuses = db_session.scalars(select(AnaliseMaterializacaoExecucao.status)).all()
    assert sorted(statuses) == ["failed", "success"]


def test_matrix_projection_dispatch_respects_pause_and_recovers_a_lost_batch(
    db_session: Session, monkeypatch: MonkeyPatch,
) -> None:
    _enable_projection(monkeypatch)
    monkeypatch.setattr(projection_worker, "signal_projection_dispatch", lambda: None)
    monkeypatch.setattr(
        projection_worker, "SessionLocal",
        sessionmaker(bind=db_session.get_bind(), autoflush=False, expire_on_commit=False),
    )
    company = _seed_analise_v2(db_session)
    materializar_analise_companhia(db_session, company, source="test")
    control = db_session.get(AnaliseMaterializacaoControle, 1)
    if control is None:
        control = AnaliseMaterializacaoControle(id=1, mode="paused")
        db_session.add(control)
    control.mode = "paused"
    db_session.commit()
    delivered: list[str] = []

    def send(*, args: tuple[str], expires: int, retry: bool) -> None:
        assert expires > 0 and not retry
        delivered.append(args[0])

    projection_worker.dispatch_batch(send)
    assert delivered == []
    control.mode = "auto"
    db_session.commit()
    projection_worker.dispatch_batch(send)
    assert len(delivered) == 1
    key = projection.scope_key(9512, "consolidated")
    job = db_session.get(MatrixProjectionJob, key, populate_existing=True)
    assert job is not None
    job.leased_until = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()
    projection_worker.dispatch_batch(send)
    assert len(delivered) == 2 and delivered[0] != delivered[1]
    projection_worker.run_batch(uuid.UUID(delivered[0]))
    assert db_session.scalars(select(MatrixProjection)).all() == []
    db_session.rollback()
    projection_worker.run_batch(uuid.UUID(delivered[1]))
    assert len(db_session.scalars(select(MatrixProjection)).all()) == 2


def test_matrix_projection_postgres(monkeypatch: MonkeyPatch) -> None:
    url = os.getenv("MATRIX_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("MATRIX_TEST_POSTGRES_URL must point to an isolated test database")
    engine = create_engine(url)
    schema = f"matrix_test_{uuid.uuid4().hex}"
    test_engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        Base.metadata.create_all(test_engine)
        with Session(test_engine, autoflush=False, expire_on_commit=False) as db:
            _exercise_projection_jobs(db, monkeypatch)
    finally:
        test_engine.dispose()
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        engine.dispose()


def test_matrix_projection_http_parity_and_conditional_reads(
    client: TestClient, db_session: Session, monkeypatch: MonkeyPatch,
) -> None:
    _enable_projection(monkeypatch)
    company = _seed_analise_v2(db_session)
    today = datetime.now(projection.SAO_PAULO).date()
    path = "/analise/companhias/9512/series/matriz"
    params = {"as_of": today.isoformat()}
    monkeypatch.setattr(matrix_api._cache, "get", lambda *_: None)
    monkeypatch.setattr(matrix_api._cache, "set", lambda *_: False)
    monkeypatch.setattr(matrix_api._cache, "acquire_lock", lambda *_: None)
    execution = materializar_analise_companhia(db_session, company, source="test")
    original = client.get(path, params=params)
    assert original.headers["X-Analise-Source"] == "canonical"
    token = projection.claim_batch(db_session, datetime.now(UTC))
    assert token is not None
    db_session.commit()
    key = projection.scope_key(9512, "consolidated")
    assert projection.build_and_publish(db_session, key, token, execution.id, today) == "published"
    db_session.commit()

    bind = db_session.get_bind()
    statements: list[str] = []

    def record_sql(*args: object) -> None:
        statements.append(str(args[2]))

    event.listen(bind, "before_cursor_execute", record_sql)
    try:
        projected = client.get(path, params=params)
        assert projected.json() == original.json()
        assert projected.headers["X-Analise-Source"] == "db_projection"
        assert projected.headers["ETag"] == original.headers["ETag"]
        assert not any("analise_fato_revisions" in query for query in statements)
        statements.clear()
        conditional = client.get(path, params=params, headers={"If-None-Match": projected.headers["ETag"]})
        assert conditional.status_code == 304 and not conditional.content
        assert not any("analise_matriz_projecoes.payload" in query for query in statements)
        historical = client.get(path, params={"as_of": "2026-03-05"})
        assert historical.headers["X-Analise-Source"] == "canonical"
    finally:
        event.remove(bind, "before_cursor_execute", record_sql)


def test_analise_series_incremental_materialization_preserves_canonical_equivalence(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    execucao_full = materializar_analise_companhia(db_session, cia, scope="consolidated", source="test")
    execucao_incremental = materializar_analise_companhia(
        db_session,
        cia,
        scope="consolidated",
        source="test",
        invalidated_from=date(2026, 3, 10),
    )

    assert execucao_full.materialization_mode == "full"
    assert execucao_incremental.materialization_mode == "incremental"
    assert execucao_incremental.invalidated_from == date(2026, 3, 10)

    resp_historico = client.get(
        "/analise/companhias/9512/series?metricas=receita_liquida&periodicidade=annual&base_periodo=fy&as_of=2026-03-05"
    )
    assert resp_historico.status_code == 200
    historico = resp_historico.json()
    historico_fy2025 = next(
        obs for obs in historico["observacoes"] if obs["metric_id"] == "receita_liquida" and obs["period_id"] == "FY2025"
    )
    assert historico["resolution"]["mode"] == "canonical"
    assert historico["resolution"]["materialization_execution_id"] == str(execucao_incremental.id)
    assert historico_fy2025["value"] == "490829000000"
    assert historico_fy2025["version"] == 1

    resp_atual = client.get(
        "/analise/companhias/9512/series?metricas=receita_liquida&periodicidade=annual&base_periodo=fy&as_of=2026-03-10"
    )
    assert resp_atual.status_code == 200
    atual = resp_atual.json()
    atual_fy2025 = next(obs for obs in atual["observacoes"] if obs["metric_id"] == "receita_liquida" and obs["period_id"] == "FY2025")
    assert atual["resolution"]["mode"] == "canonical"
    assert atual_fy2025["value"] == "497549000000"
    assert atual_fy2025["version"] == 2


def test_analise_materializacoes_list_and_detail(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    campanha = _materializacao_campanha(status="running", total_items=2, pending_items=1, running_items=1)
    db_session.add(campanha)
    db_session.flush()
    chunk = _materializacao_chunk_execucao(
        campanha,
        status="running",
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
        heartbeat_at=datetime.now(UTC),
        item_count=1,
        processed_items=0,
        success_items=0,
        failed_items=0,
        started_at=datetime.now(UTC),
    )
    db_session.add(chunk)
    db_session.flush()
    started_at = datetime.now(UTC) - timedelta(seconds=20)
    running = _materializacao_execucao(
        cia,
        status="running",
        materialization_mode="incremental",
        invalidated_from=date(2026, 3, 10),
        campanha_id=campanha.id,
        chunk_execucao_id=chunk.id,
        queue_name="analise_materializacao",
        position_in_chunk=1,
        started_at=started_at,
        updated_at=started_at,
        summary={
            "window_total_knowledge_dates": 2,
            "window_processed_knowledge_dates": 1,
            "inserted_context_revisions": 1,
            "inserted_fact_revisions": 4,
            "closed_context_revisions": 1,
            "closed_fact_revisions": 4,
            "deleted_future_context_revisions": 1,
            "deleted_future_fact_revisions": 4,
            "progress": {
                "total_knowledge_dates": 2,
                "processed_knowledge_dates": 1,
                "current_known_from": "2026-03-10",
                "progress_ratio": 0.5,
                "context_revisions": 2,
                "fact_revisions": 11,
            }
        },
    )
    finished = _materializacao_execucao(
        cia,
        status="success",
        campanha_id=campanha.id,
        chunk_execucao_id=chunk.id,
        started_at=started_at,
        finished_at=started_at,
        updated_at=started_at,
        coverage_complete=True,
        summary={
            "knowledge_dates": 10,
            "context_revisions": 3,
            "fact_revisions": 12,
            "progress": {
                "total_knowledge_dates": 10,
                "processed_knowledge_dates": 10,
                "current_known_from": "2025-12-31",
                "progress_ratio": 1.0,
                "context_revisions": 3,
                "fact_revisions": 12,
            },
        },
    )
    db_session.add_all([running, finished])
    db_session.commit()

    resp = client.get("/analise/materializacoes?status=running")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["resumo"]["running"] == 1
    assert payload["resumo"]["total"] == 1
    assert payload["dados"][0]["id"] == str(running.id)
    assert payload["dados"][0]["materialization_mode"] == "incremental"
    assert payload["dados"][0]["invalidated_from"] == "2026-03-10"
    assert payload["dados"][0]["campanha_id"] == str(campanha.id)
    assert payload["dados"][0]["chunk_execucao_id"] == str(chunk.id)
    assert payload["dados"][0]["queue_name"] == "analise_materializacao"
    assert payload["dados"][0]["window_total_knowledge_dates"] == 2
    assert payload["dados"][0]["inserted_fact_revisions"] == 4
    assert payload["dados"][0]["progress"]["processed_knowledge_dates"] == 1
    assert payload["dados"][0]["estimated_remaining_seconds"] is not None

    detalhe = client.get(f"/analise/materializacoes/{running.id}")
    assert detalhe.status_code == 200
    detalhe_payload = detalhe.json()
    assert detalhe_payload["id"] == str(running.id)
    assert detalhe_payload["materialization_mode"] == "incremental"
    assert detalhe_payload["campanha_id"] == str(campanha.id)
    assert detalhe_payload["chunk_execucao_id"] == str(chunk.id)
    assert detalhe_payload["summary"]["window_total_knowledge_dates"] == 2

    filtrado = client.get(f"/analise/materializacoes?campanha_id={campanha.id}")
    assert filtrado.status_code == 200
    filtrado_payload = filtrado.json()
    assert len(filtrado_payload["dados"]) == 2


def test_analise_materializacao_companhia_status_retorna_anos_canonicos(
    client: TestClient,
    db_session: Session,
) -> None:
    cia = _seed_analise_v2(db_session)
    finished_at = datetime.now(UTC) - timedelta(minutes=5)
    execucao = _materializacao_execucao(
        cia,
        status="success",
        escopo="consolidated",
        source="post_ingestion",
        materialization_mode="incremental",
        invalidated_from=date(2025, 2, 26),
        started_at=finished_at - timedelta(seconds=30),
        finished_at=finished_at,
        updated_at=finished_at,
        coverage_complete=True,
    )
    db_session.add(execucao)
    db_session.flush()
    db_session.add(
        AnaliseContextoRevision(
            id=uuid.uuid4(),
            execucao_id=execucao.id,
            companhia_id=cia.id,
            codigo_cvm=cia.codigo_cvm,
            escopo="consolidated",
            calculation_version="2026.4",
            known_from=date(2025, 2, 26),
            known_to=None,
            default_period_id="FY2025",
            periodos_disponiveis=[
                {"period_id": "FY2024", "fiscal_year": 2024, "periodicidade": "annual", "base_periodo": "fy"},
                {"period_id": "FY2025", "fiscal_year": 2025, "periodicidade": "annual", "base_periodo": "fy"},
                {"period_id": "2025-Q3", "fiscal_year": 2025, "periodicidade": "quarterly", "base_periodo": "quarter"},
            ],
            qualidade={},
            issues=[],
            fingerprint="ctx-9512",
        )
    )
    db_session.commit()

    resp = client.get("/analise/materializacoes/companhias/9512/status?escopo=consolidated")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["codigo_cvm"] == 9512
    assert payload["escopo"] == "consolidated"
    assert payload["status"] == "success"
    assert payload["coverage_complete"] is True
    assert payload["latest_execution"]["id"] == str(execucao.id)
    assert [item["ano"] for item in payload["anos"]] == [2025, 2024]
    assert payload["status_por_ano"]["2025"]["status"] == "success"
    assert payload["status_por_ano"]["2025"]["materialization_execution_id"] == str(execucao.id)
    assert payload["dados"] == payload["anos"]
    assert payload["periodos"] == payload["anos"]
    assert payload["materializacoes"] == payload["anos"]


def test_analise_materializacao_companhia_status_reflete_item_pendente(
    client: TestClient,
    db_session: Session,
) -> None:
    cia = _seed_analise_v2(db_session)
    campanha = _materializacao_campanha(status="pending", total_items=1, pending_items=1)
    db_session.add(campanha)
    db_session.flush()
    item = _materializacao_campanha_item(
        campanha,
        cia,
        status="pending",
        escopo="individual",
        ordem=1,
        invalidated_from=date(2026, 3, 10),
    )
    db_session.add(item)
    db_session.commit()

    resp = client.get("/analise/materializacoes/companhias/9512/status?escopo=individual")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "pending"
    assert payload["latest_execution"] is None
    assert payload["active_item"]["item_id"] == str(item.id)
    assert len(payload["anos"]) == 1
    assert payload["anos"][0]["ano"] == 2026
    assert payload["anos"][0]["status"] == "pending"
    assert payload["anos"][0]["escopo"] == "individual"
    assert payload["anos"][0]["updated_at"] is not None
    assert payload["anos"][0]["materialization_mode"] == "incremental"


def test_analise_materializacoes_monitoramento_reports_worker_snapshot(
    client: TestClient,
    db_session: Session,
    monkeypatch: MonkeyPatch,
) -> None:
    cia = _seed_analise_v2(db_session)
    campanha = _materializacao_campanha(
        status="running",
        total_items=4,
        pending_items=1,
        running_items=1,
        success_items=1,
        failed_items=1,
        summary={"counts": {"progress_ratio": 0.75}},
    )
    db_session.add(campanha)
    db_session.flush()
    running_chunk = _materializacao_chunk_execucao(
        campanha,
        status="running",
        lease_expires_at=datetime.now(UTC) + timedelta(minutes=5),
        heartbeat_at=datetime.now(UTC),
        item_count=1,
        started_at=datetime.now(UTC),
    )
    db_session.add(running_chunk)
    db_session.flush()
    db_session.add_all(
        [
            _materializacao_campanha_item(
                campanha,
                cia,
                escopo="consolidated",
                status="running",
                ordem=1,
                invalidated_from=date(2026, 3, 10),
                chunk_execucao_id=running_chunk.id,
                started_at=datetime.now(UTC),
            ),
            _materializacao_campanha_item(
                campanha,
                cia,
                escopo="individual",
                status="pending",
                ordem=2,
                invalidated_from=date(2026, 3, 10),
            ),
        ]
    )
    started_at = datetime.now(UTC)
    stale = _materializacao_execucao(
        cia,
        status="running",
        materialization_mode="incremental",
        invalidated_from=date(2026, 3, 10),
        campanha_id=campanha.id,
        chunk_execucao_id=running_chunk.id,
        started_at=started_at,
        updated_at=started_at - timedelta(minutes=10),
        summary={
            "window_total_knowledge_dates": 2,
            "window_processed_knowledge_dates": 1,
            "inserted_context_revisions": 1,
            "inserted_fact_revisions": 4,
            "progress": {"total_knowledge_dates": 2, "processed_knowledge_dates": 1, "progress_ratio": 0.5},
        },
    )
    full_running = _materializacao_execucao(
        cia,
        status="running",
        materialization_mode="full",
        campanha_id=campanha.id,
        started_at=started_at,
        updated_at=started_at,
        summary={"progress": {"total_knowledge_dates": 8, "processed_knowledge_dates": 2, "progress_ratio": 0.25}},
    )
    db_session.add_all([stale, full_running])
    campanha_bloqueada = AnaliseMaterializacaoCampanha(
            source="post_ingestion",
            status="pending",
            chunk_size=25,
            total_items=2,
            pending_items=2,
            running_items=0,
            success_items=0,
            failed_items=0,
            skipped_items=0,
            summary={"wait_reason": "INGESTION_ACTIVE"},
        updated_at=datetime.now(UTC),
    )
    campanha_presa = AnaliseMaterializacaoCampanha(
        source="post_ingestion",
        status="pending",
        chunk_size=25,
        total_items=1,
        pending_items=1,
        running_items=0,
        success_items=0,
        failed_items=0,
        skipped_items=0,
        summary={"recovery_state": "recoverable"},
        created_at=datetime.now(UTC) - timedelta(minutes=10),
        updated_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    db_session.add(campanha_bloqueada)
    db_session.add(campanha_presa)
    db_session.flush()
    stale_chunk = _materializacao_chunk_execucao(
        campanha_bloqueada,
        status="stale",
        lease_expires_at=datetime.now(UTC) - timedelta(minutes=5),
        heartbeat_at=datetime.now(UTC) - timedelta(minutes=5),
        item_count=2,
        processed_items=0,
        success_items=0,
        failed_items=0,
        started_at=datetime.now(UTC) - timedelta(minutes=10),
        updated_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    db_session.add(stale_chunk)
    execucao_ingestao = ExecucaoSincronizacao(
        tipo_fonte="dfp",
        ano=2025,
        arquivo="dfp.zip",
        url="http://exemplo/dfp",
        status="em_execucao",
        iniciada_em=datetime.now(UTC),
    )
    db_session.add(execucao_ingestao)
    controle = db_session.get(AnaliseMaterializacaoControle, 1)
    if controle is None:
        controle = AnaliseMaterializacaoControle(id=1, mode="auto", summary={})
        db_session.add(controle)
    controle.summary = {
        "pending_recovery": {
            "triggered_at": datetime.now(UTC).isoformat(),
            "status": "triggered",
            "reason_code": "PENDING_UNDISPATCHED",
            "requeued_campaigns": [str(campanha_presa.id)],
        }
    }
    db_session.commit()

    class FakeInspect:
        def active(self) -> dict[str, list[dict[str, str]]]:
            return {
                "worker-a": [
                    {"name": "app.worker.tasks.materializar_analise_companhia_task"},
                    {"name": "app.worker.tasks.materializar_analise_campanha_task"},
                    {"name": "app.worker.tasks.materializar_analise_chunk_task"},
                    {"name": "app.worker.tasks.recuperar_materializacao_pendente_task"},
                ]
            }

        def reserved(self) -> dict[str, list[dict[str, str]]]:
            return {"worker-a": [{"name": "app.worker.tasks.materializar_analise_companhia_task"}]}

        def scheduled(self) -> dict[str, list[dict[str, dict[str, str]]]]:
            return {"worker-b": [{"request": {"name": "app.worker.tasks.materializar_analise_companhia_task"}}]}

    monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=1.0: FakeInspect())
    settings = get_settings()
    monkeypatch.setattr(
        analise_router,
        "_queue_depth",
        lambda queue_name=None: 3 if queue_name == settings.analise_materializacao_control_queue_name else 10,
    )

    resp = client.get("/analise/materializacoes/monitoramento")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["fila"]["workers_reporting"] == 2
    assert payload["fila"]["materialization_active_tasks"] == 4
    assert payload["fila"]["materialization_reserved_tasks"] == 1
    assert payload["fila"]["materialization_scheduled_tasks"] == 1
    assert payload["fila"]["materialization_orchestrator_active_tasks"] == 1
    assert payload["fila"]["materialization_chunk_active_tasks"] == 1
    assert payload["fila"]["materialization_queue_depth"] == 10
    assert payload["fila"]["materialization_control_queue_depth"] == 3
    assert payload["running_executions"] == 2
    assert payload["running_full_executions"] == 1
    assert payload["running_incremental_executions"] == 1
    assert payload["lowest_running_invalidated_from"] == "2026-03-10"
    assert payload["gate"]["status"] == "red"
    assert payload["gate"]["reason_code"] == "INGESTION_ACTIVE"
    assert payload["gate"]["blocking_ingestions"] == 1
    assert payload["running_campaigns"] == 1
    assert payload["waiting_for_gate_campaigns"] == 1
    assert payload["recovering_campaigns"] == 0
    assert payload["recoverable_pending_campaigns"] >= 1
    assert payload["undispatched_stuck_campaigns"] >= 1
    assert str(campanha_presa.id) in payload["recoverable_campaign_ids"]
    assert payload["last_pending_recovery_sweep_at"] is not None
    assert payload["last_pending_recovery_sweep_summary"]["reason_code"] == "PENDING_UNDISPATCHED"
    assert payload["pending_items"] == 4
    assert payload["running_items"] == 1
    assert payload["success_items"] == 1
    assert payload["failed_items"] == 1
    assert payload["queued_chunks"] == 0
    assert payload["running_chunks"] == 1
    assert payload["stale_chunks"] == 0
    assert payload["stale_item_count"] == 0
    assert str(stale.id) in payload["stalled_incremental_execution_ids"]
    assert payload["pending_recovery_active_tasks"] == 1
    execution_previews = {item["id"]: item for item in payload["running_execution_previews"]}
    assert execution_previews[str(stale.id)]["materialization_mode"] == "incremental"
    assert execution_previews[str(stale.id)]["invalidated_from"] == "2026-03-10"
    campaigns_by_id = {item["campanha_id"]: item for item in payload["campaigns"]}
    assert str(campanha.id) in campaigns_by_id
    assert campaigns_by_id[str(campanha.id)]["active_chunks"] == 1
    assert campaigns_by_id[str(campanha.id)]["active_chunk_id"] == str(running_chunk.id)
    assert campaigns_by_id[str(campanha.id)]["active_chunk_ids_preview"] == [str(running_chunk.id)]
    assert campaigns_by_id[str(campanha_presa.id)]["recovery_state"] == "recoverable"
    assert payload["running_items_preview"][0]["campanha_id"] == str(campanha.id)
    assert payload["running_items_preview"][0]["materialization_mode"] == "incremental"
    assert payload["running_items_preview"][0]["chunk_execucao_id"] == str(running_chunk.id)
    assert payload["pending_items_preview"][0]["campanha_id"] == str(campanha.id)
    assert payload["pending_items_preview"][0]["invalidated_from"] == "2026-03-10"
    assert payload["stale_chunk_preview"] == []
    assert str(stale.id) in payload["stalled_execution_ids"]


def test_analise_materializacoes_monitoramento_conta_apenas_stale_acionavel(
    client: TestClient,
    db_session: Session,
    monkeypatch: MonkeyPatch,
) -> None:
    cia = _seed_analise_v2(db_session)
    campanha = _materializacao_campanha(status="pending", total_items=1, running_items=1)
    db_session.add(campanha)
    db_session.flush()
    stale_chunk = _materializacao_chunk_execucao(
        campanha,
        status="stale",
        lease_expires_at=datetime.now(UTC) - timedelta(minutes=10),
        heartbeat_at=datetime.now(UTC) - timedelta(minutes=10),
        item_count=1,
        updated_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    stale_chunk.created_at = datetime.now(UTC) - timedelta(minutes=10)
    db_session.add(stale_chunk)
    db_session.flush()
    db_session.add(
        _materializacao_campanha_item(
            campanha,
            cia,
            escopo="consolidated",
            status="running",
            ordem=1,
            chunk_execucao_id=stale_chunk.id,
            started_at=datetime.now(UTC) - timedelta(minutes=10),
        )
    )
    db_session.commit()

    class FakeInspect:
        def active(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def reserved(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def scheduled(self) -> dict[str, list[dict[str, dict[str, str]]]]:
            return {}

    monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=1.0: FakeInspect())

    resp = client.get("/analise/materializacoes/monitoramento")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["stale_chunks"] == 1
    assert payload["stale_item_count"] == 1
    assert payload["stale_chunk_preview"][0]["chunk_execucao_id"] == str(stale_chunk.id)


def test_analise_materializacoes_controle_pause_resume(client: TestClient, db_session: Session) -> None:
    consulta_inicial = client.get("/analise/materializacoes/controle")
    assert consulta_inicial.status_code == 200
    assert consulta_inicial.json()["gate"]["manual_control"] == "auto"

    pausa = client.post("/analise/materializacoes/controle/pause?reason=janela+de+carga")
    assert pausa.status_code == 200
    pausa_payload = pausa.json()
    assert pausa_payload["gate"]["status"] == "red"
    assert pausa_payload["gate"]["reason_code"] == "MANUAL_PAUSE"
    assert pausa_payload["gate"]["manual_control"] == "paused"
    assert pausa_payload["gate"]["manual_reason"] == "janela de carga"

    resume = client.post("/analise/materializacoes/controle/resume")
    assert resume.status_code == 200
    resume_payload = resume.json()
    assert resume_payload["gate"]["manual_control"] == "auto"
    assert resume_payload["gate"]["reason_code"] in {"NO_BLOCKERS", "INGESTION_ACTIVE"}


def test_monitoramento_nao_conta_campanha_recem_reativada_como_recoverable(
    client: TestClient,
    db_session: Session,
    monkeypatch: MonkeyPatch,
) -> None:
    cia = _seed_analise_v2(db_session)
    campanha = _materializacao_campanha(
        status="pending",
        total_items=1,
        pending_items=1,
        summary={
            "recovery_state": "requeued",
            "last_recovery_action": "requeued",
            "last_recovery_reason_code": "PENDING_UNDISPATCHED",
            "last_recovery_check_at": datetime.now(UTC).isoformat(),
        },
    )
    db_session.add(campanha)
    db_session.flush()
    campanha.created_at = datetime.now(UTC) - timedelta(minutes=10)
    db_session.add(_materializacao_campanha_item(campanha, cia, escopo="consolidated", status="pending", ordem=1))
    db_session.commit()

    class FakeInspect:
        def active(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def reserved(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def scheduled(self) -> dict[str, list[dict[str, dict[str, str]]]]:
            return {}

    monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=1.0: FakeInspect())

    resp = client.get("/analise/materializacoes/monitoramento")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["recoverable_pending_campaigns"] == 0
    assert str(campanha.id) not in payload["recoverable_campaign_ids"]


def test_analise_materializacoes_recuperar_stale_endpoints(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    campanha = _materializacao_campanha(status="pending", total_items=1, pending_items=1)
    db_session.add(campanha)
    db_session.flush()
    stale_chunk = _materializacao_chunk_execucao(
        campanha,
        status="queued",
        lease_expires_at=datetime.now(UTC) - timedelta(minutes=10),
        heartbeat_at=datetime.now(UTC) - timedelta(minutes=10),
        item_count=1,
        updated_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    stale_chunk.created_at = datetime.now(UTC) - timedelta(minutes=10)
    db_session.add(stale_chunk)
    db_session.flush()
    db_session.add(
        _materializacao_campanha_item(
            campanha,
            cia,
            escopo="consolidated",
            status="running",
            ordem=1,
            chunk_execucao_id=stale_chunk.id,
            started_at=datetime.now(UTC) - timedelta(minutes=10),
        )
    )
    db_session.commit()

    resp_all = client.post("/analise/materializacoes/recuperar-stale")
    assert resp_all.status_code == 200
    payload_all = resp_all.json()
    assert payload_all["recovered_chunks"] == 1
    assert str(campanha.id) in payload_all["affected_campaigns"]
    assert str(stale_chunk.id) in payload_all["chunk_ids"]

    stale_chunk_2 = _materializacao_chunk_execucao(
        campanha,
        status="queued",
        lease_expires_at=datetime.now(UTC) - timedelta(minutes=10),
        heartbeat_at=datetime.now(UTC) - timedelta(minutes=10),
        item_count=1,
        updated_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    stale_chunk_2.created_at = datetime.now(UTC) - timedelta(minutes=10)
    db_session.add(stale_chunk_2)
    db_session.flush()
    db_session.add(
        _materializacao_campanha_item(
            campanha,
            cia,
            escopo="individual",
            status="running",
            ordem=2,
            chunk_execucao_id=stale_chunk_2.id,
            started_at=datetime.now(UTC) - timedelta(minutes=10),
        )
    )
    db_session.commit()

    resp_campaign = client.post(f"/analise/materializacoes/campanhas/{campanha.id}/recuperar")
    assert resp_campaign.status_code == 200
    payload_campaign = resp_campaign.json()
    assert payload_campaign["recovered_chunks"] == 1
    assert payload_campaign["affected_campaigns"] == [str(campanha.id)]


def test_analise_materializacoes_reativar_campanha_endpoint(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    campanha = _materializacao_campanha(status="pending", total_items=1, pending_items=1)
    db_session.add(campanha)
    db_session.flush()
    db_session.add(
        _materializacao_campanha_item(
            campanha,
            cia,
            escopo="consolidated",
            status="pending",
            ordem=1,
        )
    )
    db_session.commit()

    resp = client.post(
        f"/analise/materializacoes/campanhas/{campanha.id}/reativar",
        headers=_ops_headers(client),
    )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "triggered"
    assert payload["reason_code"] == "PENDING_UNDISPATCHED"
    assert payload["requeued_campaigns"] == [str(campanha.id)]
    assert payload["dispatcher_enqueued"] is True


def test_analise_materializacoes_repair_companhia_cria_campanha_focada(
    client: TestClient,
    db_session: Session,
) -> None:
    _seed_analise_v2(db_session)

    resp = client.post(
        "/analise/materializacoes/companhias/9512/repair",
        headers=_ops_headers(client),
        json={
            "escopo": "consolidated",
            "period_ids": ["FY2021", "FY2022", "FY2030"],
            "metricas": ["receita_liquida", "ebitda", "lucro_liquido"],
            "mode": "missing_only",
        },
    )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "partial"
    assert payload["campanha_id"] is not None
    assert payload["dispatcher_enqueued"] is True
    assert [item["period_id"] for item in payload["accepted_items"]] == ["FY2021", "FY2022"]
    rejected = {item["period_id"]: item for item in payload["rejected_items"]}
    assert rejected["FY2030"]["reason_code"] == "RAW_DATA_MISSING"
    campanha = db_session.get(AnaliseMaterializacaoCampanha, uuid.UUID(payload["campanha_id"]))
    assert campanha is not None
    assert campanha.source == "manual_repair"
    assert campanha.chunk_size == 1
    assert campanha.summary is not None
    assert campanha.summary["repair"]["period_ids"] == ["FY2021", "FY2022", "FY2030"]
    item = db_session.query(AnaliseMaterializacaoCampanhaItem).filter_by(campanha_id=campanha.id).one()
    assert item.escopo == "consolidated"
    assert item.invalidated_from == date(2022, 3, 15)


def test_analise_materializacoes_repair_rejeita_companhia_nao_ativa(
    client: TestClient,
    db_session: Session,
) -> None:
    cia = _seed_analise_v2(db_session)
    cia.situacao_registro = "SUSPENSA"
    db_session.commit()

    resp = client.post(
        "/analise/materializacoes/companhias/9512/repair",
        headers=_ops_headers(client),
        json={
            "escopo": "consolidated",
            "period_ids": ["FY2021"],
            "metricas": ["receita_liquida"],
            "mode": "missing_only",
        },
    )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "rejected"
    assert payload["campanha_id"] is None
    assert payload["reason_code"] == "COMPANY_NOT_ACTIVE"
    assert payload["rejected_items"][0]["reason_code"] == "COMPANY_NOT_ACTIVE"
    assert db_session.scalar(select(func.count()).select_from(AnaliseMaterializacaoCampanha)) == 0


def test_analise_materializacoes_trigger_recuperacao_global_endpoint(client: TestClient, db_session: Session) -> None:
    cia = _seed_analise_v2(db_session)
    campanha = _materializacao_campanha(status="pending", total_items=1, pending_items=1)
    db_session.add(campanha)
    db_session.flush()
    db_session.add(
        _materializacao_campanha_item(
            campanha,
            cia,
            escopo="consolidated",
            status="pending",
            ordem=1,
        )
    )
    db_session.commit()
    campanha.created_at = datetime.now(UTC) - timedelta(minutes=10)
    db_session.commit()

    resp = client.post(
        "/analise/materializacoes/recuperacao/trigger",
        headers=_ops_headers(client),
    )

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "triggered"
    assert payload["reason_code"] == "PENDING_UNDISPATCHED"
    assert payload["scanned_campaigns"] >= 1
    assert payload["recoverable_campaigns"] >= 1
    assert str(campanha.id) in payload["requeued_campaigns"]


def test_analise_materializacoes_operador_endpoints_exigem_permissao_de_usuario_ou_token_sistema(
    client: TestClient,
    db_session: Session,
) -> None:
    campanha = _materializacao_campanha(status="pending", total_items=1, pending_items=1)
    db_session.add(campanha)
    db_session.commit()

    com_token_invalido = client.post(
        f"/analise/materializacoes/campanhas/{campanha.id}/reativar",
        headers={"Authorization": "Bearer token-invalido"},
    )
    assert com_token_invalido.status_code == 401

    com_token_sistema = client.post(
        f"/analise/materializacoes/campanhas/{campanha.id}/reativar",
        headers={"Authorization": "Bearer token-teste"},
    )
    assert com_token_sistema.status_code == 200

    criado = client.post(
        "/usuarios",
        json={"username": "leitor", "password": "senha-leitor", "nome": "Leitor", "ativo": True},
    )
    assert criado.status_code == 201
    login = client.post("/auth/login", json={"username": "leitor", "password": "senha-leitor"})
    assert login.status_code == 200
    com_usuario_sem_permissao = client.post(
        f"/analise/materializacoes/campanhas/{campanha.id}/reativar",
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )
    assert com_usuario_sem_permissao.status_code == 403
    assert com_usuario_sem_permissao.json()["detail"] == "Permissao de operacao de materializacao requerida."


def test_reconcile_materializacao_rejeita_execucao_com_task_ativa(
    client: TestClient,
    db_session: Session,
    monkeypatch: MonkeyPatch,
) -> None:
    cia = _seed_analise_v2(db_session)
    stale_at = datetime.now(UTC) - timedelta(minutes=20)
    execucao = _materializacao_execucao(
        cia,
        status="running",
        task_id="task-active",
        started_at=stale_at,
        updated_at=stale_at,
        summary={
            "progress": {
                "total_knowledge_dates": 2,
                "processed_knowledge_dates": 2,
                "progress_ratio": 1.0,
            }
        },
    )
    db_session.add(execucao)
    db_session.commit()

    class FakeInspect:
        def active(self) -> dict[str, list[dict[str, str]]]:
            return {
                "worker-a": [
                    {
                        "id": "task-active",
                        "name": "app.worker.tasks.materializar_analise_companhia_task",
                    }
                ]
            }

        def reserved(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def scheduled(self) -> dict[str, list[dict[str, object]]]:
            return {}

    monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=1.0: FakeInspect())
    response = client.post(
        f"/analise/materializacoes/{execucao.id}/reconcile",
        headers=_ops_headers(client),
        json={"decision": "auto", "reason": "Conferência operacional com task ainda ativa."},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["reason_code"] == "ACTIVE_WORK_PRESENT"
    db_session.refresh(execucao)
    assert execucao.status == "running"


def test_reconcile_materializacao_conclui_e_e_idempotente_sem_apagar_evidencias(
    client: TestClient,
    db_session: Session,
    monkeypatch: MonkeyPatch,
) -> None:
    cia = _seed_analise_v2(db_session)
    stale_at = datetime.now(UTC) - timedelta(minutes=20)
    execucao = _materializacao_execucao(
        cia,
        status="running",
        started_at=stale_at,
        updated_at=stale_at,
        summary={
            "artifact_marker": "preservar",
            "progress": {
                "total_knowledge_dates": 14,
                "processed_knowledge_dates": 14,
                "progress_ratio": 1.0,
            },
        },
    )
    db_session.add(execucao)
    db_session.commit()

    class FakeInspect:
        def active(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def reserved(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def scheduled(self) -> dict[str, list[dict[str, object]]]:
            return {}

    monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=1.0: FakeInspect())
    headers = _ops_headers(client)
    payload = {
        "decision": "auto",
        "reason": "Execução sem trabalho ativo e com progresso técnico integral.",
    }
    first = client.post(
        f"/analise/materializacoes/{execucao.id}/reconcile",
        headers=headers,
        json=payload,
    )
    second = client.post(
        f"/analise/materializacoes/{execucao.id}/reconcile",
        headers=headers,
        json=payload,
    )

    assert first.status_code == 200
    assert first.json()["status"] == "success"
    assert first.json()["operational_state"] == "terminal_success"
    assert first.json()["reason_code"] == "TECHNICAL_PROGRESS_COMPLETE_NO_ACTIVE_WORK"
    assert second.status_code == 200
    assert second.json()["reason_code"] == "TECHNICAL_PROGRESS_COMPLETE_NO_ACTIVE_WORK"
    db_session.refresh(execucao)
    assert execucao.coverage_complete is True
    assert execucao.finished_at is not None
    assert (execucao.summary or {})["artifact_marker"] == "preservar"
    assert (
        db_session.scalar(
            select(func.count(AnaliseMaterializacaoReconciliacao.id)).where(
                AnaliseMaterializacaoReconciliacao.execucao_id == execucao.id
            )
        )
        == 1
    )


def test_reconcile_materializacao_auto_marca_incompleta_como_failed(
    client: TestClient,
    db_session: Session,
    monkeypatch: MonkeyPatch,
) -> None:
    cia = _seed_analise_v2(db_session)
    stale_at = datetime.now(UTC) - timedelta(minutes=20)
    execucao = _materializacao_execucao(
        cia,
        status="running",
        started_at=stale_at,
        updated_at=stale_at,
        summary={
            "progress": {
                "total_knowledge_dates": 4,
                "processed_knowledge_dates": 2,
                "progress_ratio": 0.5,
            }
        },
    )
    db_session.add(execucao)
    db_session.commit()

    class FakeInspect:
        def active(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def reserved(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def scheduled(self) -> dict[str, list[dict[str, object]]]:
            return {}

    monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=1.0: FakeInspect())
    response = client.post(
        f"/analise/materializacoes/{execucao.id}/reconcile",
        headers=_ops_headers(client),
        json={
            "decision": "auto",
            "reason": "Execução incompleta e parada sem qualquer fonte recuperável.",
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["operational_state"] == "terminal_failed"
    db_session.refresh(execucao)
    assert execucao.coverage_complete is False


def test_monitoramento_classifica_estados_operacionais_e_lista_filtra_totais(
    client: TestClient,
    db_session: Session,
    monkeypatch: MonkeyPatch,
) -> None:
    cia = _seed_analise_v2(db_session)
    stale_at = datetime.now(UTC) - timedelta(minutes=20)
    completion_pending = _materializacao_execucao(
        cia,
        status="running",
        materialization_mode="incremental",
        started_at=stale_at,
        updated_at=stale_at,
        summary={
            "progress": {
                "total_knowledge_dates": 3,
                "processed_knowledge_dates": 3,
                "progress_ratio": 1.0,
            }
        },
    )
    unrecoverable = _materializacao_execucao(
        cia,
        status="running",
        started_at=stale_at,
        updated_at=stale_at,
        summary={
            "progress": {
                "total_knowledge_dates": 3,
                "processed_knowledge_dates": 1,
                "progress_ratio": 1 / 3,
            }
        },
    )
    campanha = _materializacao_campanha(status="pending", total_items=1, running_items=1)
    db_session.add_all([completion_pending, unrecoverable, campanha])
    db_session.flush()
    chunk = _materializacao_chunk_execucao(
        campanha,
        status="stale",
        lease_expires_at=stale_at,
        heartbeat_at=stale_at,
        updated_at=stale_at,
    )
    db_session.add(chunk)
    db_session.flush()
    item = _materializacao_campanha_item(
        campanha,
        cia,
        escopo="consolidated",
        status="running",
        ordem=1,
        chunk_execucao_id=chunk.id,
    )
    db_session.add(item)
    db_session.flush()
    recoverable = _materializacao_execucao(
        cia,
        status="running",
        campanha_id=campanha.id,
        campanha_item_id=item.id,
        chunk_execucao_id=chunk.id,
        started_at=stale_at,
        updated_at=stale_at,
        summary={
            "progress": {
                "total_knowledge_dates": 3,
                "processed_knowledge_dates": 1,
                "progress_ratio": 1 / 3,
            }
        },
    )
    db_session.add(recoverable)
    db_session.commit()

    class FakeInspect:
        def active(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def reserved(self) -> dict[str, list[dict[str, str]]]:
            return {}

        def scheduled(self) -> dict[str, list[dict[str, object]]]:
            return {}

    monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=1.0: FakeInspect())

    monitor = client.get("/analise/materializacoes/monitoramento")
    filtered = client.get(
        "/analise/materializacoes"
        "?operational_state=completion_pending"
        "&materialization_mode=incremental"
        "&has_action_required=true"
        "&ordenar=updated_at:asc"
    )

    assert monitor.status_code == 200
    monitor_payload = monitor.json()
    assert monitor_payload["operational_counts"]["completion_pending"] == 1
    assert monitor_payload["operational_counts"]["stalled_recoverable"] == 1
    assert monitor_payload["operational_counts"]["stalled_unrecoverable"] >= 1
    assert str(completion_pending.id) in monitor_payload["completion_pending_execution_ids"]
    assert str(unrecoverable.id) in monitor_payload["stalled_unrecoverable_execution_ids"]
    assert filtered.status_code == 200
    filtered_payload = filtered.json()
    assert filtered_payload["paginacao"]["total"] == 1
    assert filtered_payload["resumo"]["operational_counts"]["completion_pending"] == 1
    assert filtered_payload["dados"][0]["id"] == str(completion_pending.id)
    assert filtered_payload["dados"][0]["allowed_actions"][0]["code"] == "reconcile_terminal"


def test_reconciliador_automatico_promove_completion_pending_uma_unica_vez(
    db_session: Session,
) -> None:
    cia = _seed_analise_v2(db_session)
    stale_at = datetime.now(UTC) - timedelta(minutes=20)
    execucao = _materializacao_execucao(
        cia,
        status="running",
        started_at=stale_at,
        updated_at=stale_at,
        summary={
            "progress": {
                "total_knowledge_dates": 5,
                "processed_knowledge_dates": 5,
                "progress_ratio": 1.0,
            }
        },
    )
    db_session.add(execucao)
    db_session.commit()

    first = reconcile_completion_pending_executions(
        db_session,
        active_task_ids=set(),
        task_inspection_available=True,
        gate_status="green",
        gate_reason_code="NO_BLOCKERS",
        stalled_threshold_seconds=300,
    )
    second = reconcile_completion_pending_executions(
        db_session,
        active_task_ids=set(),
        task_inspection_available=True,
        gate_status="green",
        gate_reason_code="NO_BLOCKERS",
        stalled_threshold_seconds=300,
    )

    assert first["reconciled_execution_ids"] == [str(execucao.id)]
    assert second["reconciled_execution_ids"] == []
    db_session.refresh(execucao)
    assert execucao.status == "success"


def test_analise_openapi_exposes_only_versionless_paths(client: TestClient) -> None:
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    payload = resp.json()
    paths = payload["paths"]
    components = payload["components"]["schemas"]

    for path in (
        "/analise/metricas",
        "/analise/materializacoes",
        "/analise/materializacoes/monitoramento",
        "/analise/materializacoes/controle",
        "/analise/materializacoes/controle/pause",
        "/analise/materializacoes/controle/resume",
        "/analise/materializacoes/recuperar-stale",
        "/analise/materializacoes/campanhas/{campanha_id}/recuperar",
        "/analise/materializacoes/campanhas/{campanha_id}/reativar",
        "/analise/materializacoes/recuperacao/trigger",
        "/analise/materializacoes/companhias/{codigo_cvm}/status",
        "/analise/materializacoes/companhias/{codigo_cvm}/repair",
        "/analise/materializacoes/{execucao_id}",
        "/analise/materializacoes/{execucao_id}/reconcile",
        "/analise/companhias/{codigo_cvm}",
        "/analise/companhias/{codigo_cvm}/coverage",
        "/analise/companhias/{codigo_cvm}/series",
        "/analise/companhias/{codigo_cvm}/series/diagnostico",
        "/analise/companhias/{codigo_cvm}/comparacoes",
        "/analise/companhias/{codigo_cvm}/qualidade",
        "/analise/companhias/{codigo_cvm}/sinais",
        "/analise/companhias/{codigo_cvm}/eventos",
        "/analise/companhias/{codigo_cvm}/restatements",
        "/analise/companhias/{codigo_cvm}/governanca",
        "/analise/companhias/{codigo_cvm}/pessoas",
        "/analise/companhias/{codigo_cvm}/brief",
    ):
        assert path in paths

    for removed_path in (
        "/companhias/{codigo_cvm}/analise/v2",
        "/companhias/{codigo_cvm}/analise/v2/series",
        "/companhias/{codigo_cvm}/analise/v2/comparacoes",
        "/companhias/{codigo_cvm}/analise/v2/qualidade",
        "/companhias/{codigo_cvm}/analise/v2/sinais",
        "/companhias/{codigo_cvm}/analise/v2/eventos",
        "/companhias/{codigo_cvm}/analise/v2/restatements",
        "/companhias/{codigo_cvm}/analise",
        "/companhias/{codigo_cvm}/analise/overview",
        "/companhias/{codigo_cvm}/analise/financeiro",
        "/companhias/{codigo_cvm}/analise/comparativo",
        "/companhias/{codigo_cvm}/analise/pessoas-remuneracao",
        "/companhias/{codigo_cvm}/analise/mercado-insiders",
    ):
        assert removed_path not in paths

    assert "AnaliseLegadoRemovidoResposta" not in components
    assert paths["/analise/companhias/{codigo_cvm}"]["get"]["operationId"] == "obterAnaliseManifesto"
    assert paths["/analise/companhias/{codigo_cvm}/coverage"]["get"]["operationId"] == "obterAnaliseCoverage"
    assert paths["/analise/companhias/{codigo_cvm}/series"]["get"]["operationId"] == "obterAnaliseSeries"
    assert paths["/analise/companhias/{codigo_cvm}/series/diagnostico"]["get"]["operationId"] == "obterAnaliseSeriesDiagnostico"
    assert paths["/analise/materializacoes/companhias/{codigo_cvm}/repair"]["post"]["operationId"] == "criarRepairMaterializacaoCompanhia"
    assert paths["/analise/companhias/{codigo_cvm}/comparacoes"]["get"]["operationId"] == "obterAnaliseComparacoes"
    manifesto_schema = components["AnaliseManifestoResposta"]["properties"]
    assert "periodos_disponiveis_por_metrica" in manifesto_schema
    coverage_schema = components["AnaliseCoveragePeriodoItem"]["properties"]
    assert "has_raw_data" in coverage_schema
    assert "has_canonical_context" in coverage_schema
    assert "has_canonical_facts" in coverage_schema
    assert "has_materialized_metrics" in coverage_schema
    assert "metrics_count" in coverage_schema
    assert "unavailable_count" in coverage_schema
    assert "metrics_available" in coverage_schema
    diagnostico_schema = components["AnaliseSeriesDiagnosticoResposta"]["properties"]
    assert "candidate_periods" in diagnostico_schema
    assert "rejected_periods" in diagnostico_schema
    diagnostico_periodo_schema = components["AnaliseSeriesDiagnosticoPeriodo"]["properties"]
    assert "has_raw_data" in diagnostico_periodo_schema
    assert "has_canonical_facts" in diagnostico_periodo_schema
    assert "materialization_status" in diagnostico_periodo_schema
    assert "metric_reasons" in diagnostico_periodo_schema
    metric_reason_schema = components["AnaliseSeriesDiagnosticoMetricReason"]["properties"]
    assert "reason_code" in metric_reason_schema
    assert "remediation_code" in metric_reason_schema
    repair_schema = components["AnaliseMaterializacaoRepairResposta"]["properties"]
    assert "accepted_items" in repair_schema
    assert "rejected_items" in repair_schema
    assert "gate_status" in repair_schema
    execucao_schema = components["AnaliseMaterializacaoExecucaoResumo"]["properties"]
    assert "materialization_mode" in execucao_schema
    assert "invalidated_from" in execucao_schema
    assert "window_total_knowledge_dates" in execucao_schema
    assert "operational_state" in execucao_schema
    assert "liveness" in execucao_schema
    assert "completion" in execucao_schema
    assert "recovery" in execucao_schema
    assert "allowed_actions" in execucao_schema
    materializacoes_params = {
        item["name"]
        for item in paths["/analise/materializacoes"]["get"]["parameters"]
    }
    assert "campanha_id" in materializacoes_params
    assert "operational_state" in materializacoes_params
    assert "materialization_mode" in materializacoes_params
    assert "has_action_required" in materializacoes_params
    assert "started_from" in materializacoes_params
    assert "started_to" in materializacoes_params
    assert "ordenar" in materializacoes_params
    companhia_status_schema = components["AnaliseMaterializacaoCompanhiaStatusResposta"]["properties"]
    assert "anos" in companhia_status_schema
    assert "periodos_detalhe" in companhia_status_schema
    assert "status_por_ano" in companhia_status_schema
    assert "latest_execution" in companhia_status_schema
    assert "active_item" in companhia_status_schema
    monitor_schema = components["AnaliseMaterializacaoMonitoramentoResposta"]["properties"]
    fila_schema = components["AnaliseMaterializacaoFilaSnapshot"]["properties"]
    assert "materialization_queue_depth" in fila_schema
    assert "materialization_control_queue_depth" in fila_schema
    assert "gate" in monitor_schema
    assert "running_full_executions" in monitor_schema
    assert "running_incremental_executions" in monitor_schema
    assert "lowest_running_invalidated_from" in monitor_schema
    assert "waiting_for_gate_campaigns" in monitor_schema
    assert "recovering_campaigns" in monitor_schema
    assert "recoverable_pending_campaigns" in monitor_schema
    assert "undispatched_stuck_campaigns" in monitor_schema
    assert "recoverable_campaign_ids" in monitor_schema
    assert "last_pending_recovery_sweep_at" in monitor_schema
    assert "pending_recovery_active_tasks" in monitor_schema
    assert "stale_chunks" in monitor_schema
    assert "stale_chunk_preview" in monitor_schema
    assert "operational_counts" in monitor_schema
    assert "completion_pending_execution_ids" in monitor_schema
    assert "stalled_unrecoverable_execution_ids" in monitor_schema
    assert "action_required_execution_ids" in monitor_schema
    assert "running_execution_previews" in monitor_schema
    assert "campaigns" in monitor_schema
    campanha_schema = components["AnaliseMaterializacaoCampanhaResumo"]["properties"]
    assert "active_chunks" in campanha_schema
    assert "active_chunk_ids_preview" in campanha_schema
    assert "running_items_preview" in monitor_schema
    campanha_schema = components["AnaliseMaterializacaoCampanhaResumo"]["properties"]
    assert "recovery_state" in campanha_schema
    assert "last_recovery_check_at" in campanha_schema
    assert "last_recovery_action" in campanha_schema
    assert "last_recovery_reason_code" in campanha_schema
