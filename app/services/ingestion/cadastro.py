from __future__ import annotations

import hashlib
import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.companhia import Companhia
from app.models.identidade import CompanhiaIdentificador, CompanhiaMercado, CompanhiaRegistroCvm
from app.models.sincronizacao import ExecucaoSincronizacao
from app.services.ingestion.cnpj_registry import cnpj_tem_digitos_validos, resolver_cnpj_cadastro
from app.services.ingestion.dedup import buscar_execucao_hash_existente
from app.services.ingestion.lifecycle import (
    extract_delivery_rows,
    record_member_snapshot,
    resolve_delivery_index_role,
    upsert_artifact_snapshot,
)
from app.services.ingestion.normalizers import (
    gerar_hash_canonico,
    normalizar_cnpj_opcional,
    normalizar_codigo_cvm,
    normalizar_data,
    normalizar_nome_emissor_chave,
    normalizar_texto,
    normalizar_tipo_mercado,
)
from app.services.ingestion.resolver import limpar_caches_resolver
from app.services.ingestion.scheduling import adotar_ou_criar_execucao_sincronizacao
from app.services.ingestion.source_registry import dataset_por_member_name

ARQUIVO_CADASTRO_ABERTA = "cad_cia_aberta.csv"
ARQUIVO_CADASTRO_ESTRANGEIRA = "cad_cia_estrang.csv"
ARQUIVO_LOGICO_CADASTRO = f"{ARQUIVO_CADASTRO_ABERTA}+{ARQUIVO_CADASTRO_ESTRANGEIRA}"
FONTE_CADASTRO_ABERTA = "cad_cia_aberta"
FONTE_CADASTRO_ESTRANGEIRA = "cad_cia_estrang"
_logger = logging.getLogger(__name__)
_HISTORY_METADATA_FIELDS = {
    "linha_origem", "arquivo_origem", "ano_origem", "hash_origem", "hash_sem_mercado",
    "row_fingerprint", "companhia_id",
}


def _cadastro_history_values(row: dict[str, Any]) -> dict[str, Any]:
    values = {key: value for key, value in row.items() if key not in _HISTORY_METADATA_FIELDS}
    values["cnpj_companhia_origem"] = row.get("cnpj_companhia_origem", row.get("cnpj_companhia"))
    values.pop("tipo_mercado", None)
    return values


def _cadastro_history_key(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("codigo_cvm") is not None:
        return {
            "fonte_cadastro": row.get("fonte_cadastro"),
            "codigo_cvm": row.get("codigo_cvm"),
        }
    cnpj_origem = row.get("cnpj_companhia_origem", row.get("cnpj_companhia"))
    if not cnpj_tem_digitos_validos(cnpj_origem):
        raise ValueError("cadastro_history_identity_requires_valid_source_cnpj_or_cvm")
    return {
        "fonte_cadastro": row.get("fonte_cadastro"),
        "cnpj_companhia_origem": cnpj_origem,
    }


def _cadastro_history_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, tuple[dict[str, Any], set[str]]]] = {}
    for row in rows:
        identity_hash = gerar_hash_canonico(_cadastro_history_key(row))
        values = _cadastro_history_values(row)
        market = normalizar_tipo_mercado(row.get("tipo_mercado"))
        variant_hash = gerar_hash_canonico(values)
        variants = grouped.setdefault(identity_hash, {})
        variant = variants.get(variant_hash)
        if variant is None:
            variant = (values, set())
            variants[variant_hash] = variant
        if market:
            variant[1].add(market)

    history_rows: list[dict[str, Any]] = []
    for identity_hash in sorted(grouped):
        for variant_hash in sorted(grouped[identity_hash]):
            values, markets = grouped[identity_hash][variant_hash]
            history_rows.append({**values, "tipos_mercado": sorted(markets)})
    return history_rows


_CAMPOS_NEGOCIO_REGISTRO_CVM = (
    "denominacao_social",
    "denominacao_comercial",
    "pais_origem",
    "situacao_registro",
    "data_registro",
    "data_constituicao",
    "data_cancelamento",
    "motivo_cancelamento",
    "data_inicio_situacao",
    "setor_atividade",
    "categoria_registro",
    "data_inicio_categoria",
    "situacao_emissor",
    "data_inicio_situacao_emissor",
    "controle_acionario",
    "endereco",
    "responsavel",
    "auditor",
    "cnpj_auditor",
)

_CAMPOS_NEGOCIO_COMPANHIA = (
    "cnpj_companhia",
    "codigo_cvm",
    "denominacao_social",
    "denominacao_comercial",
    "situacao_registro",
    "data_registro",
    "data_constituicao",
    "data_cancelamento",
    "motivo_cancelamento",
    "data_inicio_situacao",
    "setor_atividade",
    "tipo_mercado",
    "categoria_registro",
    "data_inicio_categoria",
    "situacao_emissor",
    "data_inicio_situacao_emissor",
    "controle_acionario",
    "endereco",
    "responsavel",
    "auditor",
    "cnpj_auditor",
    "tipo_emissor",
    "fonte_identidade_principal",
    "qualidade_identidade",
)


@dataclass(frozen=True)
class CadastroNormalizationResult:
    status: str
    data: dict[str, Any] | None
    reason_code: str | None = None
    details: dict[str, Any] | None = None


def _agora() -> datetime:
    return datetime.now(UTC)


def _decode_csv(payload: bytes) -> str:
    for encoding in ("utf-8-sig", "latin1"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError("csv", payload, 0, 1, "Falha ao decodificar CSV")


def _normalizar_endereco(row: dict[str, Any], *, prefixo: str = "") -> dict[str, Any]:
    suffix = prefixo
    return {
        "tipo_endereco": normalizar_texto(row.get(f"TP_ENDER{suffix}")),
        "logradouro": normalizar_texto(row.get(f"LOGRADOURO{suffix}")),
        "complemento": normalizar_texto(row.get(f"COMPL{suffix}")),
        "bairro": normalizar_texto(row.get(f"BAIRRO{suffix}")),
        "municipio": normalizar_texto(row.get(f"MUN{suffix}")),
        "uf": normalizar_texto(row.get(f"UF{suffix}")),
        "pais": normalizar_texto(row.get(f"PAIS{suffix}")),
        "cep": normalizar_texto(row.get(f"CEP{suffix}")),
        "ddd_telefone": normalizar_texto(row.get(f"DDD_TEL{suffix}")),
        "telefone": normalizar_texto(row.get(f"TEL{suffix}")),
        "ddd_fax": normalizar_texto(row.get(f"DDD_FAX{suffix}")),
        "fax": normalizar_texto(row.get(f"FAX{suffix}")),
        "email": normalizar_texto(row.get(f"EMAIL{suffix}")),
    }


def _normalizar_responsavel(row: dict[str, Any]) -> dict[str, Any]:
    data_inicio = normalizar_data(row.get("DT_INI_RESP"))
    return {
        "tipo_responsavel": normalizar_texto(row.get("TP_RESP")),
        "nome_responsavel": normalizar_texto(row.get("RESP")),
        "data_inicio_responsavel": data_inicio.isoformat() if data_inicio is not None else None,
        "logradouro": normalizar_texto(row.get("LOGRADOURO_RESP")),
        "complemento": normalizar_texto(row.get("COMPL_RESP")),
        "bairro": normalizar_texto(row.get("BAIRRO_RESP")),
        "municipio": normalizar_texto(row.get("MUN_RESP")),
        "uf": normalizar_texto(row.get("UF_RESP")),
        "pais": normalizar_texto(row.get("PAIS_RESP")),
        "cep": normalizar_texto(row.get("CEP_RESP")),
        "ddd_telefone": normalizar_texto(row.get("DDD_TEL_RESP")),
        "telefone": normalizar_texto(row.get("TEL_RESP")),
        "ddd_fax": normalizar_texto(row.get("DDD_FAX_RESP")),
        "fax": normalizar_texto(row.get("FAX_RESP")),
        "email": normalizar_texto(row.get("EMAIL_RESP")),
    }


def normalizar_linha_cadastro_aberta(
    row: dict[str, Any],
    *,
    linha_origem: int,
    arquivo_origem: str = ARQUIVO_CADASTRO_ABERTA,
) -> CadastroNormalizationResult:
    codigo_cvm = normalizar_codigo_cvm(row.get("CD_CVM"))
    denominacao_social = normalizar_texto(row.get("DENOM_SOCIAL"))
    resolucao_cnpj = resolver_cnpj_cadastro(
        row.get("CNPJ_CIA"),
        arquivo_origem=arquivo_origem,
        linha_origem=linha_origem,
        codigo_cvm=codigo_cvm,
        denominacao_social=denominacao_social,
    )
    cnpj_companhia = resolucao_cnpj.cnpj_canonico
    diagnostico_cnpj = resolucao_cnpj.diagnostico
    detalhes = {"diagnostico_cnpj": diagnostico_cnpj} if diagnostico_cnpj is not None else None
    if cnpj_companhia is None and codigo_cvm is None:
        return CadastroNormalizationResult(
            status="invalid",
            data=None,
            reason_code="identidade_ausente",
            details={"linha_origem": linha_origem, **(detalhes or {})},
        )
    if denominacao_social is None:
        return CadastroNormalizationResult(
            status="invalid",
            data=None,
            reason_code="denominacao_social_ausente",
            details={"linha_origem": linha_origem, **(detalhes or {})},
        )

    endereco = _normalizar_endereco(row)
    responsavel = _normalizar_responsavel(row)
    data: dict[str, Any] = {
        "fonte_cadastro": FONTE_CADASTRO_ABERTA,
        "arquivo_origem": arquivo_origem,
        "linha_origem": linha_origem,
        "ano_origem": None,
        "cnpj_companhia": cnpj_companhia,
        "codigo_cvm": codigo_cvm,
        "denominacao_social": denominacao_social,
        "denominacao_comercial": normalizar_texto(row.get("DENOM_COMERC")),
        "nome_emissor_chave": normalizar_nome_emissor_chave(denominacao_social),
        "pais_origem": normalizar_texto(row.get("PAIS")),
        "situacao_registro": normalizar_texto(row.get("SIT")),
        "data_registro": normalizar_data(row.get("DT_REG")),
        "data_constituicao": normalizar_data(row.get("DT_CONST")),
        "data_cancelamento": normalizar_data(row.get("DT_CANCEL")),
        "motivo_cancelamento": normalizar_texto(row.get("MOTIVO_CANCEL")),
        "data_inicio_situacao": normalizar_data(row.get("DT_INI_SIT")),
        "setor_atividade": normalizar_texto(row.get("SETOR_ATIV")),
        "setor_atividade_origem": row.get("SETOR_ATIV"),
        "tipo_mercado": normalizar_tipo_mercado(row.get("TP_MERC")),
        "categoria_registro": normalizar_texto(row.get("CATEG_REG")),
        "data_inicio_categoria": normalizar_data(row.get("DT_INI_CATEG")),
        "situacao_emissor": normalizar_texto(row.get("SIT_EMISSOR")),
        "data_inicio_situacao_emissor": normalizar_data(row.get("DT_INI_SIT_EMISSOR")),
        "controle_acionario": normalizar_texto(row.get("CONTROLE_ACIONARIO")),
        "endereco": endereco,
        "responsavel": responsavel,
        "auditor": normalizar_texto(row.get("AUDITOR")),
        "cnpj_auditor": normalizar_cnpj_opcional(row.get("CNPJ_AUDITOR")),
    }
    if resolucao_cnpj.cnpj_origem != cnpj_companhia:
        data["cnpj_companhia_origem"] = resolucao_cnpj.cnpj_origem
    data["hash_sem_mercado"] = gerar_hash_canonico(
        {k: v for k, v in data.items() if k not in {"tipo_mercado", "hash_origem", "hash_sem_mercado"}}
    )
    data["hash_origem"] = gerar_hash_canonico({k: v for k, v in data.items() if k != "hash_origem"})
    return CadastroNormalizationResult(status="valid", data=data, details=detalhes)


def normalizar_linha_cadastro_estrangeira(
    row: dict[str, Any],
    *,
    linha_origem: int,
    arquivo_origem: str = ARQUIVO_CADASTRO_ESTRANGEIRA,
) -> CadastroNormalizationResult:
    codigo_cvm = normalizar_codigo_cvm(row.get("CD_CVM"))
    denominacao_social = normalizar_texto(row.get("DENOM_SOCIAL"))
    resolucao_cnpj = resolver_cnpj_cadastro(
        row.get("CNPJ"),
        arquivo_origem=arquivo_origem,
        linha_origem=linha_origem,
        codigo_cvm=codigo_cvm,
        denominacao_social=denominacao_social,
    )
    cnpj_companhia = resolucao_cnpj.cnpj_canonico
    diagnostico_cnpj = resolucao_cnpj.diagnostico
    detalhes = {"diagnostico_cnpj": diagnostico_cnpj} if diagnostico_cnpj is not None else None
    if cnpj_companhia is None and codigo_cvm is None:
        return CadastroNormalizationResult(
            status="invalid",
            data=None,
            reason_code="identidade_ausente",
            details={"linha_origem": linha_origem, **(detalhes or {})},
        )
    if denominacao_social is None:
        return CadastroNormalizationResult(
            status="invalid",
            data=None,
            reason_code="denominacao_social_ausente",
            details={"linha_origem": linha_origem, **(detalhes or {})},
        )

    data: dict[str, Any] = {
        "fonte_cadastro": FONTE_CADASTRO_ESTRANGEIRA,
        "arquivo_origem": arquivo_origem,
        "linha_origem": linha_origem,
        "ano_origem": None,
        "cnpj_companhia": cnpj_companhia,
        "codigo_cvm": codigo_cvm,
        "denominacao_social": denominacao_social,
        "denominacao_comercial": normalizar_texto(row.get("DENOM_COMERC")),
        "nome_emissor_chave": normalizar_nome_emissor_chave(denominacao_social),
        "pais_origem": normalizar_texto(row.get("PAIS_ORIGEM")),
        "situacao_registro": normalizar_texto(row.get("SIT")),
        "data_registro": normalizar_data(row.get("DT_REG")),
        "data_constituicao": normalizar_data(row.get("DT_CONST")),
        "data_cancelamento": normalizar_data(row.get("DT_CANCEL")),
        "motivo_cancelamento": normalizar_texto(row.get("MOTIVO_CANCEL")),
        "data_inicio_situacao": normalizar_data(row.get("DT_INI_SIT")),
        "setor_atividade": normalizar_texto(row.get("SETOR_ATIV")),
        "setor_atividade_origem": row.get("SETOR_ATIV"),
        "tipo_mercado": None,
        "categoria_registro": normalizar_texto(row.get("CATEG_REG")),
        "data_inicio_categoria": normalizar_data(row.get("DT_INI_CATEG")),
        "situacao_emissor": normalizar_texto(row.get("SIT_EMISSOR")),
        "data_inicio_situacao_emissor": normalizar_data(row.get("DT_INI_SIT_EMISSOR")),
        "controle_acionario": normalizar_texto(row.get("CONTROLE_ACIONARIO")),
        "endereco": {},
        "responsavel": {},
        "auditor": normalizar_texto(row.get("AUDITOR")),
        "cnpj_auditor": normalizar_cnpj_opcional(row.get("CNPJ_AUDITOR")),
    }
    if resolucao_cnpj.cnpj_origem != cnpj_companhia:
        data["cnpj_companhia_origem"] = resolucao_cnpj.cnpj_origem
    data["hash_sem_mercado"] = gerar_hash_canonico(
        {k: v for k, v in data.items() if k not in {"tipo_mercado", "hash_origem", "hash_sem_mercado"}}
    )
    data["hash_origem"] = gerar_hash_canonico({k: v for k, v in data.items() if k != "hash_origem"})
    return CadastroNormalizationResult(status="valid", data=data, details=detalhes)


def selecionar_registro_canonico(registros: Iterable[dict[str, Any]]) -> dict[str, Any]:
    registros_lista = list(registros)
    return sorted(registros_lista, key=_chave_ordenacao_registro)[0]


def _chave_ordenacao_registro(registro: dict[str, Any]) -> tuple[int, int, int, int, int, int]:
    situacao = (registro.get("situacao_registro") or "").upper()
    fonte = registro.get("fonte_cadastro")
    return (
        0 if situacao == "ATIVO" else 1,
        0 if registro.get("data_cancelamento") is None else 1,
        -_ordinal(registro.get("data_inicio_situacao")),
        -_ordinal(registro.get("data_registro")),
        0 if fonte == FONTE_CADASTRO_ABERTA else 1,
        registro.get("linha_origem") or 0,
    )


def _ordinal(valor: Any) -> int:
    return 0 if valor is None else valor.toordinal()


def _chave_grupo_companhia(registro: dict[str, Any]) -> tuple[str, str]:
    if registro.get("cnpj_companhia"):
        return ("cnpj", registro["cnpj_companhia"])
    return ("codigo_cvm", str(registro["codigo_cvm"]))


class CadastroBatchContext:
    def __init__(self, db: Session) -> None:
        companhias = list(db.execute(select(Companhia)).scalars())
        self.comp_by_cnpj = {c.cnpj_companhia: c for c in companhias if c.cnpj_companhia}
        self.comp_by_cvm = {c.codigo_cvm: c for c in companhias if c.codigo_cvm is not None}

        registros = list(db.execute(select(CompanhiaRegistroCvm)).scalars())
        self.reg_cache = {
            (r.companhia_id, r.fonte_cadastro, r.cnpj_companhia, r.codigo_cvm): r
            for r in registros
        }

        mercados = list(db.execute(select(CompanhiaMercado)).scalars())
        self.mercado_cache = {
            (m.companhia_registro_cvm_id, m.tipo_mercado): m
            for m in mercados
        }

        identificadores = list(db.execute(select(CompanhiaIdentificador)).scalars())
        self.ident_cache = {
            (i.companhia_id, i.tipo, i.valor_normalizado, i.fonte): i
            for i in identificadores
        }


def _buscar_companhia_existente(
    db: Session,
    registro: dict[str, Any],
    ctx: CadastroBatchContext | None = None,
) -> Companhia | None:
    cnpj = registro.get("cnpj_companhia")
    codigo_cvm = registro.get("codigo_cvm")
    if ctx is not None:
        por_cnpj = ctx.comp_by_cnpj.get(cnpj) if cnpj else None
        por_codigo = ctx.comp_by_cvm.get(codigo_cvm) if codigo_cvm is not None else None
    else:
        filtros = []
        if cnpj is not None:
            filtros.append(Companhia.cnpj_companhia == cnpj)
        if codigo_cvm is not None:
            filtros.append(Companhia.codigo_cvm == codigo_cvm)
        if not filtros:
            return None
        encontrados = list(db.execute(select(Companhia).where(or_(*filtros))).scalars())
        por_cnpj = next((item for item in encontrados if cnpj is not None and item.cnpj_companhia == cnpj), None)
        por_codigo = next(
            (item for item in encontrados if codigo_cvm is not None and item.codigo_cvm == codigo_cvm),
            None,
        )

    if por_cnpj is not None and por_codigo is not None and por_cnpj.id != por_codigo.id:
        raise ValueError("Conflito entre CNPJ e codigo CVM durante reconciliacao do cadastro.")
    if por_cnpj is not None and codigo_cvm is not None and por_cnpj.codigo_cvm not in (None, codigo_cvm):
        raise ValueError("CNPJ do cadastro ja esta associado a outro codigo CVM.")
    return por_cnpj or por_codigo


def _upsert_companhia(
    db: Session,
    registro_canonico: dict[str, Any],
    ctx: CadastroBatchContext | None = None,
) -> Companhia:
    companhia = _buscar_companhia_existente(db, registro_canonico, ctx=ctx)
    agora = _agora()
    cnpj_solicitado = registro_canonico.get("cnpj_companhia")
    if cnpj_solicitado is not None and not cnpj_tem_digitos_validos(cnpj_solicitado):
        raise ValueError("CNPJ canonico do cadastro nao passou na validacao dos digitos verificadores.")
    if companhia is None:
        companhia = Companhia(
            id=uuid.uuid4(),
            cnpj_companhia=cnpj_solicitado or f"sem-cnpj-{registro_canonico['codigo_cvm']}",
            codigo_cvm=registro_canonico.get("codigo_cvm"),
            denominacao_social=registro_canonico.get("denominacao_social"),
            denominacao_comercial=registro_canonico.get("denominacao_comercial"),
            situacao_registro=registro_canonico.get("situacao_registro"),
            data_registro=registro_canonico.get("data_registro"),
            data_constituicao=registro_canonico.get("data_constituicao"),
            data_cancelamento=registro_canonico.get("data_cancelamento"),
            motivo_cancelamento=registro_canonico.get("motivo_cancelamento"),
            data_inicio_situacao=registro_canonico.get("data_inicio_situacao"),
            setor_atividade=registro_canonico.get("setor_atividade"),
            tipo_mercado=registro_canonico.get("tipo_mercado"),
            categoria_registro=registro_canonico.get("categoria_registro"),
            data_inicio_categoria=registro_canonico.get("data_inicio_categoria"),
            situacao_emissor=registro_canonico.get("situacao_emissor"),
            data_inicio_situacao_emissor=registro_canonico.get("data_inicio_situacao_emissor"),
            controle_acionario=registro_canonico.get("controle_acionario"),
            endereco=registro_canonico.get("endereco") or {},
            responsavel=registro_canonico.get("responsavel") or {},
            auditor=registro_canonico.get("auditor"),
            cnpj_auditor=registro_canonico.get("cnpj_auditor"),
            tipo_emissor="estrangeira"
            if registro_canonico["fonte_cadastro"] == FONTE_CADASTRO_ESTRANGEIRA
            else "aberta",
            fonte_identidade_principal=registro_canonico["fonte_cadastro"],
            qualidade_identidade="alta",
            arquivo_origem=registro_canonico["arquivo_origem"],
            ano_origem=registro_canonico.get("ano_origem"),
            linha_origem=registro_canonico.get("linha_origem"),
            hash_origem=registro_canonico["hash_origem"],
            criado_em=agora,
            sincronizado_em=agora,
            alterado_em=agora,
        )
        if ctx is not None:
            if companhia.cnpj_companhia:
                ctx.comp_by_cnpj[companhia.cnpj_companhia] = companhia
            if companhia.codigo_cvm is not None:
                ctx.comp_by_cvm[companhia.codigo_cvm] = companhia
            db.add(companhia)
            return companhia

        from sqlalchemy.exc import IntegrityError
        try:
            with db.begin_nested():
                db.add(companhia)
                db.flush()
            return companhia
        except IntegrityError:
            companhia_existente = _buscar_companhia_existente(db, registro_canonico)
            if companhia_existente is None:
                raise
            companhia = companhia_existente

    cnpj_persistido = cnpj_solicitado
    if cnpj_persistido is None:
        cnpj_atual_valido = cnpj_tem_digitos_validos(companhia.cnpj_companhia)
        cnpj_persistido = (
            companhia.cnpj_companhia
            if cnpj_atual_valido or companhia.cnpj_companhia.startswith("sem-cnpj-")
            else f"sem-cnpj-{registro_canonico['codigo_cvm']}"
        )
    if cnpj_persistido != companhia.cnpj_companhia:
        conflito_cnpj = ctx.comp_by_cnpj.get(cnpj_persistido) if ctx is not None else db.scalar(
            select(Companhia).where(
                Companhia.cnpj_companhia == cnpj_persistido,
                Companhia.id != companhia.id,
            )
        )
        if conflito_cnpj is not None and conflito_cnpj.id != companhia.id:
            raise ValueError("CNPJ canonico do cadastro ja esta associado a outra companhia.")

    valores_negocio = {
        "cnpj_companhia": cnpj_persistido,
        "codigo_cvm": companhia.codigo_cvm or registro_canonico.get("codigo_cvm"),
        "denominacao_social": registro_canonico.get("denominacao_social"),
        "denominacao_comercial": registro_canonico.get("denominacao_comercial"),
        "situacao_registro": registro_canonico.get("situacao_registro"),
        "data_registro": registro_canonico.get("data_registro"),
        "data_constituicao": registro_canonico.get("data_constituicao"),
        "data_cancelamento": registro_canonico.get("data_cancelamento"),
        "motivo_cancelamento": registro_canonico.get("motivo_cancelamento"),
        "data_inicio_situacao": registro_canonico.get("data_inicio_situacao"),
        "setor_atividade": registro_canonico.get("setor_atividade"),
        "tipo_mercado": registro_canonico.get("tipo_mercado"),
        "categoria_registro": registro_canonico.get("categoria_registro"),
        "data_inicio_categoria": registro_canonico.get("data_inicio_categoria"),
        "situacao_emissor": registro_canonico.get("situacao_emissor"),
        "data_inicio_situacao_emissor": registro_canonico.get("data_inicio_situacao_emissor"),
        "controle_acionario": registro_canonico.get("controle_acionario"),
        "endereco": registro_canonico.get("endereco") or {},
        "responsavel": registro_canonico.get("responsavel") or {},
        "auditor": registro_canonico.get("auditor"),
        "cnpj_auditor": registro_canonico.get("cnpj_auditor"),
        "tipo_emissor": (
            "estrangeira"
            if registro_canonico["fonte_cadastro"] == FONTE_CADASTRO_ESTRANGEIRA
            else "aberta"
        ),
        "fonte_identidade_principal": registro_canonico["fonte_cadastro"],
        "qualidade_identidade": "alta",
    }
    houve_alteracao = any(
        getattr(companhia, campo) != valores_negocio[campo] for campo in _CAMPOS_NEGOCIO_COMPANHIA
    )
    for campo, valor in valores_negocio.items():
        setattr(companhia, campo, valor)
    if ctx is not None:
        for chave, companhia_cache in list(ctx.comp_by_cnpj.items()):
            if companhia_cache.id == companhia.id and chave != cnpj_persistido:
                del ctx.comp_by_cnpj[chave]
        ctx.comp_by_cnpj[cnpj_persistido] = companhia
        if companhia.codigo_cvm is not None:
            ctx.comp_by_cvm[companhia.codigo_cvm] = companhia
    companhia.arquivo_origem = registro_canonico["arquivo_origem"]
    companhia.ano_origem = registro_canonico.get("ano_origem")
    companhia.linha_origem = registro_canonico.get("linha_origem")
    companhia.hash_origem = registro_canonico["hash_origem"]
    companhia.sincronizado_em = agora
    if houve_alteracao:
        companhia.alterado_em = agora
    return companhia


def _upsert_registro_cvm(
    db: Session,
    companhia: Companhia,
    registro: dict[str, Any],
    ctx: CadastroBatchContext | None = None,
) -> tuple[CompanhiaRegistroCvm, str]:
    # The canonical company CNPJ may be corrected from an independently
    # evidenced source. This CVM registration row retains the source value.
    cnpj_companhia = registro.get("cnpj_companhia_origem", registro.get("cnpj_companhia"))
    codigo_cvm = registro.get("codigo_cvm")
    fonte = registro["fonte_cadastro"]

    existente: CompanhiaRegistroCvm | None = None
    if ctx is not None:
        existente = ctx.reg_cache.get((companhia.id, fonte, cnpj_companhia, codigo_cvm))
    else:
        existente = db.scalar(
            select(CompanhiaRegistroCvm).where(
                CompanhiaRegistroCvm.companhia_id == companhia.id,
                CompanhiaRegistroCvm.fonte_cadastro == fonte,
                CompanhiaRegistroCvm.cnpj_companhia.is_(None)
                if cnpj_companhia is None
                else CompanhiaRegistroCvm.cnpj_companhia == cnpj_companhia,
                CompanhiaRegistroCvm.codigo_cvm.is_(None)
                if codigo_cvm is None
                else CompanhiaRegistroCvm.codigo_cvm == codigo_cvm,
            )
        )
    if existente is None:
        existente = CompanhiaRegistroCvm(
            id=uuid.uuid4(),
            companhia_id=companhia.id,
            fonte_cadastro=fonte,
            cnpj_companhia=cnpj_companhia,
            codigo_cvm=codigo_cvm,
            denominacao_social=registro.get("denominacao_social"),
            denominacao_comercial=registro.get("denominacao_comercial"),
            pais_origem=registro.get("pais_origem"),
            situacao_registro=registro.get("situacao_registro"),
            data_registro=registro.get("data_registro"),
            data_constituicao=registro.get("data_constituicao"),
            data_cancelamento=registro.get("data_cancelamento"),
            motivo_cancelamento=registro.get("motivo_cancelamento"),
            data_inicio_situacao=registro.get("data_inicio_situacao"),
            setor_atividade=registro.get("setor_atividade"),
            categoria_registro=registro.get("categoria_registro"),
            data_inicio_categoria=registro.get("data_inicio_categoria"),
            situacao_emissor=registro.get("situacao_emissor"),
            data_inicio_situacao_emissor=registro.get("data_inicio_situacao_emissor"),
            controle_acionario=registro.get("controle_acionario"),
            endereco=registro.get("endereco"),
            responsavel=registro.get("responsavel"),
            auditor=registro.get("auditor"),
            cnpj_auditor=registro.get("cnpj_auditor"),
            hash_sem_mercado=registro["hash_sem_mercado"],
            hash_origem=registro["hash_origem"],
            arquivo_origem=registro["arquivo_origem"],
            linha_origem=registro.get("linha_origem"),
        )
        if ctx is not None:
            ctx.reg_cache[(companhia.id, fonte, cnpj_companhia, codigo_cvm)] = existente
        db.add(existente)
        if ctx is None:
            db.flush()
        return existente, "inserted"

    houve_alteracao = any(
        getattr(existente, campo) != registro.get(campo) for campo in _CAMPOS_NEGOCIO_REGISTRO_CVM
    )
    existente.hash_sem_mercado = registro["hash_sem_mercado"]
    existente.hash_origem = registro["hash_origem"]
    existente.arquivo_origem = registro["arquivo_origem"]
    existente.linha_origem = registro.get("linha_origem")
    existente.denominacao_social = registro.get("denominacao_social")
    existente.denominacao_comercial = registro.get("denominacao_comercial")
    existente.pais_origem = registro.get("pais_origem")
    existente.situacao_registro = registro.get("situacao_registro")
    existente.data_registro = registro.get("data_registro")
    existente.data_constituicao = registro.get("data_constituicao")
    existente.data_cancelamento = registro.get("data_cancelamento")
    existente.motivo_cancelamento = registro.get("motivo_cancelamento")
    existente.data_inicio_situacao = registro.get("data_inicio_situacao")
    existente.setor_atividade = registro.get("setor_atividade")
    existente.categoria_registro = registro.get("categoria_registro")
    existente.data_inicio_categoria = registro.get("data_inicio_categoria")
    existente.situacao_emissor = registro.get("situacao_emissor")
    existente.data_inicio_situacao_emissor = registro.get("data_inicio_situacao_emissor")
    existente.controle_acionario = registro.get("controle_acionario")
    existente.endereco = registro.get("endereco")
    existente.responsavel = registro.get("responsavel")
    existente.auditor = registro.get("auditor")
    existente.cnpj_auditor = registro.get("cnpj_auditor")
    return existente, "updated" if houve_alteracao else "unchanged"


def _upsert_mercado(
    db: Session,
    registro_cvm: CompanhiaRegistroCvm,
    registro: dict[str, Any],
    ctx: CadastroBatchContext | None = None,
) -> bool:
    tipo_mercado = registro.get("tipo_mercado")
    existente: CompanhiaMercado | None = None
    if ctx is not None:
        existente = ctx.mercado_cache.get((registro_cvm.id, tipo_mercado))
    else:
        for pendente in db.new:
            if (
                isinstance(pendente, CompanhiaMercado)
                and pendente.companhia_registro_cvm_id == registro_cvm.id
                and pendente.tipo_mercado == tipo_mercado
            ):
                pendente.arquivo_origem = registro["arquivo_origem"]
                pendente.linha_origem = registro.get("linha_origem")
                pendente.hash_origem = registro["hash_origem"]
                return False
        existente = db.scalar(
            select(CompanhiaMercado).where(
                CompanhiaMercado.companhia_registro_cvm_id == registro_cvm.id,
                CompanhiaMercado.tipo_mercado.is_(None)
                if tipo_mercado is None
                else CompanhiaMercado.tipo_mercado == tipo_mercado,
            )
        )
    if existente is None:
        novo_mercado = CompanhiaMercado(
            id=uuid.uuid4(),
            companhia_registro_cvm_id=registro_cvm.id,
            tipo_mercado=tipo_mercado,
            arquivo_origem=registro["arquivo_origem"],
            linha_origem=registro.get("linha_origem"),
            hash_origem=registro["hash_origem"],
        )
        if ctx is not None:
            ctx.mercado_cache[(registro_cvm.id, tipo_mercado)] = novo_mercado
        db.add(novo_mercado)
        return True
    existente.arquivo_origem = registro["arquivo_origem"]
    existente.linha_origem = registro.get("linha_origem")
    existente.hash_origem = registro["hash_origem"]
    return False


def _upsert_identificador(
    db: Session,
    *,
    companhia: Companhia,
    tipo: str,
    valor: str,
    valor_normalizado: str,
    fonte: str,
    confianca: str = "alta",
    ctx: CadastroBatchContext | None = None,
) -> None:
    if tipo == "cnpj" and not cnpj_tem_digitos_validos(valor_normalizado):
        raise ValueError("Identificador CNPJ do cadastro nao passou na validacao dos digitos verificadores.")
    existente: CompanhiaIdentificador | None = None
    if ctx is not None:
        existente = ctx.ident_cache.get((companhia.id, tipo, valor_normalizado, fonte))
    else:
        existente = db.scalar(
            select(CompanhiaIdentificador).where(
                CompanhiaIdentificador.companhia_id == companhia.id,
                CompanhiaIdentificador.tipo == tipo,
                CompanhiaIdentificador.valor_normalizado == valor_normalizado,
                CompanhiaIdentificador.fonte == fonte,
            )
        )
    if existente is None:
        novo_ident = CompanhiaIdentificador(
            id=uuid.uuid4(),
            companhia_id=companhia.id,
            tipo=tipo,
            valor=valor,
            valor_normalizado=valor_normalizado,
            fonte=fonte,
            confianca=confianca,
            ativo=True,
        )
        if ctx is not None:
            ctx.ident_cache[(companhia.id, tipo, valor_normalizado, fonte)] = novo_ident
        db.add(novo_ident)
        if ctx is None:
            db.flush()
        return
    existente.ativo = True
    existente.confianca = confianca
    existente.valid_to = None


def gerar_identificadores_companhia(
    db: Session,
    *,
    companhia: Companhia,
    registros: Iterable[dict[str, Any]],
    ctx: CadastroBatchContext | None = None,
) -> None:
    registros_lista = list(registros)
    cnpjs_por_fonte: dict[str, set[str]] = {}
    for registro in registros_lista:
        cnpj = registro.get("cnpj_companhia")
        if cnpj:
            cnpjs_por_fonte.setdefault(registro["fonte_cadastro"], set()).add(cnpj)

    if ctx is not None:
        identificadores_existentes = list(ctx.ident_cache.values())
    else:
        identificadores_existentes = list(
            db.execute(
                select(CompanhiaIdentificador).where(
                    CompanhiaIdentificador.companhia_id == companhia.id,
                    CompanhiaIdentificador.tipo == "cnpj",
                )
            ).scalars()
        )
    hoje = datetime.now(UTC).date()
    fontes_cadastro = {registro["fonte_cadastro"] for registro in registros_lista}
    for identificador in identificadores_existentes:
        if (
            identificador.companhia_id == companhia.id
            and identificador.tipo == "cnpj"
            and identificador.ativo
            and (
                not cnpj_tem_digitos_validos(identificador.valor_normalizado)
                or (
                    identificador.fonte in fontes_cadastro
                    and identificador.valor_normalizado
                    not in cnpjs_por_fonte.get(identificador.fonte, set())
                )
            )
        ):
            identificador.ativo = False
            identificador.valid_to = hoje

    for registro in registros_lista:
        cnpj = registro.get("cnpj_companhia")
        codigo_cvm = registro.get("codigo_cvm")
        if cnpj:
            _upsert_identificador(
                db,
                companhia=companhia,
                tipo="cnpj",
                valor=cnpj,
                valor_normalizado=cnpj,
                fonte=registro["fonte_cadastro"],
                ctx=ctx,
            )
        if codigo_cvm is not None:
            codigo_texto = str(codigo_cvm)
            _upsert_identificador(
                db,
                companhia=companhia,
                tipo="codigo_cvm",
                valor=codigo_texto,
                valor_normalizado=codigo_texto,
                fonte=registro["fonte_cadastro"],
                ctx=ctx,
            )


def promover_registros_cadastro(
    db: Session,
    registros: Iterable[dict[str, Any]],
    *,
    referencia_fonte: str = "cadastro-companhias-cvm",
    checksum_fonte: str | None = None,
) -> dict[str, int]:
    ctx = CadastroBatchContext(db)
    grupos: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for registro in registros:
        grupos.setdefault(_chave_grupo_companhia(registro), []).append(registro)

    contadores = {
        "companhias": 0,
        "registros": 0,
        "mercados": 0,
        "identificadores": 0,
        "inseridos": 0,
        "atualizados": 0,
        "inalterados": 0,
    }

    # Fase 1: Upsert companhias e registros CVM
    registros_cvm_por_grupo: dict[tuple[str, str], list[tuple[CompanhiaRegistroCvm, dict[str, Any], str]]] = {}
    companhias_por_grupo: dict[tuple[str, str], Companhia] = {}
    rotulos_originais_por_companhia: dict[uuid.UUID, str | None] = {}

    for chave_grupo, registros_companhia in grupos.items():
        registro_canonico = selecionar_registro_canonico(registros_companhia)
        companhia = _upsert_companhia(db, registro_canonico, ctx=ctx)
        companhias_por_grupo[chave_grupo] = companhia
        if "setor_atividade_origem" in registro_canonico:
            rotulos_originais_por_companhia[companhia.id] = registro_canonico.get("setor_atividade_origem")
        contadores["companhias"] += 1
        regs: list[tuple[CompanhiaRegistroCvm, dict[str, Any], str]] = []
        for registro in registros_companhia:
            registro_cvm, resultado_registro = _upsert_registro_cvm(db, companhia, registro, ctx=ctx)
            contadores["registros"] += 1
            regs.append((registro_cvm, registro, resultado_registro))
        registros_cvm_por_grupo[chave_grupo] = regs

    # Flush intermediario para que todas as PKs de companhias e registros existam antes das FKs
    db.flush()

    # Fase 2: Upsert mercados e identificadores dependentes
    for chave_grupo, registros_companhia in grupos.items():
        companhia = companhias_por_grupo[chave_grupo]
        regs = registros_cvm_por_grupo[chave_grupo]
        for registro_cvm, registro, resultado_registro in regs:
            mercado_inserido = False
            if registro.get("tipo_mercado") is not None:
                mercado_inserido = _upsert_mercado(db, registro_cvm, registro, ctx=ctx)
                contadores["mercados"] += 1
            if resultado_registro == "inserted" or mercado_inserido:
                contadores["inseridos"] += 1
            elif resultado_registro == "updated":
                contadores["atualizados"] += 1
            else:
                contadores["inalterados"] += 1
        gerar_identificadores_companhia(db, companhia=companhia, registros=registros_companhia, ctx=ctx)
        contadores["identificadores"] += len(
            [
                valor
                for registro in registros_companhia
                for valor in (registro.get("cnpj_companhia"), registro.get("codigo_cvm"))
                if valor is not None
            ]
        )

    # Flush final para persistir mercados e identificadores
    db.flush()
    # A classificação CVM acompanha a publicação do cadastro na mesma transação.
    from app.services.setores import publicar_taxonomia_cvm

    publicacao_setorial = publicar_taxonomia_cvm(
        db,
        referencia_fonte=referencia_fonte,
        checksum_fonte=checksum_fonte,
        rotulos_originais=rotulos_originais_por_companhia,
    )
    contadores["setores_publicados"] = int(bool(publicacao_setorial["publicada"]))
    contadores["classificacoes_setoriais"] = int(publicacao_setorial["classificacoes_alteradas"])
    return contadores


def _ler_csv(payload: bytes) -> list[dict[str, str]]:
    import csv
    import io

    return list(csv.DictReader(io.StringIO(_decode_csv(payload)), delimiter=";"))


def _registrar_diagnostico_cnpj(diagnostico: dict[str, Any]) -> None:
    cnpj_origem = str(diagnostico.get("cnpj_origem") or "")
    cnpj_canonico = str(diagnostico.get("cnpj_canonico") or "")
    _logger.warning(
        "cvm_registry_cnpj_source_mismatch",
        extra={
            "event_code": "cvm_registry_cnpj_source_mismatch",
            "codigo_cvm": diagnostico.get("codigo_cvm"),
            "arquivo_origem": diagnostico.get("arquivo_origem"),
            "linha_origem": diagnostico.get("linha_origem"),
            "motivo": diagnostico.get("motivo"),
            "cnpj_origem_sufixo": cnpj_origem[-4:] or None,
            "cnpj_canonico_sufixo": cnpj_canonico[-4:] or None,
            "correcao_aplicada": bool(diagnostico.get("correcao_aplicada")),
            "regra_correcao": diagnostico.get("regra"),
        },
    )


def _download(url: str, *, timeout: float) -> bytes:
    response = httpx.get(url, timeout=timeout)
    response.raise_for_status()
    return response.content


def _sha256_arquivo(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as arquivo:
        for bloco in iter(lambda: arquivo.read(1024 * 1024), b""):
            digest.update(bloco)
    return digest.hexdigest()


def _registrar_lifecycle_snapshots_cadastro(
    db: Session,
    *,
    run: Any,
    source_url: str,
    source_filename: str,
    content_sha256: str,
    members: list[dict[str, Any]],
) -> None:
    artifact_snapshot = upsert_artifact_snapshot(
        db,
        run=run,
        source_url=source_url,
        source_filename=source_filename,
        remote_probe=None,
        ingestion_file=None,
        status=run.status,
    )
    artifact_snapshot.content_sha256 = content_sha256

    for member in members:
        dataset = dataset_por_member_name("cadastro", member["member_name"], 0)
        delivery_rows = extract_delivery_rows(
            payload=member["payload"],
            member_name=member["member_name"],
            dataset=dataset,
        )
        record_member_snapshot(
            db,
            artifact_snapshot=artifact_snapshot,
            member_name=member["member_name"],
            member_sha256=member["member_sha256"],
            row_count=member["row_count"],
            header=member["header"],
            row_kind=None if dataset is None else dataset.row_kind,
            required_member=True if dataset is None else dataset.obrigatorio,
            schema_status="ok",
            schema_message=None,
            lifecycle_status="processed",
            delivery_index_role=resolve_delivery_index_role(dataset),
            destino_promovido=None if dataset is None else dataset.destino_promovido,
            ingestion_file_member_id=member["ingestion_file_member_id"],
            delivery_rows=delivery_rows,
        )


def pre_processar_cadastro(
    db: Session,
    *,
    execucao_id: uuid.UUID,
    task_id: str | None = None,
    force_reimport: bool = False,
    downloader: Any | None = None,
    pending_update_id: str | None = None,
    materializar_isin_se_inalterado: bool = False,
) -> dict[str, Any]:
    from app.models.ingestion import IngestionRun
    from app.models.sincronizacao import ExecucaoSincronizacao
    from app.services.ingestion.file_manager import (
        count_csv_rows,
        detect_encoding_and_delimiter,
        download_file_to_disk,
        get_csv_header,
    )
    from app.services.ingestion.staging import (
        create_run,
        register_file,
        register_member,
        update_run_state,
    )

    settings = get_settings()
    execucao = db.get(ExecucaoSincronizacao, execucao_id)
    if execucao is None:
        raise ValueError(f"Execution not found: {execucao_id}")

    run = create_run(
        db,
        tipo_fonte="cadastro",
        ano=None,
        status="em_execucao",
        phase="stage",
        execucao_sincronizacao_id=execucao.id,
        requested_by_task_id=task_id,
    )
    if pending_update_id is not None:
        from app.updates.lifecycle import link_pending_update_to_run

        link_pending_update_to_run(
            db,
            pending_update_id=pending_update_id,
            run=run,
        )
        db.commit()

    url_aberta = f"{settings.cvm_base_url}/CIA_ABERTA/CAD/DADOS/{ARQUIVO_CADASTRO_ABERTA}"
    url_estrang = f"{settings.cvm_base_url}/CIA_ESTRANG/CAD/DADOS/{ARQUIVO_CADASTRO_ESTRANGEIRA}"

    storage_path = Path(settings.storage_dir) / str(execucao.id)
    dest_abertas = storage_path / ARQUIVO_CADASTRO_ABERTA
    dest_estrangeiras = storage_path / ARQUIVO_CADASTRO_ESTRANGEIRA
    try:
        if downloader is not None:
            dest_abertas.parent.mkdir(parents=True, exist_ok=True)
            content_ab = downloader(url_aberta)
            dest_abertas.write_bytes(content_ab)
            hash_abertas = hashlib.sha256(content_ab).hexdigest()

            content_es = downloader(url_estrang)
            dest_estrangeiras.write_bytes(content_es)
            hash_estrangeiras = hashlib.sha256(content_es).hexdigest()
        else:
            hash_abertas = download_file_to_disk(url_aberta, str(dest_abertas), timeout=120)
            hash_estrangeiras = download_file_to_disk(url_estrang, str(dest_estrangeiras), timeout=120)

        hash_arquivo = hashlib.sha256(f"{hash_abertas}:{hash_estrangeiras}".encode()).hexdigest()
        execucao.hash_arquivo = hash_arquivo

        anterior = buscar_execucao_hash_existente(
            db,
            tipo_fonte="cadastro",
            ano=None,
            hash_arquivo=hash_arquivo,
            execucao_atual_id=execucao.id,
        )
        from app.services.ingestion.history import (
            has_complete_member_history,
            history_package_matches_source,
        )

        history_baseline_complete = has_complete_member_history(
            db,
            tipo_fonte="cadastro",
            ano=None,
            member_names=(ARQUIVO_CADASTRO_ABERTA, ARQUIVO_CADASTRO_ESTRANGEIRA),
            row_kind="raw_csv",
        ) and history_package_matches_source(
            db,
            tipo_fonte="cadastro",
            ano=None,
            logical_file=ARQUIVO_LOGICO_CADASTRO,
            source_sha256=hash_arquivo,
        )
        if anterior is not None and not force_reimport and history_baseline_complete:
            if materializar_isin_se_inalterado:
                from app.services.ingestion.isin import registrar_materializacao_isin

                registrar_materializacao_isin(db, run)
            execucao.status = "skipped"
            execucao.finalizada_em = _agora()
            update_run_state(run, status="skipped", phase="complete", finished_at=_agora())
            db.commit()

            # Clean up disk
            import shutil
            try:
                shutil.rmtree(storage_path)
            except Exception:
                pass

            return {"execucao_id": str(execucao.id), "status": "skipped"}

        # Register abertas
        file_aberta = register_file(
            db,
            ingestion_run=run,
            source_url=url_aberta,
            source_filename=ARQUIVO_CADASTRO_ABERTA,
            content_sha256=hash_abertas,
            content_length_bytes=dest_abertas.stat().st_size,
        )
        enc_aberta, del_aberta = detect_encoding_and_delimiter(str(dest_abertas))
        header_aberta = get_csv_header(str(dest_abertas), enc_aberta, del_aberta)
        rows_aberta = count_csv_rows(str(dest_abertas), enc_aberta, del_aberta)
        member_aberta = register_member(
            db,
            ingestion_file=file_aberta,
            member_name=ARQUIVO_CADASTRO_ABERTA,
            member_sha256=hash_abertas,
            member_size_bytes=dest_abertas.stat().st_size,
            header=header_aberta,
            row_count=rows_aberta,
            encoding=enc_aberta,
            delimiter=del_aberta,
        )

        # Register estrangeiras
        file_estrang = register_file(
            db,
            ingestion_run=run,
            source_url=url_estrang,
            source_filename=ARQUIVO_CADASTRO_ESTRANGEIRA,
            content_sha256=hash_estrangeiras,
            content_length_bytes=dest_estrangeiras.stat().st_size,
        )
        enc_estrang, del_estrang = detect_encoding_and_delimiter(str(dest_estrangeiras))
        header_estrang = get_csv_header(str(dest_estrangeiras), enc_estrang, del_estrang)
        rows_estrang = count_csv_rows(str(dest_estrangeiras), enc_estrang, del_estrang)
        member_estrang = register_member(
            db,
            ingestion_file=file_estrang,
            member_name=ARQUIVO_CADASTRO_ESTRANGEIRA,
            member_sha256=hash_estrangeiras,
            member_size_bytes=dest_estrangeiras.stat().st_size,
            header=header_estrang,
            row_count=rows_estrang,
            encoding=enc_estrang,
            delimiter=del_estrang,
        )

        _registrar_lifecycle_snapshots_cadastro(
            db,
            run=run,
            source_url=f"{url_aberta}|{url_estrang}",
            source_filename=ARQUIVO_LOGICO_CADASTRO,
            content_sha256=hash_arquivo,
            members=[
                {
                    "member_name": ARQUIVO_CADASTRO_ABERTA,
                    "member_sha256": hash_abertas,
                    "row_count": rows_aberta,
                    "header": header_aberta,
                    "payload": dest_abertas.read_bytes(),
                    "ingestion_file_member_id": member_aberta.id,
                },
                {
                    "member_name": ARQUIVO_CADASTRO_ESTRANGEIRA,
                    "member_sha256": hash_estrangeiras,
                    "row_count": rows_estrang,
                    "header": header_estrang,
                    "payload": dest_estrangeiras.read_bytes(),
                    "ingestion_file_member_id": member_estrang.id,
                },
            ],
        )

        execucao.status = "aguardando_ingestao"
        update_run_state(run, status="aguardando_ingestao", phase="stage")
        db.commit()
        return {"execucao_id": str(execucao.id), "status": "aguardando_ingestao"}

    except Exception as exc:
        db.rollback()
        execucao_erro = db.get(ExecucaoSincronizacao, execucao.id)
        if execucao_erro is not None:
            execucao_erro.status = "falha"
            execucao_erro.mensagem_erro = str(exc)
            execucao_erro.finalizada_em = _agora()
        run_erro = db.get(IngestionRun, run.id)
        if run_erro is not None:
            update_run_state(
                run_erro,
                status="falha",
                phase="complete",
                message=str(exc),
                finished_at=_agora(),
            )
        db.commit()

        import shutil
        try:
            shutil.rmtree(storage_path)
        except Exception:
            pass
        raise


def ingerir_cadastro(
    db: Session,
    *,
    execucao_id: uuid.UUID,
    downloader: Any | None = None,
) -> dict[str, Any]:
    from pathlib import Path

    from app.models.ingestion import IngestionFile, IngestionFileMember, IngestionRun
    from app.services.ingestion.file_manager import (
        detect_encoding_and_delimiter,
        download_file_to_disk,
    )
    from app.services.ingestion.staging import (
        read_staged_csv_rows_from_disk,
        update_run_state,
    )

    settings = get_settings()
    execucao = db.get(ExecucaoSincronizacao, execucao_id)
    if execucao is None:
        raise ValueError(f"Execution not found: {execucao_id}")

    if execucao.status != "aguardando_ingestao":
        return {
            "execucao_id": str(execucao.id),
            "status": execucao.status,
            "message": f"Execution is in state '{execucao.status}', not 'aguardando_ingestao'."
        }

    execucao.status = "em_execucao"
    run = db.scalar(
        select(IngestionRun).where(IngestionRun.execucao_sincronizacao_id == execucao.id)
    )
    if run is not None:
        update_run_state(run, status="em_execucao", phase="stage")
    db.commit()

    storage_path = Path(settings.storage_dir) / str(execucao.id)
    dest_abertas = storage_path / ARQUIVO_CADASTRO_ABERTA
    dest_estrangeiras = storage_path / ARQUIVO_CADASTRO_ESTRANGEIRA
    history_writers: dict[str, Any] = {}
    history_rows_by_file: dict[str, list[dict[str, Any]]] = {}
    history_versions_by_member: dict[str, list[uuid.UUID]] = {
        ARQUIVO_CADASTRO_ABERTA: [],
        ARQUIVO_CADASTRO_ESTRANGEIRA: [],
    }

    try:
        # Self-healing fallback: make sure both files are on disk
        url_aberta = f"{settings.cvm_base_url}/CIA_ABERTA/CAD/DADOS/{ARQUIVO_CADASTRO_ABERTA}"
        url_estrang = f"{settings.cvm_base_url}/CIA_ESTRANG/CAD/DADOS/{ARQUIVO_CADASTRO_ESTRANGEIRA}"

        if not dest_abertas.exists():
            if downloader is not None:
                dest_abertas.parent.mkdir(parents=True, exist_ok=True)
                dest_abertas.write_bytes(downloader(url_aberta))
            else:
                download_file_to_disk(url_aberta, str(dest_abertas), timeout=120)
        if not dest_estrangeiras.exists():
            if downloader is not None:
                dest_estrangeiras.parent.mkdir(parents=True, exist_ok=True)
                dest_estrangeiras.write_bytes(downloader(url_estrang))
            else:
                download_file_to_disk(url_estrang, str(dest_estrangeiras), timeout=120)

        enc_aberta, del_aberta = detect_encoding_and_delimiter(str(dest_abertas))
        header_aberta, rows_aberta_tuples, _ = read_staged_csv_rows_from_disk(
            str(dest_abertas), enc_aberta, delimiter=del_aberta
        )
        abertas = [row for _, row in rows_aberta_tuples]

        enc_estrang, del_estrang = detect_encoding_and_delimiter(str(dest_estrangeiras))
        header_estrang, rows_estrang_tuples, _ = read_staged_csv_rows_from_disk(
            str(dest_estrangeiras), enc_estrang, delimiter=del_estrang
        )
        estrangeiras = [row for _, row in rows_estrang_tuples]

        normalizados: list[dict[str, Any]] = []
        rejeitados = 0
        rejeitados_por_arquivo = {
            ARQUIVO_CADASTRO_ABERTA: 0,
            ARQUIVO_CADASTRO_ESTRANGEIRA: 0,
        }
        hash_abertas = _sha256_arquivo(dest_abertas)
        hash_estrangeiras = _sha256_arquivo(dest_estrangeiras)
        hash_arquivo = hashlib.sha256(f"{hash_abertas}:{hash_estrangeiras}".encode()).hexdigest()
        expected_members = {ARQUIVO_CADASTRO_ABERTA, ARQUIVO_CADASTRO_ESTRANGEIRA}
        prepared_members = (
            {
                member.member_name: member
                for member in db.scalars(
                    select(IngestionFileMember)
                    .join(IngestionFile, IngestionFile.id == IngestionFileMember.ingestion_file_id)
                    .where(
                        IngestionFile.ingestion_run_id == run.id,
                        IngestionFileMember.member_name.in_(expected_members),
                    )
                ).all()
            }
            if run is not None
            else {}
        )
        if set(prepared_members) != expected_members:
            raise ValueError("cadastro_prepared_members_missing")
        for member_name, actual_hash in (
            (ARQUIVO_CADASTRO_ABERTA, hash_abertas),
            (ARQUIVO_CADASTRO_ESTRANGEIRA, hash_estrangeiras),
        ):
            if prepared_members[member_name].member_sha256 != actual_hash:
                raise ValueError(f"cadastro_prepared_member_hash_mismatch:{member_name}")
        if execucao.hash_arquivo != hash_arquivo:
            raise ValueError("cadastro_prepared_pair_hash_mismatch")

        from app.services.ingestion.history import record_raw_csv_history

        if run is not None:
            for member_name, member_path, member_sha256 in (
                (ARQUIVO_CADASTRO_ABERTA, dest_abertas, hash_abertas),
                (ARQUIVO_CADASTRO_ESTRANGEIRA, dest_estrangeiras, hash_estrangeiras),
            ):
                raw_version = record_raw_csv_history(
                    db,
                    run=run,
                    member_name=member_name,
                    payload=member_path.read_bytes(),
                    source_sha256=member_sha256,
                    logical_file=member_name,
                )
                if raw_version is not None:
                    history_versions_by_member[member_name].append(raw_version.id)

        from app.services.ingestion.history import HistoryWriter

        def obter_writer(arquivo: str, source_sha256: str) -> Any | None:
            if run is None:
                return None
            writer = history_writers.get(arquivo)
            if writer is None:
                writer = HistoryWriter(
                    db,
                    run=run,
                    member_name=arquivo,
                    source_sha256=source_sha256,
                    contract_version="cadastro-normalized-v2",
                    row_kind="cadastro_registro_cvm",
                    logical_file=arquivo,
                    natural_key_fn=_cadastro_history_key,
                )
                history_writers[arquivo] = writer
                history_rows_by_file[arquivo] = []
            return writer

        def capturar_historico(arquivo: str, source_sha256: str, row: dict[str, Any]) -> None:
            writer = obter_writer(arquivo, source_sha256)
            if writer is None:
                return
            history_rows_by_file[arquivo].append(row)

        obter_writer(ARQUIVO_CADASTRO_ABERTA, hash_abertas)
        obter_writer(ARQUIVO_CADASTRO_ESTRANGEIRA, hash_estrangeiras)

        for linha_origem, row in enumerate(abertas, start=2):
            resultado = normalizar_linha_cadastro_aberta(row, linha_origem=linha_origem)
            diagnostico_cnpj = (resultado.details or {}).get("diagnostico_cnpj")
            if diagnostico_cnpj is not None:
                _registrar_diagnostico_cnpj(diagnostico_cnpj)
            if resultado.status != "valid" or resultado.data is None:
                rejeitados += 1
                rejeitados_por_arquivo[ARQUIVO_CADASTRO_ABERTA] += 1
                continue
            normalizados.append(resultado.data)
            capturar_historico(ARQUIVO_CADASTRO_ABERTA, hash_abertas, resultado.data)

        for linha_origem, row in enumerate(estrangeiras, start=2):
            resultado = normalizar_linha_cadastro_estrangeira(row, linha_origem=linha_origem)
            diagnostico_cnpj = (resultado.details or {}).get("diagnostico_cnpj")
            if diagnostico_cnpj is not None:
                _registrar_diagnostico_cnpj(diagnostico_cnpj)
            if resultado.status != "valid" or resultado.data is None:
                rejeitados += 1
                rejeitados_por_arquivo[ARQUIVO_CADASTRO_ESTRANGEIRA] += 1
                continue
            normalizados.append(resultado.data)
            capturar_historico(ARQUIVO_CADASTRO_ESTRANGEIRA, hash_estrangeiras, resultado.data)

        checksum_cadastro = hashlib.sha256(
            f"{ARQUIVO_CADASTRO_ABERTA}:{hash_abertas}:{ARQUIVO_CADASTRO_ESTRANGEIRA}:{hash_estrangeiras}".encode()
        ).hexdigest()
        contadores = promover_registros_cadastro(
            db,
            normalizados,
            referencia_fonte=f"{ARQUIVO_CADASTRO_ABERTA}+{ARQUIVO_CADASTRO_ESTRANGEIRA}",
            checksum_fonte=checksum_cadastro,
        )

        coverage_by_member: dict[str, tuple[bool, str | None]] = {}
        for arquivo, writer in history_writers.items():
            pending = history_rows_by_file[arquivo]
            if pending:
                writer.write_rows(_cadastro_history_rows(pending))
            source_row_count = len(abertas) if arquivo == ARQUIVO_CADASTRO_ABERTA else len(estrangeiras)
            complete = source_row_count > 0 and rejeitados_por_arquivo[arquivo] == 0
            coverage_message = None
            if not complete:
                coverage_message = "arquivo_vazio" if source_row_count == 0 else "linhas_rejeitadas"
            coverage_by_member[arquivo] = (complete, coverage_message)
            version = writer.finalize(
                complete=complete,
                coverage_message=coverage_message,
            )
            if version is not None:
                history_versions_by_member[arquivo].append(version.id)
            writer.close()

        if run is not None:
            from app.services.ingestion.history import (
                HistoryPackageMemberInput,
                record_history_package,
            )

            header_by_member = {
                ARQUIVO_CADASTRO_ABERTA: header_aberta,
                ARQUIVO_CADASTRO_ESTRANGEIRA: header_estrang,
            }
            member_size_by_name = {
                ARQUIVO_CADASTRO_ABERTA: dest_abertas.stat().st_size,
                ARQUIVO_CADASTRO_ESTRANGEIRA: dest_estrangeiras.stat().st_size,
            }
            member_sha_by_name = {
                ARQUIVO_CADASTRO_ABERTA: hash_abertas,
                ARQUIVO_CADASTRO_ESTRANGEIRA: hash_estrangeiras,
            }
            package_members = []
            for member_name in (ARQUIVO_CADASTRO_ABERTA, ARQUIVO_CADASTRO_ESTRANGEIRA):
                complete, coverage_message = coverage_by_member[member_name]
                package_members.append(
                    HistoryPackageMemberInput(
                        member_name=member_name,
                        sha256=member_sha_by_name[member_name],
                        size_bytes=member_size_by_name[member_name],
                        header=header_by_member[member_name],
                        status="captured" if complete else "partial",
                        coverage_status="complete" if complete else "partial",
                        history_version_ids=tuple(history_versions_by_member[member_name]),
                    )
                )
            partial_members = [
                f"{member_name}:{coverage_by_member[member_name][1]}"
                for member_name in (ARQUIVO_CADASTRO_ABERTA, ARQUIVO_CADASTRO_ESTRANGEIRA)
                if not coverage_by_member[member_name][0]
            ]
            record_history_package(
                db,
                run=run,
                logical_file=ARQUIVO_LOGICO_CADASTRO,
                source_sha256=hash_arquivo,
                members=package_members,
                complete=not partial_members,
                coverage_message=None if not partial_members else ";".join(partial_members),
            )

        from app.services.ingestion.isin import registrar_materializacao_isin

        registrar_materializacao_isin(db, run)

        execucao.total_linhas_lidas = len(abertas) + len(estrangeiras)
        execucao.total_inseridos = contadores["inseridos"]
        execucao.total_atualizados = contadores["atualizados"]
        execucao.total_inalterados = contadores["inalterados"]
        execucao.total_rejeitados = rejeitados
        execucao.status = "sucesso"
        execucao.finalizada_em = _agora()

        if run is not None:
            update_run_state(run, status="sucesso", phase="complete", finished_at=_agora())
        db.commit()

        # Clean up files
        import shutil
        try:
            shutil.rmtree(storage_path)
        except Exception:
            pass

        return {
            "execucao_id": str(execucao.id),
            "status": "sucesso",
            "total_linhas_lidas": execucao.total_linhas_lidas,
            "total_inseridos": execucao.total_inseridos,
            "total_atualizados": execucao.total_atualizados,
            "total_inalterados": execucao.total_inalterados,
            "total_rejeitados": rejeitados,
            "total_companhias_promovidas": contadores["companhias"],
            "total_registros_promovidos": contadores["registros"],
            "taxonomia_setorial_publicada": contadores["setores_publicados"],
            "classificacoes_setoriais_alteradas": contadores["classificacoes_setoriais"],
        }

    except Exception as exc:
        for writer in history_writers.values():
            writer.close()
        db.rollback()
        execucao_erro = db.get(ExecucaoSincronizacao, execucao.id)
        if execucao_erro is not None:
            execucao_erro.status = "falha"
            execucao_erro.mensagem_erro = str(exc)
            execucao_erro.finalizada_em = _agora()
        run_erro = db.get(IngestionRun, run.id) if run is not None else None
        if run_erro is not None:
            update_run_state(
                run_erro,
                status="falha",
                phase="complete",
                message=str(exc),
                finished_at=_agora(),
            )
        db.commit()

        # Clean up files
        import shutil
        try:
            shutil.rmtree(storage_path)
        except Exception:
            pass
        raise


def sincronizar_cadastro_companhias(
    db: Session,
    *,
    task_id: str | None = None,
    force_reimport: bool = False,
    downloader: Any | None = None,
    pending_update_id: str | None = None,
) -> dict[str, Any]:
    import uuid

    limpar_caches_resolver()
    settings = get_settings()

    url_aberta = f"{settings.cvm_base_url}/CIA_ABERTA/CAD/DADOS/{ARQUIVO_CADASTRO_ABERTA}"
    url_estrang = f"{settings.cvm_base_url}/CIA_ESTRANG/CAD/DADOS/{ARQUIVO_CADASTRO_ESTRANGEIRA}"

    execucao = adotar_ou_criar_execucao_sincronizacao(
        db,
        tipo_fonte="cadastro",
        ano=None,
        task_id=task_id,
        arquivo=f"{ARQUIVO_CADASTRO_ABERTA}+{ARQUIVO_CADASTRO_ESTRANGEIRA}",
        url=f"{url_aberta}|{url_estrang}",
    )
    db.commit()
    db.refresh(execucao)

    # 1. Pre-process
    phase1_res = pre_processar_cadastro(
        db,
        execucao_id=execucao.id,
        task_id=task_id,
        force_reimport=force_reimport,
        downloader=downloader,
        pending_update_id=pending_update_id,
        materializar_isin_se_inalterado=True,
    )
    if phase1_res["status"] == "skipped":
        return phase1_res

    # 2. Ingest
    return ingerir_cadastro(
        db,
        execucao_id=uuid.UUID(phase1_res["execucao_id"]),
        downloader=downloader,
    )
