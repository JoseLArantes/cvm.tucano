from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable, Sequence
from itertools import chain
from typing import Any

import httpx
from sqlalchemy import case, insert, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from sqlalchemy.orm.util import identity_key

from app.core.config import get_settings
from app.models.fca import (
    FcaAuditor,
    FcaDepartamentoAcionistas,
    FcaDocumento,
    FcaDri,
    FcaEndereco,
    FcaGeral,
    FcaValorMobiliario,
)
from app.models.ingestion import IngestionRow
from app.models.sincronizacao import ExecucaoSincronizacao, HistoricoAlteracaoCampo
from app.services.ingestion.acquisition import annotate_probe_with_sha_confirmation, probe_remote_source
from app.services.ingestion.change_tracking import (
    compare_member_with_previous,
    finalize_member_change_summary,
    previous_successful_members,
    reconcile_promoted_rows,
)
from app.services.ingestion.dedup import buscar_execucao_hash_existente
from app.services.ingestion.lifecycle import (
    build_custom_remote_probe,
    capture_member_lifecycle_snapshot,
    upsert_artifact_snapshot,
)
from app.services.ingestion.normalizers import (
    gerar_hash_canonico,
    normalizar_cnpj,
    normalizar_cnpj_opcional,
    normalizar_data,
    normalizar_inteiro,
    normalizar_sigla_uf,
    normalizar_texto,
)
from app.services.ingestion.quality import enforce_quality_gate
from app.services.ingestion.quarantine import create_quarantine_item
from app.services.ingestion.resolver import (
    STATUS_PROVISIONAL_CREATED,
    STATUS_RESOLVED,
    ResolverInput,
    get_cached_companhia_entry,
    limpar_caches_resolver,
    persist_resolution_result,
    register_document_header,
    resolve_companhia,
)
from app.services.ingestion.source_registry import listar_datasets
from app.services.ingestion.sql_batches import iter_lookup_batches, iter_parameter_batches, mapping_parameter_width
from app.services.ingestion.staging import (
    create_run,
    iter_staged_member_chunks,
    iter_zip_csv_members,
    member_has_successful_match,
    purge_member_success_rows,
    register_file,
    safe_promote_chunk,
    stage_csv_payload,
    update_run_state,
)
from app.services.ingestion.summary import build_contadores_quality_summary, build_quality_summary
from app.services.ingestion.validation import (
    build_natural_key,
    classify_duplicate,
    invalid_result,
    update_member_schema_validation,
    validate_member_header,
    write_validation_result,
)
from app.services.sincronizacao_fre import _agora, _digitos, _equivalente, _registrar_quarentena

_BATCH_COMMIT_LINHAS = 5000
_PROMOTE_CHUNK_SIZE = 1000
_HISTORY_BATCH_SIZE = 1000
_HISTORY_METADATA_FIELDS = {
    "linha_origem", "linha", "arquivo_origem", "hash_origem", "hash_sem_mercado", "row_fingerprint",
    "ano_origem", "companhia_id",
}


def _fca_history_values(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key not in _HISTORY_METADATA_FIELDS}


def _fca_document_history_key(row: dict[str, Any]) -> dict[str, Any]:
    return {"id_documento": row.get("id_documento"), "versao": row.get("versao")}


_PROMOTED_ROW_KINDS = {
    "fca_documento",
    "fca_geral",
    "fca_endereco",
    "fca_dri",
    "fca_auditor",
    "fca_valor_mobiliario",
    "fca_departamento_acionistas",
}


def map_fca_members(ano: int) -> tuple[dict[str, str], dict[str, str], set[str], set[str]]:
    datasets = listar_datasets("fca")
    row_kind_map = {
        item.render_member_name(ano=ano): item.row_kind or "" for item in datasets if item.row_kind is not None
    }
    dataset_map = {item.render_member_name(ano=ano): item.dataset for item in datasets}
    required = {item.render_member_name(ano=ano) for item in datasets if item.obrigatorio}
    optional = {item.render_member_name(ano=ano) for item in datasets if not item.obrigatorio}
    return row_kind_map, dataset_map, required, optional


def _download(url: str, *, timeout: float) -> bytes:
    response = httpx.get(url, timeout=timeout)
    response.raise_for_status()
    return response.content


def normalizar_fca_row(
    *,
    tipo: str,
    arquivo_origem: str,
    ano_origem: int,
    linha_origem: int,
    linha: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    if tipo == "original":
        data_referencia = normalizar_data(linha.get("DT_REFER"))
        versao = normalizar_inteiro(linha.get("VERSAO"))
        id_documento = normalizar_inteiro(linha.get("ID_DOC"))
        if data_referencia is None or versao is None or id_documento is None:
            raise ValueError("campo_obrigatorio_ausente")
        return (
            "fca_documento",
            {
                "cnpj_companhia": normalizar_cnpj(str(linha.get("CNPJ_CIA", ""))),
                "codigo_cvm": normalizar_inteiro(linha.get("CD_CVM")),
                "data_referencia": data_referencia,
                "versao": versao,
                "denominacao_companhia": normalizar_texto(linha.get("DENOM_CIA")),
                "categoria_documento": normalizar_texto(linha.get("CATEG_DOC")),
                "id_documento": id_documento,
                "data_recebimento": normalizar_data(linha.get("DT_RECEB")),
                "link_documento": normalizar_texto(linha.get("LINK_DOC")),
                "arquivo_origem": arquivo_origem,
                "ano_origem": ano_origem,
                "linha_origem": linha_origem,
            },
        )

    cnpj_companhia = normalizar_cnpj_opcional(linha.get("CNPJ_Companhia"))
    data_referencia = normalizar_data(linha.get("Data_Referencia"))
    versao = normalizar_inteiro(linha.get("Versao"))
    id_documento = normalizar_inteiro(linha.get("ID_Documento"))
    if data_referencia is None or versao is None or id_documento is None:
        raise ValueError("campo_obrigatorio_ausente")

    base = {
        "cnpj_companhia": cnpj_companhia,
        "data_referencia": data_referencia,
        "versao": versao,
        "id_documento": id_documento,
        "nome_empresarial": normalizar_texto(linha.get("Nome_Empresarial")),
        "arquivo_origem": arquivo_origem,
        "ano_origem": ano_origem,
        "linha_origem": linha_origem,
    }

    if tipo == "geral":
        return (
            "fca_geral",
            base
            | {
                "codigo_cvm": normalizar_inteiro(linha.get("Codigo_CVM")),
                "data_nome_empresarial": normalizar_data(linha.get("Data_Nome_Empresarial")),
                "nome_empresarial_anterior": normalizar_texto(linha.get("Nome_Empresarial_Anterior")),
                "data_constituicao": normalizar_data(linha.get("Data_Constituicao")),
                "data_registro_cvm": normalizar_data(linha.get("Data_Registro_CVM")),
                "categoria_registro_cvm": normalizar_texto(linha.get("Categoria_Registro_CVM")),
                "data_categoria_registro_cvm": normalizar_data(linha.get("Data_Categoria_Registro_CVM")),
                "situacao_registro_cvm": normalizar_texto(linha.get("Situacao_Registro_CVM")),
                "data_situacao_registro_cvm": normalizar_data(linha.get("Data_Situacao_Registro_CVM")),
                "pais_origem": normalizar_texto(linha.get("Pais_Origem")),
                "pais_custodia_valores_mobiliarios": normalizar_texto(linha.get("Pais_Custodia_Valores_Mobiliarios")),
                "setor_atividade": normalizar_texto(linha.get("Setor_Atividade")),
                "descricao_atividade": normalizar_texto(linha.get("Descricao_Atividade")),
                "situacao_emissor": normalizar_texto(linha.get("Situacao_Emissor")),
                "data_situacao_emissor": normalizar_data(linha.get("Data_Situacao_Emissor")),
                "especie_controle_acionario": normalizar_texto(linha.get("Especie_Controle_Acionario")),
                "data_especie_controle_acionario": normalizar_data(linha.get("Data_Especie_Controle_Acionario")),
                "dia_encerramento_exercicio_social": normalizar_inteiro(linha.get("Dia_Encerramento_Exercicio_Social")),
                "mes_encerramento_exercicio_social": normalizar_inteiro(linha.get("Mes_Encerramento_Exercicio_Social")),
                "data_alteracao_exercicio_social": normalizar_data(linha.get("Data_Alteracao_Exercicio_Social")),
                "pagina_web": normalizar_texto(linha.get("Pagina_Web")),
            },
        )
    if tipo == "endereco":
        return (
            "fca_endereco",
            base
            | {
                "tipo_endereco": normalizar_texto(linha.get("Tipo_Endereco")),
                "logradouro": normalizar_texto(linha.get("Logradouro")),
                "complemento": normalizar_texto(linha.get("Complemento")),
                "bairro": normalizar_texto(linha.get("Bairro")),
                "cidade": normalizar_texto(linha.get("Cidade")),
                "sigla_uf": normalizar_sigla_uf(linha.get("Sigla_UF")),
                "pais": normalizar_texto(linha.get("Pais")),
                "cep": _digitos(linha.get("CEP")),
                "caixa_postal": normalizar_texto(linha.get("Caixa_Postal")),
                "ddi_telefone": _digitos(linha.get("DDI_Telefone")),
                "ddd_telefone": _digitos(linha.get("DDD_Telefone")),
                "telefone": _digitos(linha.get("Telefone")),
                "ddi_fax": _digitos(linha.get("DDI_Fax")),
                "ddd_fax": _digitos(linha.get("DDD_Fax")),
                "fax": _digitos(linha.get("Fax")),
                "email": normalizar_texto(linha.get("Email")),
            },
        )
    if tipo == "dri":
        return (
            "fca_dri",
            base
            | {
                "tipo_responsavel": normalizar_texto(linha.get("Tipo_Responsavel")),
                "nome_dri": normalizar_texto(linha.get("Responsavel")),
                "cpf_responsavel": _digitos(linha.get("CPF_Responsavel")),
                "tipo_endereco": normalizar_texto(linha.get("Tipo_Endereco")),
                "logradouro": normalizar_texto(linha.get("Logradouro")),
                "complemento": normalizar_texto(linha.get("Complemento")),
                "bairro": normalizar_texto(linha.get("Bairro")),
                "cidade": normalizar_texto(linha.get("Cidade")),
                "sigla_uf": normalizar_sigla_uf(linha.get("Sigla_UF")),
                "uf": normalizar_texto(linha.get("UF")),
                "pais": normalizar_texto(linha.get("Pais")),
                "cep": _digitos(linha.get("CEP")),
                "ddi_telefone": _digitos(linha.get("DDI_Telefone")),
                "ddd_telefone": _digitos(linha.get("DDD_Telefone")),
                "telefone": _digitos(linha.get("Telefone")),
                "ddi_fax": _digitos(linha.get("DDI_Fax")),
                "ddd_fax": _digitos(linha.get("DDD_Fax")),
                "fax": _digitos(linha.get("Fax")),
                "email_dri": normalizar_texto(linha.get("Email")),
                "data_inicio_atuacao": normalizar_data(linha.get("Data_Inicio_Atuacao")),
                "data_fim_atuacao": normalizar_data(linha.get("Data_Fim_Atuacao")),
            },
        )
    if tipo == "auditor":
        return (
            "fca_auditor",
            base
            | {
                "nome_auditor": normalizar_texto(linha.get("Auditor")),
                "cpf_cnpj_auditor": _digitos(linha.get("CPF_CNPJ_Auditor")),
                "codigo_cvm_auditor": normalizar_texto(linha.get("Codigo_CVM_Auditor")),
                "origem_auditor": normalizar_texto(linha.get("Origem_Auditor")),
                "data_inicio_atuacao_auditor": normalizar_data(linha.get("Data_Inicio_Atuacao_Auditor")),
                "data_fim_atuacao_auditor": normalizar_data(linha.get("Data_Fim_Atuacao_Auditor")),
                "responsavel_tecnico": normalizar_texto(linha.get("Responsavel_Tecnico")),
                "cpf_responsavel_tecnico": _digitos(linha.get("CPF_Responsavel_Tecnico")),
                "data_inicio_atuacao_responsavel_tecnico": normalizar_data(
                    linha.get("Data_Inicio_Atuacao_Responsavel_Tecnico")
                ),
                "data_fim_atuacao_responsavel_tecnico": normalizar_data(
                    linha.get("Data_Fim_Atuacao_Responsavel_Tecnico")
                ),
            },
        )
    if tipo == "valor_mobiliario":
        return (
            "fca_valor_mobiliario",
            base
            | {
                "tipo_valor_mobiliario": normalizar_texto(linha.get("Valor_Mobiliario")),
                "sigla_classe_acao_preferencial": normalizar_texto(linha.get("Sigla_Classe_Acao_Preferencial")),
                "classe_acao_preferencial": normalizar_texto(linha.get("Classe_Acao_Preferencial")),
                "codigo_negociacao": normalizar_texto(linha.get("Codigo_Negociacao")),
                "composicao_bdr_unit": normalizar_texto(linha.get("Composicao_BDR_Unit")),
                "mercado": normalizar_texto(linha.get("Mercado")),
                "sigla_entidade_administradora": normalizar_texto(linha.get("Sigla_Entidade_Administradora")),
                "entidade_administradora": normalizar_texto(linha.get("Entidade_Administradora")),
                "data_inicio_negociacao": normalizar_data(linha.get("Data_Inicio_Negociacao")),
                "data_fim_negociacao": normalizar_data(linha.get("Data_Fim_Negociacao")),
                "segmento": normalizar_texto(linha.get("Segmento")),
                "data_inicio_listagem": normalizar_data(linha.get("Data_Inicio_Listagem")),
                "data_fim_listagem": normalizar_data(linha.get("Data_Fim_Listagem")),
            },
        )
    if tipo == "escriturador":
        return (
            "fca_escriturador",
            base
            | {
                "escriturador": normalizar_texto(linha.get("Escriturador")),
                "cnpj_escriturador": normalizar_cnpj_opcional(linha.get("CNPJ_Escriturador")),
                "tipo_endereco": normalizar_texto(linha.get("Tipo_Endereco")),
                "logradouro": normalizar_texto(linha.get("Logradouro")),
                "complemento": normalizar_texto(linha.get("Complemento")),
                "bairro": normalizar_texto(linha.get("Bairro")),
                "cidade": normalizar_texto(linha.get("Cidade")),
                "sigla_uf": normalizar_sigla_uf(linha.get("Sigla_UF")),
                "pais": normalizar_texto(linha.get("Pais")),
                "cep": _digitos(linha.get("CEP")),
                "ddi_telefone": _digitos(linha.get("DDI_Telefone")),
                "ddd_telefone": _digitos(linha.get("DDD_Telefone")),
                "telefone": _digitos(linha.get("Telefone")),
                "ddi_fax": _digitos(linha.get("DDI_Fax")),
                "ddd_fax": _digitos(linha.get("DDD_Fax")),
                "fax": _digitos(linha.get("Fax")),
                "email": normalizar_texto(linha.get("Email")),
                "data_inicio_atuacao": normalizar_data(linha.get("Data_Inicio_Atuacao")),
                "data_fim_atuacao": normalizar_data(linha.get("Data_Fim_Atuacao")),
            },
        )
    if tipo == "canal_divulgacao":
        return (
            "fca_canal_divulgacao",
            base
            | {
                "canal_divulgacao": normalizar_texto(linha.get("Canal_Divulgacao")),
                "sigla_uf": normalizar_sigla_uf(linha.get("Sigla_UF")),
            },
        )
    if tipo == "departamento_acionistas":
        return (
            "fca_departamento_acionistas",
            base
            | {
                "contato": normalizar_texto(linha.get("Contato")),
                "data_inicio_contato": normalizar_data(linha.get("Data_Inicio_Contato")),
                "data_fim_contato": normalizar_data(linha.get("Data_Fim_Contato")),
                "tipo_endereco": normalizar_texto(linha.get("Tipo_Endereco")),
                "logradouro": normalizar_texto(linha.get("Logradouro")),
                "complemento": normalizar_texto(linha.get("Complemento")),
                "bairro": normalizar_texto(linha.get("Bairro")),
                "cidade": normalizar_texto(linha.get("Cidade")),
                "sigla_uf": normalizar_sigla_uf(linha.get("Sigla_UF")),
                "pais": normalizar_texto(linha.get("Pais")),
                "cep": _digitos(linha.get("CEP")),
                "ddi_telefone": _digitos(linha.get("DDI_Telefone")),
                "ddd_telefone": _digitos(linha.get("DDD_Telefone")),
                "telefone": _digitos(linha.get("Telefone")),
                "ddi_fax": _digitos(linha.get("DDI_Fax")),
                "ddd_fax": _digitos(linha.get("DDD_Fax")),
                "fax": _digitos(linha.get("Fax")),
                "email": normalizar_texto(linha.get("Email")),
            },
        )
    if tipo == "pais_estrangeiro_negociacao":
        return (
            "fca_pais_estrangeiro_negociacao",
            base
            | {
                "pais": normalizar_texto(linha.get("Pais")),
                "data_admissao_negociacao": normalizar_data(linha.get("Data_Admissao_Negociacao")),
            },
        )
    raise ValueError(f"tipo_fca_nao_suportado: {tipo}")


def _resolver_input_from_data(dados: dict[str, Any]) -> ResolverInput:
    return ResolverInput(
        cnpj_companhia=dados.get("cnpj_companhia"),
        codigo_cvm=dados.get("codigo_cvm"),
        denominacao_companhia=dados.get("denominacao_companhia") or dados.get("nome_empresarial"),
        tipo_formulario="FCA",
        id_documento=dados.get("id_documento"),
        versao=dados.get("versao"),
        data_referencia=dados.get("data_referencia"),
    )


def _seed_fca_header_map(db: Session, *, ano: int) -> dict[tuple[str | None, int | None, int | None, Any], Any]:
    header_map: dict[tuple[str | None, int | None, int | None, Any], Any] = {}
    documentos = db.scalars(select(FcaDocumento).where(FcaDocumento.ano_origem == ano)).all()
    for documento in documentos:
        if documento.companhia_id is None:
            continue
        register_document_header(
            header_map,
            tipo_formulario="FCA",
            id_documento=documento.id_documento,
            versao=documento.versao,
            data_referencia=documento.data_referencia,
            companhia_id=documento.companhia_id,
            cnpj_companhia=documento.cnpj_companhia,
            codigo_cvm=documento.codigo_cvm,
            confidence="media",
        )
    return header_map


def _fca_promotion_spec(
    row_kind: str, dados: dict[str, Any]
) -> tuple[type[Any] | None, str | None, tuple[str, ...] | None, set[str] | None]:
    if row_kind == "fca_documento":
        return (
            FcaDocumento,
            "fca_documentos",
            ("id_documento", "versao", "data_referencia"),
            {
                "companhia_id",
                "cnpj_companhia",
                "codigo_cvm",
                "denominacao_companhia",
                "categoria_documento",
                "data_recebimento",
                "link_documento",
            },
        )
    if row_kind == "fca_geral":
        return (
            FcaGeral,
            "fca_geral",
            ("id_documento", "versao", "data_referencia", "cnpj_companhia"),
            set(dados)
            - {
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "arquivo_origem",
                "ano_origem",
                "linha_origem",
                "hash_origem",
            },
        )
    if row_kind == "fca_endereco":
        return (
            FcaEndereco,
            "fca_enderecos",
            (
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "tipo_endereco",
                "logradouro",
                "cep",
            ),
            set(dados)
            - {
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "tipo_endereco",
                "logradouro",
                "cep",
                "arquivo_origem",
                "ano_origem",
                "linha_origem",
                "hash_origem",
            },
        )
    if row_kind == "fca_dri":
        return (
            FcaDri,
            "fca_dri",
            (
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "cpf_responsavel",
                "tipo_responsavel",
                "data_inicio_atuacao",
                "tipo_endereco",
                "logradouro",
                "cep",
                "telefone",
                "email_dri",
            ),
            set(dados)
            - {
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "cpf_responsavel",
                "tipo_responsavel",
                "data_inicio_atuacao",
                "tipo_endereco",
                "logradouro",
                "cep",
                "telefone",
                "email_dri",
                "arquivo_origem",
                "ano_origem",
                "linha_origem",
                "hash_origem",
            },
        )
    if row_kind == "fca_auditor":
        return (
            FcaAuditor,
            "fca_auditores",
            (
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "cpf_cnpj_auditor",
                "codigo_cvm_auditor",
                "data_inicio_atuacao_auditor",
                "data_fim_atuacao_auditor",
                "responsavel_tecnico",
                "cpf_responsavel_tecnico",
                "data_inicio_atuacao_responsavel_tecnico",
            ),
            set(dados)
            - {
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "cpf_cnpj_auditor",
                "codigo_cvm_auditor",
                "data_inicio_atuacao_auditor",
                "data_fim_atuacao_auditor",
                "responsavel_tecnico",
                "cpf_responsavel_tecnico",
                "data_inicio_atuacao_responsavel_tecnico",
                "arquivo_origem",
                "ano_origem",
                "linha_origem",
                "hash_origem",
            },
        )
    if row_kind == "fca_valor_mobiliario":
        return (
            FcaValorMobiliario,
            "fca_valores_mobiliarios",
            (
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "tipo_valor_mobiliario",
                "codigo_negociacao",
                "mercado",
                "sigla_classe_acao_preferencial",
                "classe_acao_preferencial",
                "composicao_bdr_unit",
                "data_inicio_negociacao",
                "data_fim_negociacao",
                "data_inicio_listagem",
                "data_fim_listagem",
            ),
            set(dados)
            - {
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "tipo_valor_mobiliario",
                "codigo_negociacao",
                "mercado",
                "sigla_classe_acao_preferencial",
                "classe_acao_preferencial",
                "composicao_bdr_unit",
                "data_inicio_negociacao",
                "data_fim_negociacao",
                "data_inicio_listagem",
                "data_fim_listagem",
                "arquivo_origem",
                "ano_origem",
                "linha_origem",
                "hash_origem",
            },
        )
    if row_kind == "fca_departamento_acionistas":
        return (
            FcaDepartamentoAcionistas,
            "fca_departamentos_acionistas",
            (
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "contato",
                "email",
                "tipo_endereco",
            ),
            set(dados)
            - {
                "id_documento",
                "versao",
                "data_referencia",
                "cnpj_companhia",
                "contato",
                "email",
                "tipo_endereco",
                "arquivo_origem",
                "ano_origem",
                "linha_origem",
                "hash_origem",
            },
        )
    return None, None, None, None


def _key_tuple(dados: dict[str, Any], campos_chave: tuple[str, ...]) -> tuple[Any, ...]:
    return tuple(dados[campo] for campo in campos_chave)


def _build_key_clause(model: type[Any], campos_chave: tuple[str, ...], chaves: Sequence[tuple[Any, ...]]) -> Any:
    if len(campos_chave) == 1:
        return getattr(model, campos_chave[0]).in_([chave[0] for chave in chaves])
    return tuple_(*[getattr(model, campo) for campo in campos_chave]).in_(list(chaves))


def _load_existing_rows(
    db: Session,
    *,
    model: type[Any],
    campos_chave: tuple[str, ...],
    campos_select: Sequence[str],
    chaves: list[tuple[Any, ...]],
) -> dict[tuple[Any, ...], dict[str, Any]]:
    if not chaves:
        return {}
    colunas = [getattr(model, campo) for campo in campos_select]
    existentes: dict[tuple[Any, ...], dict[str, Any]] = {}
    for batch in iter_lookup_batches(chaves, parameter_width=len(campos_chave)):
        rows = db.execute(select(*colunas).where(_build_key_clause(model, campos_chave, batch))).mappings()
        for row in rows:
            item = dict(row)
            existentes[tuple(item[campo] for campo in campos_chave)] = item
    return existentes


def _expire_updated_instances(db: Session, model: type[Any], ids: Iterable[Any]) -> None:
    for item_id in ids:
        instance = db.identity_map.get(identity_key(class_=model, ident=(item_id,)))
        if instance is not None:
            db.expire(instance)


def _is_postgresql(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _prepare_promocao(dados: dict[str, Any]) -> dict[str, Any]:
    dados_promocao = dict(dados)
    dados_promocao["hash_origem"] = gerar_hash_canonico(
        {k: v for k, v in dados_promocao.items() if k != "linha_origem"}
    )
    return dados_promocao


def _promote_fca_chunk(
    db: Session,
    *,
    row_kind: str,
    linhas_promovidas: list[tuple[IngestionRow, dict[str, Any]]],
    execucao_id: Any,
    contadores: dict[str, int],
) -> None:
    safe_promote_chunk(
        db,
        promote_func=_promote_fca_chunk_internal,
        linhas_promovidas=linhas_promovidas,
        execucao_id=execucao_id,
        contadores=contadores,
        registrar_quarentena_fn=_registrar_quarentena,
        row_kind=row_kind,
    )


def _promote_fca_chunk_internal(
    db: Session,
    *,
    row_kind: str,
    linhas_promovidas: list[tuple[IngestionRow, dict[str, Any]]],
    execucao_id: Any,
    contadores: dict[str, int],
) -> None:
    if _is_postgresql(db):
        _promote_fca_chunk_postgresql(
            db,
            row_kind=row_kind,
            linhas_promovidas=linhas_promovidas,
            execucao_id=execucao_id,
            contadores=contadores,
        )
        return
    _promote_fca_chunk_fallback(
        db,
        row_kind=row_kind,
        linhas_promovidas=linhas_promovidas,
        execucao_id=execucao_id,
        contadores=contadores,
    )


def _promote_fca_chunk_postgresql(
    db: Session,
    *,
    row_kind: str,
    linhas_promovidas: list[tuple[IngestionRow, dict[str, Any]]],
    execucao_id: Any,
    contadores: dict[str, int],
) -> None:
    if not linhas_promovidas:
        return
    model, entidade, campos_chave, campos_negocio = _fca_promotion_spec(row_kind, linhas_promovidas[0][1])
    if model is None or entidade is None or campos_chave is None or campos_negocio is None:
        contadores["inalterados"] += len(linhas_promovidas)
        return
    agora = _agora()
    preparados_por_chave: dict[tuple[Any, ...], dict[str, Any]] = {}
    for _row, dados in linhas_promovidas:
        preparado = _prepare_promocao(dados)
        preparados_por_chave[_key_tuple(preparado, campos_chave)] = preparado
    preparados = list(preparados_por_chave.values())
    chaves = list(preparados_por_chave)
    existentes_hash_por_chave = _load_existing_rows(
        db,
        model=model,
        campos_chave=campos_chave,
        campos_select=("id", *campos_chave, "hash_origem"),
        chaves=chaves,
    )
    chaves_com_mudanca = [
        chave
        for chave, dados in preparados_por_chave.items()
        if (existente := existentes_hash_por_chave.get(chave)) is not None
        and existente["hash_origem"] != dados["hash_origem"]
    ]
    existentes_por_chave = _load_existing_rows(
        db,
        model=model,
        campos_chave=campos_chave,
        campos_select=("id", *campos_chave, *campos_negocio),
        chaves=chaves_com_mudanca,
    )
    historicos: list[dict[str, Any]] = []
    payload_upsert: list[dict[str, Any]] = []
    for dados in preparados:
        chave = _key_tuple(dados, campos_chave)
        existente_hash = existentes_hash_por_chave.get(chave)
        if existente_hash is None:
            contadores["inseridos"] += 1
            row_id = uuid.uuid4()
        elif existente_hash["hash_origem"] == dados["hash_origem"]:
            contadores["inalterados"] += 1
            row_id = existente_hash["id"]
        else:
            row_id = existente_hash["id"]
            existente = existentes_por_chave[chave]
            houve_alteracao = False
            for campo in campos_negocio:
                antigo = existente[campo]
                novo = dados[campo]
                if _equivalente(antigo, novo):
                    continue
                houve_alteracao = True
                historicos.append(
                    {
                        "entidade": entidade,
                        "entidade_id": existente["id"],
                        "companhia_id": dados.get("companhia_id"),
                        "campo": campo,
                        "valor_anterior": None if antigo is None else str(antigo),
                        "valor_novo": None if novo is None else str(novo),
                        "alterado_em": agora,
                        "execucao_sincronizacao_id": execucao_id,
                        "arquivo_origem": dados["arquivo_origem"],
                        "ano_origem": dados["ano_origem"],
                    }
                )
            if houve_alteracao:
                contadores["atualizados"] += 1
            else:
                contadores["inalterados"] += 1
        payload_upsert.append(
            {
                "id": row_id,
                **dados,
                "criado_em": agora,
                "sincronizado_em": agora,
                "alterado_em": agora,
            }
        )
    if payload_upsert:
        stmt = pg_insert(model).values(payload_upsert)
        business_change_expression = or_(
            *[getattr(model, campo).is_distinct_from(getattr(stmt.excluded, campo)) for campo in sorted(campos_negocio)]
        )
        update_columns = {
            campo: getattr(stmt.excluded, campo)
            for campo in sorted(
                {
                    *campos_negocio,
                    "arquivo_origem",
                    "ano_origem",
                    "linha_origem",
                    "hash_origem",
                    "sincronizado_em",
                }
            )
        }
        update_columns["alterado_em"] = case(
            (business_change_expression, stmt.excluded.alterado_em),
            else_=model.alterado_em,
        )
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=[getattr(model, campo) for campo in campos_chave],
                set_=update_columns,
            )
        )
        db.flush()
    if historicos:
        for batch in iter_parameter_batches(historicos, parameter_width=mapping_parameter_width(historicos)):
            db.execute(insert(HistoricoAlteracaoCampo), batch)


def _promote_fca_chunk_fallback(
    db: Session,
    *,
    row_kind: str,
    linhas_promovidas: list[tuple[IngestionRow, dict[str, Any]]],
    execucao_id: Any,
    contadores: dict[str, int],
) -> None:
    if not linhas_promovidas:
        return
    model, entidade, campos_chave, campos_negocio = _fca_promotion_spec(row_kind, linhas_promovidas[0][1])
    if model is None or entidade is None or campos_chave is None or campos_negocio is None:
        contadores["inalterados"] += len(linhas_promovidas)
        return
    agora = _agora()
    preparados = [(row, _prepare_promocao(dados)) for row, dados in linhas_promovidas]
    chaves = list(dict.fromkeys(_key_tuple(dados, campos_chave) for _, dados in preparados))
    existentes_hash_por_chave = _load_existing_rows(
        db,
        model=model,
        campos_chave=campos_chave,
        campos_select=("id", *campos_chave, "hash_origem"),
        chaves=chaves,
    )
    chaves_com_mudanca = list(
        dict.fromkeys(
            chave
            for _row, dados in preparados
            if (chave := _key_tuple(dados, campos_chave)) in existentes_hash_por_chave
            and existentes_hash_por_chave[chave]["hash_origem"] != dados["hash_origem"]
        )
    )
    existentes_por_chave = _load_existing_rows(
        db,
        model=model,
        campos_chave=campos_chave,
        campos_select=("id", *campos_chave, *campos_negocio),
        chaves=chaves_com_mudanca,
    )
    payload_insercao: list[dict[str, Any]] = []
    historicos: list[dict[str, Any]] = []
    chaves_no_lote: dict[tuple[Any, ...], dict[str, Any]] = {}
    payload_atualizacao: dict[Any, dict[str, Any]] = {}
    for _row, dados in preparados:
        chave = _key_tuple(dados, campos_chave)
        existente_lote = chaves_no_lote.get(chave)
        if existente_lote is not None:
            for campo in campos_negocio:
                if campo in dados and dados[campo] is not None and dados[campo] != existente_lote.get(campo):
                    existente_lote[campo] = dados[campo]
            existente_lote["arquivo_origem"] = dados["arquivo_origem"]
            existente_lote["ano_origem"] = dados["ano_origem"]
            existente_lote["linha_origem"] = dados["linha_origem"]
            existente_lote["hash_origem"] = dados["hash_origem"]
            contadores["atualizados"] += 1
            continue
        existente_hash = existentes_hash_por_chave.get(chave)
        if existente_hash is None:
            chaves_no_lote[chave] = dados
            novo_id = uuid.uuid4()
            payload_insercao.append(
                {"id": novo_id, **dados, "criado_em": agora, "sincronizado_em": agora, "alterado_em": agora}
            )
            contadores["inseridos"] += 1
            continue
        if existente_hash["hash_origem"] == dados["hash_origem"]:
            atualizacao = payload_atualizacao.setdefault(
                existente_hash["id"],
                {
                    "id": existente_hash["id"],
                    "sincronizado_em": agora,
                    "arquivo_origem": dados["arquivo_origem"],
                    "ano_origem": dados["ano_origem"],
                    "linha_origem": dados["linha_origem"],
                    "hash_origem": dados["hash_origem"],
                },
            )
            atualizacao["sincronizado_em"] = agora
            atualizacao["arquivo_origem"] = dados["arquivo_origem"]
            atualizacao["ano_origem"] = dados["ano_origem"]
            atualizacao["linha_origem"] = dados["linha_origem"]
            atualizacao["hash_origem"] = dados["hash_origem"]
            contadores["inalterados"] += 1
            continue
        existente = existentes_por_chave[chave]
        alteracoes: dict[str, tuple[Any, Any]] = {}
        for campo in campos_negocio:
            antigo = existente[campo]
            novo = dados[campo]
            if not _equivalente(antigo, novo):
                alteracoes[campo] = (antigo, novo)
        atualizacao = payload_atualizacao.setdefault(
            existente["id"],
            {
                "id": existente["id"],
                "sincronizado_em": agora,
                "arquivo_origem": dados["arquivo_origem"],
                "ano_origem": dados["ano_origem"],
                "linha_origem": dados["linha_origem"],
                "hash_origem": dados["hash_origem"],
            },
        )
        atualizacao["sincronizado_em"] = agora
        atualizacao["arquivo_origem"] = dados["arquivo_origem"]
        atualizacao["ano_origem"] = dados["ano_origem"]
        atualizacao["linha_origem"] = dados["linha_origem"]
        atualizacao["hash_origem"] = dados["hash_origem"]
        if not alteracoes:
            contadores["inalterados"] += 1
        else:
            for campo, (_, novo) in alteracoes.items():
                atualizacao[campo] = novo
            atualizacao["alterado_em"] = agora
            contadores["atualizados"] += 1
            for campo, (antigo, novo) in alteracoes.items():
                historicos.append(
                    {
                        "entidade": entidade,
                        "entidade_id": existente["id"],
                        "companhia_id": dados.get("companhia_id"),
                        "campo": campo,
                        "valor_anterior": None if antigo is None else str(antigo),
                        "valor_novo": None if novo is None else str(novo),
                        "alterado_em": agora,
                        "execucao_sincronizacao_id": execucao_id,
                        "arquivo_origem": dados["arquivo_origem"],
                        "ano_origem": dados["ano_origem"],
                    }
                )
    if payload_insercao:
        for batch in iter_parameter_batches(payload_insercao, parameter_width=mapping_parameter_width(payload_insercao)):
            if _is_postgresql(db):
                db.execute(pg_insert(model).values(batch).on_conflict_do_nothing())
                db.flush()
            else:
                db.execute(insert(model), batch)
    if payload_atualizacao:
        db.bulk_update_mappings(model, list(payload_atualizacao.values()))
        _expire_updated_instances(db, model, payload_atualizacao.keys())
    if historicos:
        for batch in iter_parameter_batches(historicos, parameter_width=mapping_parameter_width(historicos)):
            db.execute(insert(HistoricoAlteracaoCampo), batch)


def _promote_fca_row(
    db: Session,
    *,
    row_kind: str,
    row: IngestionRow,
    dados: dict[str, Any],
    execucao_id: Any,
    contadores: dict[str, int],
) -> None:
    _promote_fca_chunk(
        db,
        row_kind=row_kind,
        linhas_promovidas=[(row, dados)],
        execucao_id=execucao_id,
        contadores=contadores,
    )


def _process_fca_rows(
    db: Session,
    *,
    execucao: ExecucaoSincronizacao,
    run: Any,
    ano: int,
    staged_members: list[tuple[Any, list[IngestionRow]]],
    promote_enabled: bool,
    contadores: dict[str, int] | None = None,
    seen_by_row_kind: dict[str, dict[str, dict[str, Any]]] | None = None,
    header_map: dict[tuple[str | None, int | None, int | None, Any], Any] | None = None,
) -> dict[str, int]:
    _, member_type_map, _, _ = map_fca_members(ano)
    if contadores is None:
        contadores = {"lidas": 0, "inseridos": 0, "atualizados": 0, "inalterados": 0, "rejeitados": 0}
    if seen_by_row_kind is None:
        seen_by_row_kind = {}
    if header_map is None:
        header_map = {}
    ordered_members = sorted(
        staged_members,
        key=lambda item: (0 if item[0].member_name == f"fca_cia_aberta_{ano}.csv" else 1, item[0].member_name),
    )
    for member, rows in ordered_members:
        _process_fca_member(
            db,
            execucao=execucao,
            run=run,
            ano=ano,
            member=member,
            promote_enabled=promote_enabled,
            contadores=contadores,
            seen_by_row_kind=seen_by_row_kind,
            header_map=header_map,
            rows=rows,
            member_type_map=member_type_map,
        )

    update_run_state(run, phase="promote", quality_summary=build_contadores_quality_summary(contadores))
    return contadores


def _process_fca_member(
    db: Session,
    *,
    execucao: ExecucaoSincronizacao,
    run: Any,
    ano: int,
    member: Any,
    promote_enabled: bool,
    contadores: dict[str, int],
    seen_by_row_kind: dict[str, dict[str, dict[str, Any]]],
    header_map: dict[tuple[str | None, int | None, int | None, Any], Any],
    rows: list[IngestionRow] | None = None,
    chunk_size: int | None = None,
    member_type_map: dict[str, str] | None = None,
) -> None:
    from app.services.ingestion.history import HistoryWriter

    _, local_member_type_map, _, _ = map_fca_members(ano)
    member_type_map = member_type_map or local_member_type_map
    current_row_kinds_by_model: dict[type[Any], set[str]] = {}
    chunks = iter([rows]) if rows is not None else iter_staged_member_chunks(
        db, member_id=member.id, chunk_size=chunk_size or _PROMOTE_CHUNK_SIZE
    )
    first_rows = next(chunks, [])
    schema_result = validate_member_header(first_rows[0].row_kind if first_rows else "desconhecido", member.header)
    update_member_schema_validation(member, result=schema_result)
    if schema_result.status == "invalid":
        contadores["members_invalid_schema"] = contadores.get("members_invalid_schema", 0) + 1
        contadores["lidas"] += member.row_count
        contadores["rejeitados"] += member.row_count
        return

    tipo = member_type_map[member.member_name]
    history_writers: dict[str, Any] = {}
    history_batches: dict[str, list[dict[str, Any]]] = {}
    rejected_before = contadores["rejeitados"]
    if first_rows:
        first_model, _, _, _ = _fca_promotion_spec(first_rows[0].row_kind, {})
        if first_model is not None:
            current_row_kinds_by_model.setdefault(first_model, set()).add(first_rows[0].row_kind)
    for chunk_rows in chain([first_rows], chunks):
        linhas_promovidas: list[tuple[IngestionRow, dict[str, Any]]] = []
        for row in chunk_rows:
            contadores["lidas"] += 1
            try:
                row_kind, dados = normalizar_fca_row(
                    tipo=tipo,
                    arquivo_origem=row.arquivo_origem,
                    ano_origem=ano,
                    linha_origem=row.linha_origem,
                    linha=row.raw_data,
                )
            except Exception as exc:
                result = invalid_result(
                    f"normalizacao_invalida: {exc}",
                    details={"erro": str(exc)},
                    repairable=True,
                )
                write_validation_result(db, ingestion_row=row, result=result)
                create_quarantine_item(
                    db,
                    ingestion_row=row,
                    result=result,
                    execucao_sincronizacao_id=execucao.id,
                    legacy_reason=f"normalizacao_invalida: {exc}",
                )
                _registrar_quarentena(
                    db,
                    execucao_id=execucao.id,
                    arquivo_origem=row.arquivo_origem,
                    ano_origem=ano,
                    linha_origem=row.linha_origem,
                    motivo=f"normalizacao_invalida: {exc}",
                    dados_originais=row.raw_data,
                )
                contadores["rejeitados"] += 1
                continue

            writer = history_writers.get(row_kind)
            if writer is None:
                writer = HistoryWriter(
                    db,
                    run=run,
                    member_name=member.member_name,
                    source_sha256=member.member_sha256,
                    contract_version="fca-normalized-v1",
                    row_kind=row_kind,
                    natural_key_fn=_fca_document_history_key if row_kind == "fca_documento" else None,
                )
                history_writers[row_kind] = writer
                history_batches[row_kind] = []
            history_batch = history_batches[row_kind]
            history_batch.append(_fca_history_values(dados))
            if len(history_batch) >= _HISTORY_BATCH_SIZE:
                writer.write_rows(history_batch)
                history_batch.clear()

            natural_key = build_natural_key(row_kind, dados)
            duplicate_result = classify_duplicate(
                row_kind=row_kind,
                natural_key=natural_key,
                normalized_hash=gerar_hash_canonico(dados),
                normalized_data=dados,
                seen_by_key=seen_by_row_kind.setdefault(row_kind, {}),
            )
            if duplicate_result.status == "ignored_duplicate":
                write_validation_result(
                    db, ingestion_row=row, result=duplicate_result, normalized_data=dados, natural_key=natural_key
                )
                contadores["inalterados"] += 1
                continue
            if duplicate_result.status == "invalid":
                write_validation_result(
                    db, ingestion_row=row, result=duplicate_result, normalized_data=dados, natural_key=natural_key
                )
                create_quarantine_item(
                    db, ingestion_row=row, result=duplicate_result, execucao_sincronizacao_id=execucao.id
                )
                _registrar_quarentena(
                    db,
                    execucao_id=execucao.id,
                    arquivo_origem=row.arquivo_origem,
                    ano_origem=ano,
                    linha_origem=row.linha_origem,
                    motivo=duplicate_result.reason_code or "chave_natural_duplicada_conflitante",
                    dados_originais=row.raw_data,
                )
                contadores["rejeitados"] += 1
                continue

            resolver_result = resolve_companhia(
                db,
                _resolver_input_from_data(dados),
                header_map=header_map,
                provisional_enabled=True,
            )
            if resolver_result.status not in {STATUS_RESOLVED, STATUS_PROVISIONAL_CREATED}:
                result = invalid_result(
                    resolver_result.resolution_method or "companhia_nao_encontrada",
                    details=resolver_result.details,
                    repairable=True,
                )
                write_validation_result(
                    db, ingestion_row=row, result=result, normalized_data=dados, natural_key=natural_key
                )
                create_quarantine_item(db, ingestion_row=row, result=result, execucao_sincronizacao_id=execucao.id)
                _registrar_quarentena(
                    db,
                    execucao_id=execucao.id,
                    arquivo_origem=row.arquivo_origem,
                    ano_origem=ano,
                    linha_origem=row.linha_origem,
                    motivo=resolver_result.resolution_method or "companhia_nao_encontrada",
                    dados_originais=row.raw_data,
                )
                contadores["rejeitados"] += 1
                continue

            persist_resolution_result(db, ingestion_row=row, result=resolver_result)
            companhia = get_cached_companhia_entry(db, resolver_result.companhia_id) if resolver_result.companhia_id else None
            dados["companhia_id"] = resolver_result.companhia_id
            if dados.get("cnpj_companhia") is None and companhia is not None:
                dados["cnpj_companhia"] = companhia.cnpj_companhia
            if row_kind in {"fca_documento", "fca_geral"} and dados.get("codigo_cvm") is None and companhia is not None:
                dados["codigo_cvm"] = companhia.codigo_cvm

            write_validation_result(
                db, ingestion_row=row, result=duplicate_result, normalized_data=dados, natural_key=natural_key
            )
            if promote_enabled and row_kind in _PROMOTED_ROW_KINDS:
                model, _, _, _ = _fca_promotion_spec(row_kind, dados)
                if model is not None:
                    current_row_kinds_by_model.setdefault(model, set()).add(row_kind)
                linhas_promovidas.append((row, dados))
                if len(linhas_promovidas) >= _PROMOTE_CHUNK_SIZE:
                    _promote_fca_chunk(
                        db,
                        row_kind=row_kind,
                        linhas_promovidas=linhas_promovidas,
                        execucao_id=execucao.id,
                        contadores=contadores,
                    )
                    linhas_promovidas = []
            else:
                contadores["inalterados"] += 1

            if row_kind == "fca_documento" and resolver_result.companhia_id is not None:
                register_document_header(
                    header_map,
                    tipo_formulario="FCA",
                    id_documento=dados.get("id_documento"),
                    versao=dados.get("versao"),
                    data_referencia=dados.get("data_referencia"),
                    companhia_id=resolver_result.companhia_id,
                    cnpj_companhia=dados.get("cnpj_companhia"),
                    codigo_cvm=dados.get("codigo_cvm"),
                )

            if contadores["lidas"] % _BATCH_COMMIT_LINHAS == 0:
                update_run_state(
                    run, phase="promote", quality_summary=build_contadores_quality_summary(contadores)
                )
                execucao.total_linhas_lidas = contadores["lidas"]
                execucao.total_inseridos = contadores["inseridos"]
                execucao.total_atualizados = contadores["atualizados"]
                execucao.total_inalterados = contadores["inalterados"]
                execucao.total_rejeitados = contadores["rejeitados"]
                db.commit()
        if promote_enabled and linhas_promovidas:
            _promote_fca_chunk(
                db,
                row_kind=linhas_promovidas[0][0].row_kind,
                linhas_promovidas=linhas_promovidas,
                execucao_id=execucao.id,
                contadores=contadores,
            )

    reconciled_deleted = 0
    for model, row_kinds in current_row_kinds_by_model.items():
        reconciled_deleted += reconcile_promoted_rows(
            db,
            model=model,
            ingestion_run_id=run.id,
            ingestion_file_member_id=member.id,
            arquivo_origem=member.member_name,
            ano_origem=ano,
            row_kinds=row_kinds,
        )
    if reconciled_deleted:
        contadores["reconciled_deleted"] = contadores.get("reconciled_deleted", 0) + reconciled_deleted
    complete = contadores["rejeitados"] == rejected_before
    for row_kind, writer in history_writers.items():
        pending = history_batches[row_kind]
        if pending:
            writer.write_rows(pending)
        writer.finalize(complete=complete, coverage_message=None if complete else "linhas_rejeitadas")
        writer.close()


def _ordered_fca_members(payload: bytes, *, ano: int) -> list[tuple[str, bytes]]:
    order_map = {item.render_member_name(ano=ano): idx for idx, item in enumerate(listar_datasets("fca"))}
    return sorted(iter_zip_csv_members(payload), key=lambda item: (order_map.get(item[0], 999), item[0]))


def sincronizar_fca(
    db: Session,
    ano: int,
    task_id: str | None = None,
    force_reimport: bool = False,
    downloader: Any | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    limpar_caches_resolver()
    custom_downloader = downloader is not None
    downloader = downloader or (lambda url: _download(url, timeout=300))
    arquivo_zip = f"fca_cia_aberta_{ano}.zip"
    url = f"{settings.cvm_base_url}/CIA_ABERTA/DOC/FCA/DADOS/{arquivo_zip}"
    execucao = ExecucaoSincronizacao(
        tipo_fonte="fca", ano=ano, id_tarefa=task_id, arquivo=arquivo_zip, url=url, status="em_execucao"
    )
    db.add(execucao)
    db.commit()
    db.refresh(execucao)

    run = create_run(
        db,
        tipo_fonte="fca",
        ano=ano,
        execucao_sincronizacao_id=execucao.id,
        requested_by_task_id=task_id,
        phase="acquire",
    )
    db.commit()
    db.refresh(run)
    row_kind_map, _, required_members, optional_members = map_fca_members(ano)
    from app.services.ingestion.history import has_complete_member_history

    history_baseline_complete = has_complete_member_history(
        db,
        tipo_fonte="fca",
        ano=ano,
        member_names=required_members,
        row_kind="raw_csv",
    )

    try:
        remote_probe = (
            build_custom_remote_probe(source_url=url)
            if custom_downloader
            else probe_remote_source(
                db,
                run=run,
                tipo_fonte="fca",
                ano=ano,
                source_url=url,
            )
        )
        update_run_state(run, phase="acquire", remote_probe=remote_probe)
        if remote_probe.get("decision") == "unchanged" and not force_reimport and history_baseline_complete:
            upsert_artifact_snapshot(
                db,
                run=run,
                source_url=url,
                source_filename=arquivo_zip,
                remote_probe=remote_probe,
                ingestion_file=None,
                status="sem_alteracao",
            )
            execucao.status = "sem_alteracao"
            execucao.finalizada_em = _agora()
            update_run_state(
                run,
                status="sem_alteracao",
                phase="complete",
                message=remote_probe.get("decision_reason"),
                remote_probe=remote_probe,
                finished_at=_agora(),
            )
            db.commit()
            return {"execucao_id": str(execucao.id), "status": "sem_alteracao"}

        payload = downloader(url)
        hash_arquivo = hashlib.sha256(payload).hexdigest()
        remote_probe = annotate_probe_with_sha_confirmation(
            remote_probe,
            current_sha256=hash_arquivo,
            previous_sha256=hash_arquivo if buscar_execucao_hash_existente(
                db,
                tipo_fonte="fca",
                ano=ano,
                hash_arquivo=hash_arquivo,
                execucao_atual_id=execucao.id,
            )
            is not None
            else None,
        )
        execucao.hash_arquivo = hash_arquivo

        anterior = buscar_execucao_hash_existente(
            db,
            tipo_fonte="fca",
            ano=ano,
            hash_arquivo=hash_arquivo,
            execucao_atual_id=execucao.id,
        )
        if anterior is not None and not force_reimport and history_baseline_complete:
            upsert_artifact_snapshot(
                db,
                run=run,
                source_url=url,
                source_filename=arquivo_zip,
                remote_probe=remote_probe,
                ingestion_file=None,
                status="sem_alteracao",
            )
            execucao.status = "sem_alteracao"
            execucao.finalizada_em = _agora()
            update_run_state(
                run,
                status="sem_alteracao",
                phase="complete",
                message="download_sha_igual_referencia",
                remote_probe=remote_probe,
                finished_at=_agora(),
            )
            db.commit()
            return {"execucao_id": str(execucao.id), "status": "sem_alteracao"}

        ingestion_file = register_file(
            db, ingestion_run=run, source_url=url, source_filename=arquivo_zip, payload=payload, is_zip=True
        )
        artifact_snapshot = upsert_artifact_snapshot(
            db,
            run=run,
            source_url=url,
            source_filename=arquivo_zip,
            remote_probe=remote_probe,
            ingestion_file=ingestion_file,
            status="downloaded",
        )
        update_run_state(run, phase="stage")
        db.commit()
        db.refresh(run)
        db.refresh(execucao)

        contadores = {"lidas": 0, "inseridos": 0, "atualizados": 0, "inalterados": 0, "rejeitados": 0}
        membros_inalterados = 0
        seen_by_row_kind: dict[str, dict[str, dict[str, Any]]] = {}
        header_map = _seed_fca_header_map(db, ano=ano)
        staged_names: set[str] = set()
        staged_rows_purged = 0
        previous_members = previous_successful_members(
            db,
            tipo_fonte="fca",
            ano=ano,
            current_run_id=run.id,
        )
        change_summary = finalize_member_change_summary(
            current_member_names=[],
            previous_members=previous_members,
            required_members=required_members,
            optional_members=optional_members,
        )

        from app.services.ingestion.history import has_complete_member_history, record_raw_csv_history

        for member_name, member_payload in _ordered_fca_members(payload, ano=ano):
            staged_names.add(member_name)
            record_raw_csv_history(
                db,
                run=run,
                member_name=member_name,
                payload=member_payload,
                source_sha256=hashlib.sha256(member_payload).hexdigest(),
                logical_file=arquivo_zip,
            )
            normalized_history_ready = has_complete_member_history(
                db,
                tipo_fonte="fca",
                ano=ano,
                member_names=(member_name,),
                row_kind=row_kind_map.get(member_name),
            )
            if member_has_successful_match(
                db,
                tipo_fonte="fca",
                ano=ano,
                member_name=member_name,
                member_sha256=hashlib.sha256(member_payload).hexdigest(),
                current_run_id=run.id,
            ) and normalized_history_ready:
                membros_inalterados += 1
                lifecycle = capture_member_lifecycle_snapshot(
                    db,
                    artifact_snapshot=artifact_snapshot,
                    tipo_fonte="fca",
                    ano=ano,
                    current_run_id=run.id,
                    member_name=member_name,
                    payload=member_payload,
                    row_kind=row_kind_map.get(member_name, "desconhecido"),
                    required_member=member_name in required_members,
                    schema_status="reused",
                    schema_message="member_sha256_reused",
                    lifecycle_status="member_skipped",
                )
                if lifecycle["delivery_delta"] is not None:
                    delivery_changed = list(change_summary.get("delivery_index_changed", []))
                    delivery_changed.append({"member_name": member_name, **lifecycle["delivery_delta"]})
                    change_summary["delivery_index_changed"] = delivery_changed
                update_run_state(
                    run,
                    phase="stage",
                    change_summary=change_summary,
                    quality_summary=build_contadores_quality_summary(
                        contadores,
                        extras={"members_skipped": membros_inalterados, "staged_rows_purged": staged_rows_purged},
                    ),
                )
                db.commit()
                db.refresh(run)
                db.refresh(execucao)
                continue
            member, rows = stage_csv_payload(
                db,
                ingestion_run=run,
                ingestion_file=ingestion_file,
                payload=member_payload,
                member_name=member_name,
                arquivo_origem=member_name,
                ano_origem=ano,
                row_kind=row_kind_map.get(member_name, "desconhecido"),
            )
            update_run_state(run, phase="stage", change_summary=change_summary)
            db.commit()
            db.refresh(run)
            db.refresh(execucao)
            _process_fca_rows(
                db,
                execucao=execucao,
                run=run,
                ano=ano,
                staged_members=[(member, rows)],
                promote_enabled=settings.ingestion_promote_enabled,
                contadores=contadores,
                seen_by_row_kind=seen_by_row_kind,
                header_map=header_map,
            )
            member = db.get(type(member), member.id) or member
            lifecycle = capture_member_lifecycle_snapshot(
                db,
                artifact_snapshot=artifact_snapshot,
                tipo_fonte="fca",
                ano=ano,
                current_run_id=run.id,
                member_name=member_name,
                payload=member_payload,
                row_kind=row_kind_map.get(member_name, "desconhecido"),
                required_member=member_name in required_members,
                schema_status=member.schema_status,
                schema_message=member.schema_message,
                lifecycle_status="processed",
                ingestion_file_member_id=member.id,
            )
            change_summary = compare_member_with_previous(
                member=member,
                previous_members=previous_members,
                change_summary=change_summary,
            )
            if lifecycle["delivery_delta"] is not None:
                delivery_changed = list(change_summary.get("delivery_index_changed", []))
                delivery_changed.append({"member_name": member_name, **lifecycle["delivery_delta"]})
                change_summary["delivery_index_changed"] = delivery_changed
            staged_rows_purged += purge_member_success_rows(db, ingestion_file_member_id=member.id)
            db.commit()
            db.refresh(run)
            db.refresh(execucao)

        faltando = sorted(required_members - optional_members - staged_names)
        if faltando:
            raise ValueError(f"arquivo_nao_esperado_ausente: {','.join(faltando)}")
        change_summary = finalize_member_change_summary(
            current_member_names=staged_names,
            previous_members=previous_members,
            required_members=required_members,
            optional_members=optional_members,
            change_summary=change_summary,
        )
        quality_summary = build_quality_summary(db, ingestion_run_id=run.id)
        quality_summary["members_skipped"] = membros_inalterados
        quality_summary["staged_rows_purged"] = staged_rows_purged
        quality_summary["reconciled_deleted"] = contadores.get("reconciled_deleted", 0)
        status_execucao, mensagem_status = enforce_quality_gate(quality_summary=quality_summary)
        execucao.total_linhas_lidas = contadores["lidas"]
        execucao.total_inseridos = contadores["inseridos"]
        execucao.total_atualizados = contadores["atualizados"]
        execucao.total_inalterados = contadores["inalterados"]
        execucao.total_rejeitados = contadores["rejeitados"]
        execucao.status = status_execucao
        execucao.finalizada_em = _agora()
        update_run_state(
            run,
            status=status_execucao,
            phase="complete",
            quality_summary=quality_summary,
            change_summary=change_summary,
            remote_probe=remote_probe,
            message=mensagem_status,
            finished_at=_agora(),
        )
        artifact_snapshot.status = status_execucao
        db.commit()
        return {
            "execucao_id": str(execucao.id),
            "status": "sucesso",
            "total_linhas_lidas": contadores["lidas"],
            "total_inseridos": contadores["inseridos"],
            "total_atualizados": contadores["atualizados"],
            "total_inalterados": contadores["inalterados"],
            "total_rejeitados": contadores["rejeitados"],
        }
    except Exception as exc:
        db.rollback()
        execucao_erro = db.get(ExecucaoSincronizacao, execucao.id)
        if execucao_erro is not None:
            execucao_erro.status = "falha"
            execucao_erro.mensagem_erro = str(exc)
            execucao_erro.finalizada_em = _agora()
        run_erro = db.get(type(run), run.id)
        if run_erro is not None:
            update_run_state(run_erro, status="falha", phase="complete", message=str(exc), finished_at=_agora())
        db.commit()
        raise
