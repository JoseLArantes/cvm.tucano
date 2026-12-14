from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.ingestion import IngestionHistoryVersion, IngestionRun
from app.services.financeiro_mapas import arquivos_demonstracao
from app.services.ingestion import cadastro, cgvn, fca, fii, financeiro, fre, history, ipe, isin, vlmo
from app.services.ingestion.history import HistoryWriter
from app.services.ingestion.source_registry import (
    dataset_por_member_name,
    dataset_por_row_kind,
    fontes_implementadas,
    listar_datasets,
    listar_fontes,
    listar_politicas_historico,
    obter_fonte,
    politica_historico_para_captura,
)
from app.services.ingestion.versioned_artifact_store import LocalVersionedArtifactStore


def _history_key_adapter(
    source: str,
    row_kind: str,
) -> Callable[[dict[str, Any]], dict[str, Any] | None] | None:
    if source == "cadastro" and row_kind == "cadastro_registro_cvm":
        return cadastro._cadastro_history_key
    if source in {"dfp", "itr"}:
        return financeiro._financeiro_history_key_fn(row_kind)
    if source == "fre" and row_kind == "fre_documento":
        return fre._fre_document_history_natural_key
    if source == "fca" and row_kind == "fca_documento":
        return fca._fca_document_history_key
    if source == "ipe" and row_kind == "ipe_documento":
        return ipe._ipe_history_key
    if source == "vlmo" and row_kind == "vlmo_documento":
        return vlmo._vlmo_document_history_key
    if source == "cgvn" and row_kind == "cgvn_documento":
        return cgvn._cgvn_document_history_key
    if source == "cgvn" and row_kind == "cgvn_pratica":
        return cgvn._cgvn_practice_history_key
    if source == "fii" and row_kind.startswith("fii_"):
        return fii._fii_history_key
    if source == "isin" and row_kind == "isin_emissor":
        return isin._isin_emissor_history_key
    if source == "isin" and row_kind == "isin_referencia":
        return isin._isin_reference_history_key
    return None


def _history_catalog_fixture(source: str, dataset: str, key_fields: tuple[str, ...]) -> dict[str, Any]:
    fixture: dict[str, Any] = {field: f"{dataset}-{field}" for field in key_fields}
    fixture.update(
        {
            "dataset_fixture": dataset,
            "fonte_cadastro": "cad_cia_aberta" if dataset == "cadastro_aberta" else "cad_cia_estrangeira",
            "codigo_cvm": 25224,
            "cnpj_companhia": "12345678000199",
            "cnpj_companhia_origem": "12345678000199",
            "cnpj": "12345678000199",
            "tipo_formulario": source.upper() if source in {"dfp", "itr"} else "DFP",
            "tipo_demonstracao": "DRE",
            "escopo_demonstracao": "CON",
            "grupo_demonstracao": "DF Consolidado",
            "ordem_exercicio": "ULTIMO",
            "data_referencia": date(2025, 12, 31),
            "data_inicio_exercicio": date(2025, 1, 1),
            "data_fim_exercicio": date(2025, 12, 31),
            "versao": 1,
            "id_documento": 42,
            "id_item": 7,
            "codigo_conta": "1.01",
            "coluna_df": "",
            "tipo_relatorio_auditor": "independente",
            "tipo_parecer_declaracao": "parecer",
            "numero_item_parecer_declaracao": "1",
            "codigo_isin": "BRTEST000001",
            "codigo_emissor": "TEST",
            "protocolo_entrega": "PROTOCOLO-1",
            "tipo": "AGE",
        }
    )
    return fixture


def test_registry_contains_expected_sources_and_order() -> None:
    fontes = listar_fontes()
    assert [item.fonte for item in fontes] == [
        "cadastro", "dfp", "itr", "fre", "fca", "ipe", "vlmo", "cgvn", "fii"
    ]
    assert [item.fonte for item in fontes_implementadas()] == [
        "cadastro", "dfp", "itr", "fre", "fca", "ipe", "vlmo", "cgvn", "fii"
    ]


def test_registry_covers_datasets_for_supported_sources() -> None:
    assert obter_fonte("cadastro") is not None
    assert obter_fonte("dfp") is not None
    assert obter_fonte("itr") is not None
    assert obter_fonte("fre") is not None
    assert obter_fonte("fca") is not None
    assert obter_fonte("ipe") is not None

    fii = obter_fonte("fii")
    assert fii is not None
    assert fii.primeiro_ano == 2016
    assert fii.dependencias == ()
    assert fii.update_cadence == "weekly"
    assert fii.datasets_obrigatorios == 3
    assert {item.dataset for item in fii.datasets} == {"geral", "complemento", "ativo_passivo"}

    fre = obter_fonte("fre")
    assert fre is not None
    assert fre.dependencias == ("cadastro",)
    assert fre.datasets_opcionais == 56
    assert any(item.dataset == "empregado_posicao_genero" and not item.obrigatorio for item in fre.datasets)

    fca = obter_fonte("fca")
    assert fca is not None
    assert fca.primeiro_ano == 2010
    assert fca.dependencias == ("cadastro",)
    assert fca.datasets_obrigatorios == 1
    assert fca.datasets_opcionais == 9
    assert {item.dataset for item in fca.datasets} == {
        "original",
        "geral",
        "endereco",
        "dri",
        "auditor",
        "valor_mobiliario",
        "escriturador",
        "canal_divulgacao",
        "departamento_acionistas",
        "pais_estrangeiro_negociacao",
    }

    ipe = obter_fonte("ipe")
    assert ipe is not None
    assert ipe.primeiro_ano == 2003
    assert ipe.dependencias == ("cadastro",)
    assert ipe.datasets_obrigatorios == 1
    assert ipe.datasets_opcionais == 0
    assert {item.dataset for item in ipe.datasets} == {"original"}

    vlmo = obter_fonte("vlmo")
    assert vlmo is not None
    assert vlmo.primeiro_ano == 2018
    assert vlmo.dependencias == ("cadastro",)
    assert vlmo.datasets_obrigatorios == 2
    assert vlmo.datasets_opcionais == 0
    assert {item.dataset for item in vlmo.datasets} == {"original", "consolidado"}

    cgvn = obter_fonte("cgvn")
    assert cgvn is not None
    assert cgvn.primeiro_ano == 2018
    assert cgvn.dependencias == ("cadastro",)
    assert cgvn.datasets_obrigatorios == 2
    assert cgvn.datasets_opcionais == 0
    assert {item.dataset for item in cgvn.datasets} == {"original", "praticas"}


def test_registry_covers_all_financeiro_demonstration_members() -> None:
    for fonte in ("dfp", "itr"):
        datasets = listar_datasets(fonte)
        rendered = {item.render_member_name(ano=2025) for item in datasets}
        assert f"{fonte}_cia_aberta_2025.csv" in rendered
        assert f"{fonte}_cia_aberta_composicao_capital_2025.csv" in rendered
        assert f"{fonte}_cia_aberta_parecer_2025.csv" in rendered
        for nome_arquivo, _, _ in arquivos_demonstracao(fonte, 2025):
            assert nome_arquivo in rendered


def test_registry_dataset_lookup_by_member_name_and_row_kind() -> None:
    dataset = dataset_por_member_name("fre", "fre_cia_aberta_auditor_2025.csv", 2025)
    assert dataset is not None
    assert dataset.row_kind == "fre_auditor"

    dataset = dataset_por_row_kind("dfp_documento")
    assert dataset is not None
    assert dataset.dataset == "documento_principal"

    dataset = dataset_por_member_name("fca", "fca_cia_aberta_geral_2025.csv", 2025)
    assert dataset is not None
    assert dataset.row_kind == "fca_geral"

    dataset = dataset_por_member_name("ipe", "ipe_cia_aberta_2025.csv", 2025)
    assert dataset is not None
    assert dataset.row_kind == "ipe_documento"

    dataset = dataset_por_member_name("vlmo", "vlmo_cia_aberta_con_2025.csv", 2025)
    assert dataset is not None
    assert dataset.row_kind == "vlmo_consolidado"

    dataset = dataset_por_member_name("fii", "inf_mensal_fii_geral_2026.csv", 2026)
    assert dataset is not None
    assert dataset.row_kind == "fii_geral"


def test_registry_dependency_graph() -> None:
    cadastro = obter_fonte("cadastro")
    dfp = obter_fonte("dfp")
    itr = obter_fonte("itr")
    fre = obter_fonte("fre")
    fca = obter_fonte("fca")
    ipe = obter_fonte("ipe")
    vlmo = obter_fonte("vlmo")
    cgvn = obter_fonte("cgvn")
    fii = obter_fonte("fii")

    assert cadastro is not None and cadastro.dependencias == ()
    assert dfp is not None and dfp.dependencias == ("cadastro",)
    assert itr is not None and itr.dependencias == ("cadastro",)
    assert fre is not None and fre.dependencias == ("cadastro",)
    assert fca is not None and fca.dependencias == ("cadastro",)
    assert ipe is not None and ipe.dependencias == ("cadastro",)
    assert vlmo is not None and vlmo.dependencias == ("cadastro",)
    assert cgvn is not None and cgvn.dependencias == ("cadastro",)
    assert fii is not None and fii.dependencias == ()


def test_registry_coverage_guards_for_current_sources() -> None:
    row_kinds = {
        "cadastro_registro_cvm",
        "dfp_documento",
        "dfp_demonstracao",
        "dfp_composicao_capital",
        "dfp_parecer",
        "itr_documento",
        "itr_demonstracao",
        "itr_composicao_capital",
        "itr_parecer",
        "fre_documento",
        "fre_auditor",
        "fre_capital_social",
        "fre_posicao_acionaria",
        "fre_remuneracao_total_orgao",
        "fre_participacao_sociedade",
        "fre_empregado_posicao_genero",
        "fre_empregado_posicao_local",
        "fre_empregado_posicao_faixa_etaria",
        "fre_empregado_posicao_declaracao_raca",
        "fre_empregado_pcd",
        "fre_empregado_local_faixa_etaria",
        "fre_empregado_local_declaracao_raca",
        "fre_empregado_local_declaracao_genero",
        "fre_responsavel",
        "fre_capital_social_classe_acao",
        "fre_capital_social_titulo_conversivel",
        "fre_distribuicao_capital",
        "fre_distribuicao_capital_classe_acao",
        "fre_posicao_acionaria_classe_acao",
        "fre_remuneracao_maxima_minima_media",
        "fre_remuneracao_variavel",
        "fre_remuneracao_acao",
        "fre_acao_entregue",
        "fre_administrador_membro_conselho_fiscal",
        "fre_membro_comite",
        "fre_relacao_familiar",
        "fre_relacao_subordinacao",
        "fre_transacao_parte_relacionada",
        "fre_capital_social_aumento",
        "fre_capital_social_aumento_classe_acao",
        "fre_capital_social_desdobramento",
        "fre_capital_social_desdobramento_classe_acao",
        "fre_capital_social_reducao",
        "fre_capital_social_reducao_classe_acao",
        "fre_direito_acao",
        "fre_volume_valor_mobiliario",
        "fre_outro_valor_mobiliario",
        "fre_titular_valor_mobiliario",
        "fre_mercado_estrangeiro",
        "fre_titulo_exterior",
        "fre_plano_recompra",
        "fre_plano_recompra_classe_acao",
        "fre_valor_mobiliario_tesouraria_movimentacao",
        "fre_valor_mobiliario_tesouraria_ultimo_exercicio",
        "fre_administrador_pcd",
        "fre_administrador_declaracao_genero",
        "fre_administrador_declaracao_raca",
        "fca_documento",
        "fca_geral",
        "fca_endereco",
        "fca_dri",
        "fca_auditor",
        "fca_valor_mobiliario",
        "fca_escriturador",
        "fca_canal_divulgacao",
        "fca_departamento_acionistas",
        "fca_pais_estrangeiro_negociacao",
        "ipe_documento",
        "vlmo_documento",
        "vlmo_consolidado",
        "cgvn_documento",
        "cgvn_pratica",
        "fii_geral",
        "fii_complemento",
        "fii_ativo_passivo",
    }
    for row_kind in row_kinds:
        assert dataset_por_row_kind(row_kind) is not None


def test_history_policy_is_resolved_for_every_catalog_dataset_and_isin_input() -> None:
    registrations = listar_politicas_historico()
    source_registrations = [item for item in registrations if item.fonte != "isin"]
    expected_dataset_count = sum(len(source.datasets) for source in listar_fontes())

    assert len(source_registrations) == expected_dataset_count
    assert {item.fonte for item in source_registrations} == {item.fonte for item in listar_fontes()}
    assert {
        (item.fonte, item.dataset, item.member_name_template)
        for item in source_registrations
    } == {
        (source.fonte, dataset.dataset, dataset.member_name_template)
        for source in listar_fontes()
        for dataset in source.datasets
    }

    for registration in registrations:
        policy = registration.politica
        assert registration.dataset
        assert registration.member_name_template
        assert policy.contrato_chave
        assert policy.versao_contrato
        assert policy.politica_ausencia == "infer_removed_only_with_complete_coverage"
        assert policy.politica_arquivo_vazio == "partial"
        assert policy.evidencia_cobertura_completa == (
            "all_source_rows_valid"
            if policy.projecao_valores == "normalized_values"
            else "all_source_rows_decoded"
        )
        if policy.estrategia_identidade == "natural_key":
            assert policy.campos_chave
            assert policy.politica_variantes == "group_by_identity_without_positional_pairing"
            assert policy.origem in {"dataset_contract", "auxiliary_contract"}
        elif policy.estrategia_identidade == "natural_key_or_content_hash_multiset":
            assert policy.campos_chave
            assert policy.politica_variantes == "natural_key_or_content_occurrences"
            assert policy.origem == "dataset_contract"
        else:
            assert policy.campos_chave == ()
            assert policy.politica_variantes == "preserve_content_occurrences"

    cadastro_members = {
        item.member_name_template
        for item in source_registrations
        if item.fonte == "cadastro"
    }
    assert cadastro_members == {"cad_cia_aberta.csv", "cad_cia_estrang.csv"}
    assert {
        (item.dataset, item.member_name_template, item.row_kind)
        for item in registrations
        if item.fonte == "isin"
    } == {
        ("isin_emissores_raw", "EMISSOR.txt", "raw_text"),
        ("isin_referencias_raw", "NUMERACA.TXT", "raw_text"),
        ("isin_emissores", "EMISSOR.txt", "isin_emissor"),
        ("isin_referencias", "NUMERACA.TXT", "isin_referencia"),
    }

    assert {item.politica.evidencia_cobertura_completa for item in registrations} == {
        "all_source_rows_valid",
        "all_source_rows_decoded",
    }


def test_history_policy_uses_reviewed_keys_and_declared_occurrence_fallbacks() -> None:
    policies = {
        (item.fonte, item.row_kind): item.politica
        for item in listar_politicas_historico()
    }

    assert policies[("cadastro", "cadastro_registro_cvm")].contrato_chave == (
        "cadastro.fonte_codigo_cvm_ou_cnpj_origem-v2"
    )
    assert policies[("cadastro", "cadastro_registro_cvm")].campos_chave == (
        "fonte_cadastro", "codigo_cvm", "cnpj_companhia_origem"
    )
    assert policies[("cadastro", "cadastro_registro_cvm")].versao_contrato == "cadastro-normalized-v2"
    assert policies[("dfp", "dfp_demonstracao")].estrategia_identidade == "natural_key"
    assert policies[("fii", "fii_geral")].estrategia_identidade == "natural_key"
    assert policies[("isin", "isin_referencia")].campos_chave == ("codigo_isin",)
    assert policies[("isin", "isin_referencia")].contrato_chave == "isin.codigo_isin_cnpj-v1"
    assert policies[("isin", "isin_referencia")].versao_contrato == "isin-effective-projection-v1"
    assert policies[("ipe", "ipe_documento")].estrategia_identidade == "natural_key_or_content_hash_multiset"
    assert policies[("ipe", "ipe_documento")].campos_chave == ("protocolo_entrega", "tipo", "versao")
    assert policies[("ipe", "ipe_documento")].versao_contrato == "ipe-normalized-v2"
    assert policies[("vlmo", "vlmo_documento")].estrategia_identidade == "natural_key_or_content_hash_multiset"
    assert policies[("vlmo", "vlmo_documento")].campos_chave == ("protocolo_entrega", "versao")
    assert policies[("vlmo", "vlmo_documento")].versao_contrato == "vlmo-normalized-v2"

    # These data shapes deliberately keep occurrence comparison until a stable
    # identity has been reviewed; source relationship keys are not comparison keys.
    assert policies[("fre", "fre_auditor")].estrategia_identidade == "content_hash_multiset"
    assert policies[("fca", "fca_geral")].estrategia_identidade == "content_hash_multiset"
    assert policies[("vlmo", "vlmo_consolidado")].estrategia_identidade == "content_hash_multiset"


def test_history_identity_adapters_follow_remaining_source_normalizers() -> None:
    fre_source = {
        "CNPJ_CIA": "12345678000199",
        "CD_CVM": "25224",
        "DT_REFER": "2025-12-31",
        "VERSAO": "1",
        "DENOM_CIA": "Companhia Exemplo",
        "CATEG_DOC": "FRE",
        "ID_DOC": "42",
        "DT_RECEB": "2026-03-31",
        "LINK_DOC": "https://cvm.example/fre/42",
    }
    fre_kind, fre_before = fre.normalizar_fre_row(
        tipo="documentos",
        arquivo_origem="fre_cia_aberta_documentos_2025.csv",
        ano_origem=2025,
        linha_origem=10,
        linha=fre_source,
    )
    _, fre_after = fre.normalizar_fre_row(
        tipo="documentos",
        arquivo_origem="fre_cia_aberta_documentos_2025.csv",
        ano_origem=2025,
        linha_origem=80,
        linha={**fre_source, "LINK_DOC": "https://cvm.example/fre/42-rev1"},
    )
    assert fre_kind == "fre_documento"
    assert fre._fre_document_history_natural_key(fre_before) == fre._fre_document_history_natural_key(fre_after)
    assert fre._fre_history_values(fre_before) != fre._fre_history_values(fre_after)
    assert "linha_origem" not in fre._fre_history_values(fre_after)

    fre_detail_source = {
        "CNPJ_Companhia": "12345678000199",
        "Data_Referencia": "2025-12-31",
        "Versao": "1",
        "ID_Documento": "42",
        "Passivo": "1000,50",
        "Indice_Endividamento": "1,25",
        "Tipo_Indice": "Total",
    }
    fre_detail_kind, fre_detail_before = fre.normalizar_fre_row(
        tipo="endividamento",
        arquivo_origem="fre_cia_aberta_endividamento_2025.csv",
        ano_origem=2025,
        linha_origem=20,
        linha=fre_detail_source,
    )
    _, fre_detail_moved = fre.normalizar_fre_row(
        tipo="endividamento",
        arquivo_origem="fre_cia_aberta_endividamento_2025.csv",
        ano_origem=2025,
        linha_origem=90,
        linha=fre_detail_source,
    )
    _, fre_detail_changed = fre.normalizar_fre_row(
        tipo="endividamento",
        arquivo_origem="fre_cia_aberta_endividamento_2025.csv",
        ano_origem=2025,
        linha_origem=90,
        linha={**fre_detail_source, "Passivo": "1250,75"},
    )
    assert fre_detail_kind == "fre_endividamento"
    assert _history_key_adapter("fre", fre_detail_kind) is None
    assert fre._fre_history_values(fre_detail_before) == fre._fre_history_values(fre_detail_moved)
    assert fre._fre_history_values(fre_detail_before) != fre._fre_history_values(fre_detail_changed)

    fca_kind, fca_before = fca.normalizar_fca_row(
        tipo="original",
        arquivo_origem="fca_cia_aberta_2025.csv",
        ano_origem=2025,
        linha_origem=11,
        linha={**fre_source, "DT_REFER": "2025-12-31", "ID_DOC": "73"},
    )
    _, fca_after = fca.normalizar_fca_row(
        tipo="original",
        arquivo_origem="fca_cia_aberta_2025.csv",
        ano_origem=2025,
        linha_origem=81,
        linha={**fre_source, "DT_REFER": "2025-12-31", "ID_DOC": "73", "LINK_DOC": "https://cvm.example/fca/73-rev1"},
    )
    assert fca_kind == "fca_documento"
    assert fca._fca_document_history_key(fca_before) == fca._fca_document_history_key(fca_after)
    assert fca._fca_history_values(fca_before) != fca._fca_history_values(fca_after)
    assert "linha_origem" not in fca._fca_history_values(fca_after)

    fca_child_source = {
        "Data_Referencia": "2025-12-31",
        "Versao": "1",
        "ID_Documento": "73",
        "Nome_Empresarial": "Companhia Exemplo",
        "Nome_Empresarial_Anterior": "Nome Antigo",
        "Pais_Origem": "Brasil",
    }
    fca_child_kind, fca_child_before = fca.normalizar_fca_row(
        tipo="geral",
        arquivo_origem="fca_cia_aberta_geral_2025.csv",
        ano_origem=2025,
        linha_origem=21,
        linha=fca_child_source,
    )
    _, fca_child_moved = fca.normalizar_fca_row(
        tipo="geral",
        arquivo_origem="fca_cia_aberta_geral_2025.csv",
        ano_origem=2025,
        linha_origem=91,
        linha=fca_child_source,
    )
    _, fca_child_changed = fca.normalizar_fca_row(
        tipo="geral",
        arquivo_origem="fca_cia_aberta_geral_2025.csv",
        ano_origem=2025,
        linha_origem=91,
        linha={**fca_child_source, "Nome_Empresarial_Anterior": "Nome Corrigido"},
    )
    assert fca_child_kind == "fca_geral"
    assert _history_key_adapter("fca", fca_child_kind) is None
    assert fca._fca_history_values(fca_child_before) == fca._fca_history_values(fca_child_moved)
    assert fca._fca_history_values(fca_child_before) != fca._fca_history_values(fca_child_changed)

    ipe_source = {
        "Data_Referencia": "2025-12-31",
        "Data_Entrega": "2026-03-31",
        "Versao": "1",
        "Protocolo_Entrega": "IPE-2026-0001",
        "Tipo": "Comunicado ao Mercado",
        "Assunto": "Assunto original",
    }
    ipe_kind, ipe_before = ipe.normalizar_ipe_row(
        arquivo_origem="ipe_cia_aberta_2025.csv",
        ano_origem=2025,
        linha_origem=12,
        linha=ipe_source,
    )
    _, ipe_after = ipe.normalizar_ipe_row(
        arquivo_origem="ipe_cia_aberta_2025.csv",
        ano_origem=2025,
        linha_origem=82,
        linha={**ipe_source, "Assunto": "Assunto corrigido"},
    )
    assert ipe_kind == "ipe_documento"
    assert ipe._ipe_history_key(ipe_before) == ipe._ipe_history_key(ipe_after)
    assert ipe._ipe_history_key({**ipe_after, "protocolo_entrega": None}) is None
    assert ipe._ipe_history_values(ipe_before) != ipe._ipe_history_values(ipe_after)
    assert "linha_origem" not in ipe._ipe_history_values(ipe_after)

    vlmo_source = {
        "Data_Referencia": "2025-12-31",
        "Data_Entrega": "2026-03-31",
        "Versao": "1",
        "Protocolo_Entrega": "VLMO-2026-0001",
        "Tipo": "Comunicado",
        "Link_Download": "https://cvm.example/vlmo/1",
    }
    vlmo_kind, vlmo_before = vlmo.normalizar_vlmo_row(
        arquivo_origem="vlmo_cia_aberta_2025.csv",
        ano_origem=2025,
        linha_origem=13,
        linha=vlmo_source,
    )
    _, vlmo_after = vlmo.normalizar_vlmo_row(
        arquivo_origem="vlmo_cia_aberta_2025.csv",
        ano_origem=2025,
        linha_origem=83,
        linha={**vlmo_source, "Link_Download": "https://cvm.example/vlmo/1-rev1"},
    )
    assert vlmo_kind == "vlmo_documento"
    assert vlmo._vlmo_document_history_key(vlmo_before) == vlmo._vlmo_document_history_key(vlmo_after)
    assert vlmo._vlmo_document_history_key({**vlmo_after, "protocolo_entrega": None}) is None
    assert vlmo._vlmo_history_values(vlmo_before) != vlmo._vlmo_history_values(vlmo_after)
    assert "linha_origem" not in vlmo._vlmo_history_values(vlmo_after)

    vlmo_consolidated_source = {
        "Data_Referencia": "2025-12-31",
        "Versao": "1",
        "CNPJ_Companhia": "12345678000199",
        "Empresa": "Companhia Exemplo",
        "Tipo_Movimentacao": "Compra",
        "Data_Movimentacao": "2025-11-30",
        "Quantidade": "100",
        "Preco_Unitario": "12,50",
    }
    vlmo_consolidated_kind, vlmo_consolidated_before = vlmo.normalizar_vlmo_row(
        arquivo_origem="vlmo_cia_aberta_con_2025.csv",
        ano_origem=2025,
        linha_origem=22,
        linha=vlmo_consolidated_source,
    )
    _, vlmo_consolidated_moved = vlmo.normalizar_vlmo_row(
        arquivo_origem="vlmo_cia_aberta_con_2025.csv",
        ano_origem=2025,
        linha_origem=92,
        linha=vlmo_consolidated_source,
    )
    _, vlmo_consolidated_changed = vlmo.normalizar_vlmo_row(
        arquivo_origem="vlmo_cia_aberta_con_2025.csv",
        ano_origem=2025,
        linha_origem=92,
        linha={**vlmo_consolidated_source, "Quantidade": "120"},
    )
    assert vlmo_consolidated_kind == "vlmo_consolidado"
    assert _history_key_adapter("vlmo", vlmo_consolidated_kind) is None
    assert vlmo._vlmo_history_values(vlmo_consolidated_before) == vlmo._vlmo_history_values(vlmo_consolidated_moved)
    assert vlmo._vlmo_history_values(vlmo_consolidated_before) != vlmo._vlmo_history_values(vlmo_consolidated_changed)

    cgvn_source = {
        "CNPJ_Companhia": "12345678000199",
        "Data_Referencia": "2025-12-31",
        "ID_Documento": "42",
        "Versao": "1",
        "ID_Item": "PRINCIPIO-01",
        "Pratica_Adotada": "Sim",
        "Explicacao": "Justificativa original",
    }
    cgvn_kind, cgvn_before = cgvn.normalizar_cgvn_row(
        arquivo_origem="cgvn_cia_aberta_praticas_2025.csv",
        ano_origem=2025,
        linha_origem=14,
        linha=cgvn_source,
    )
    _, cgvn_after = cgvn.normalizar_cgvn_row(
        arquivo_origem="cgvn_cia_aberta_praticas_2025.csv",
        ano_origem=2025,
        linha_origem=84,
        linha={**cgvn_source, "Explicacao": "Justificativa atualizada"},
    )
    assert cgvn_kind == "cgvn_pratica"
    assert cgvn._cgvn_practice_history_key(cgvn_before) == cgvn._cgvn_practice_history_key(cgvn_after)
    assert cgvn._cgvn_history_values(cgvn_before) != cgvn._cgvn_history_values(cgvn_after)
    assert "linha_origem" not in cgvn._cgvn_history_values(cgvn_after)

    cgvn_document_source = {
        "CNPJ_Companhia": "12345678000199",
        "Codigo_CVM": "25224",
        "Nome_Empresarial": "Companhia Exemplo",
        "Data_Referencia": "2025-12-31",
        "Data_Entrega": "2026-03-31",
        "ID_Documento": "42",
        "Versao": "1",
        "Link_Download": "https://cvm.example/cgvn/42",
    }
    cgvn_document_kind, cgvn_document_before = cgvn.normalizar_cgvn_row(
        arquivo_origem="cgvn_cia_aberta_2025.csv",
        ano_origem=2025,
        linha_origem=23,
        linha=cgvn_document_source,
    )
    _, cgvn_document_after = cgvn.normalizar_cgvn_row(
        arquivo_origem="cgvn_cia_aberta_2025.csv",
        ano_origem=2025,
        linha_origem=93,
        linha={**cgvn_document_source, "Link_Download": "https://cvm.example/cgvn/42-rev1"},
    )
    assert cgvn_document_kind == "cgvn_documento"
    assert cgvn._cgvn_document_history_key(cgvn_document_before) == cgvn._cgvn_document_history_key(cgvn_document_after)
    assert cgvn._cgvn_history_values(cgvn_document_before) != cgvn._cgvn_history_values(cgvn_document_after)
    assert "linha_origem" not in cgvn._cgvn_history_values(cgvn_document_after)


def test_unknown_runtime_member_gets_a_safe_explicit_fallback_policy() -> None:
    policy = politica_historico_para_captura(
        fonte="fca",
        row_kind="unmapped_member_rows",
        member_name="fca_cia_aberta_future_member_2025.csv",
        ano=2025,
        dataset=None,
    )

    assert policy.estrategia_identidade == "content_hash_multiset"
    assert policy.contrato_chave == "canonical-semantic-sha256-occurrences"
    assert policy.projecao_valores == "normalized_values"
    assert policy.politica_variantes == "preserve_content_occurrences"
    assert policy.politica_ausencia == "infer_removed_only_with_complete_coverage"
    assert policy.politica_arquivo_vazio == "partial"
    assert policy.origem == "unknown_member_fallback"

    raw_policy = politica_historico_para_captura(
        fonte="fca",
        row_kind="raw_csv",
        member_name="fca_cia_aberta_future_member_2025.csv",
        ano=2025,
    )
    assert raw_policy.estrategia_identidade == "content_hash_multiset"
    assert raw_policy.projecao_valores == "raw_csv_cells"


def test_unmapped_catalog_datasets_declare_the_same_raw_csv_contract_used_at_runtime() -> None:
    registrations = [item for item in listar_politicas_historico() if item.row_kind == "raw_csv"]
    assert registrations

    for registration in registrations:
        year = 2025 if "{ano}" in registration.member_name_template else None
        member_name = (
            registration.member_name_template.format(ano=year)
            if year is not None
            else registration.member_name_template
        )
        runtime_policy = politica_historico_para_captura(
            fonte=registration.fonte,
            row_kind="raw_csv",
            member_name=member_name,
            ano=year,
            dataset=registration.dataset,
        )
        assert registration.politica == runtime_policy, (
            f"raw_csv contract mismatch for {registration.fonte}/{registration.dataset}"
        )


def test_history_fixture_matrix_exercises_every_catalog_dataset_policy(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registrations = listar_politicas_historico()
    monkeypatch.setattr(
        get_settings(),
        "ingestion_history_enabled_sources",
        "cadastro,isin,dfp,itr,fre,fca,ipe,vlmo,cgvn,fii",
    )
    observed_strategies: set[str] = set()
    observed_coverage: set[str] = set()

    for registration in registrations:
        policy = registration.politica
        natural_key_fn = _history_key_adapter(registration.fonte, registration.row_kind)
        expects_key = policy.estrategia_identidade != "content_hash_multiset"
        assert (natural_key_fn is not None) == expects_key, (
            f"fixture adapter mismatch for {registration.fonte}/{registration.dataset}/"
            f"{registration.row_kind}: {policy.estrategia_identidade}"
        )
        observed_strategies.add(policy.estrategia_identidade)
        observed_coverage.add(policy.evidencia_cobertura_completa)

        year = 2025 if "{ano}" in registration.member_name_template else None
        member_name = (
            registration.member_name_template.format(ano=year)
            if year is not None
            else registration.member_name_template
        )
        run = IngestionRun(
            tipo_fonte=registration.fonte,
            ano=year,
            status="running",
            phase="capture",
        )
        db_session.add(run)
        db_session.flush()
        fixture = _history_catalog_fixture(registration.fonte, registration.dataset, policy.campos_chave)

        with HistoryWriter(
            db_session,
            run=run,
            member_name=member_name,
            row_kind=registration.row_kind,
            dataset=registration.dataset,
            source_sha256="a" * 64,
            contract_version=policy.versao_contrato,
            logical_file=member_name,
            natural_key_fn=natural_key_fn,
        ) as writer:
            assert writer.politica_historico == policy
            if policy.estrategia_identidade == "natural_key_or_content_hash_multiset":
                assert natural_key_fn is not None
                assert natural_key_fn(fixture) is not None
                assert natural_key_fn({**fixture, "protocolo_entrega": None}) is None
                assert writer.write_rows([fixture, {**fixture, "protocolo_entrega": None}]) == 2
                identity_count = writer._connection.execute(
                    "SELECT COUNT(DISTINCT identity_hash) FROM rows"
                ).fetchone()[0]
                assert identity_count == 2
            else:
                assert writer.write_rows([fixture, fixture]) == 2
                occurrence_count = writer._connection.execute("SELECT COUNT(*) FROM rows").fetchone()[0]
                assert occurrence_count == 2
            assert writer.identity_strategy == policy.estrategia_identidade

    assert observed_strategies == {
        "natural_key",
        "content_hash_multiset",
        "natural_key_or_content_hash_multiset",
    }
    assert observed_coverage == {"all_source_rows_valid", "all_source_rows_decoded"}


def test_history_comparison_fixture_matrix_covers_changes_for_every_catalog_dataset(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registrations = listar_politicas_historico()
    monkeypatch.setattr(
        get_settings(),
        "ingestion_history_enabled_sources",
        "cadastro,isin,dfp,itr,fre,fca,ipe,vlmo,cgvn,fii",
    )
    monkeypatch.setattr(history, "_artifact_store", lambda: LocalVersionedArtifactStore(tmp_path / "history"))
    start = datetime(2025, 1, 1, tzinfo=UTC)

    for index, registration in enumerate(registrations):
        policy = registration.politica
        natural_key_fn = _history_key_adapter(registration.fonte, registration.row_kind)
        year = 2025 if "{ano}" in registration.member_name_template else None
        member_name = (
            registration.member_name_template.format(ano=year)
            if year is not None
            else registration.member_name_template
        )
        baseline = _history_catalog_fixture(registration.fonte, registration.dataset, policy.campos_chave)
        changed = {**baseline, "dataset_fixture": f"{registration.dataset}-changed"}
        previous_rows = [baseline]
        current_rows = [changed]
        if policy.estrategia_identidade == "natural_key_or_content_hash_multiset":
            assert natural_key_fn is not None
            previous_rows.append({**baseline, "protocolo_entrega": None, "dataset_fixture": "fallback-before"})
            current_rows.append({**changed, "protocolo_entrega": None, "dataset_fixture": "fallback-after"})
            current_rows.reverse()

        versions = []
        for version_index, rows in enumerate((previous_rows, current_rows)):
            run = IngestionRun(
                tipo_fonte=registration.fonte,
                ano=year,
                status="running",
                phase="capture",
                started_at=start + timedelta(seconds=index * 2 + version_index),
            )
            db_session.add(run)
            db_session.flush()
            with HistoryWriter(
                db_session,
                run=run,
                member_name=member_name,
                row_kind=registration.row_kind,
                dataset=registration.dataset,
                source_sha256=("a" if version_index == 0 else "b") * 64,
                contract_version=policy.versao_contrato,
                logical_file=member_name,
                natural_key_fn=natural_key_fn,
            ) as writer:
                writer.write_rows(rows)
                version = writer.finalize()
                assert version is not None
                versions.append(version)

        changes = history.iter_history_changes(
            db_session,
            str(versions[1].id),
            member_name,
            base_version_id=str(versions[0].id),
        )["items"]
        change_types = {change["change_type"] for change in changes}
        if policy.estrategia_identidade == "natural_key":
            assert change_types == {"updated"}, f"{registration.fonte}/{registration.dataset}"
        elif policy.estrategia_identidade == "content_hash_multiset":
            assert change_types == {"removed", "inserted"}, f"{registration.fonte}/{registration.dataset}"
        else:
            assert change_types == {"updated", "removed", "inserted"}, (
                f"{registration.fonte}/{registration.dataset}"
            )


def test_normalized_history_projects_provenance_out_of_values_and_diffs(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(get_settings(), "ingestion_history_enabled_sources", "fca")
    monkeypatch.setattr(history, "_artifact_store", lambda: LocalVersionedArtifactStore(tmp_path / "history"))

    def natural_key(row: dict[str, Any]) -> dict[str, Any]:
        return {"id": row["id"]}

    captured_versions: list[IngestionHistoryVersion] = []

    for index, source_line in enumerate((10, 40)):
        run = IngestionRun(
            tipo_fonte="fca",
            ano=2025,
            status="running",
            phase="capture",
            started_at=datetime(2025, 1, 1, tzinfo=UTC) + timedelta(seconds=index),
        )
        db_session.add(run)
        db_session.flush()
        row = {
            "id": "stable-record",
            "value": "same CVM value",
            "arquivo_origem": f"capture-{index}.csv",
            "ano_origem": 2025 + index,
            "linha_origem": source_line,
            "companhia_id": f"internal-company-{index}",
            "hash_origem": f"source-hash-{index}",
            "normalized_hash": f"normalized-hash-{index}",
            "natural_key": f"serialized-key-{index}",
            "row_kind": "unmapped_member_rows",
        }
        with HistoryWriter(
            db_session,
            run=run,
            member_name="fca_future_member_2025.csv",
            row_kind="unmapped_member_rows",
            dataset="fca_future_member",
            source_sha256=("a" if index == 0 else "b") * 64,
            contract_version="normalized-record-v1",
            logical_file="fca_2025.zip",
            natural_key_fn=natural_key,
        ) as writer:
            writer.write_rows([row])
            version = writer.finalize()
            assert version is not None
            captured_versions.append(version)

    changes = history.iter_history_changes(
        db_session,
        str(captured_versions[1].id),
        "fca_future_member_2025.csv",
        base_version_id=str(captured_versions[0].id),
    )
    records = history.iter_history_records(
        db_session,
        str(captured_versions[1].id),
        "fca_future_member_2025.csv",
        limit=1,
    )

    assert changes["items"] == []
    assert records["items"][0]["values"] == {"id": "stable-record", "value": "same CVM value"}
