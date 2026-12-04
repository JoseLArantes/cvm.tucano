from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.services.financeiro_mapas import arquivos_demonstracao

FonteChave = Literal["cadastro", "dfp", "itr", "fre", "fca", "ipe", "cgvn", "vlmo", "fii"]
TipoDistribuicao = Literal["csv_unico", "zip_anual"]
StatusSuporte = Literal["suportado", "pendente_mapeamento"]
EstrategiaIdentidadeHistorico = Literal[
    "natural_key",
    "content_hash_multiset",
    "natural_key_or_content_hash_multiset",
]
ProjecaoHistorico = Literal["normalized_values", "raw_csv_cells", "raw_text_fields"]
EvidenciaCoberturaHistorico = Literal["all_source_rows_valid", "all_source_rows_decoded"]
PoliticaVariantesHistorico = Literal[
    "group_by_identity_without_positional_pairing",
    "preserve_content_occurrences",
    "natural_key_or_content_occurrences",
]
PoliticaAusenciaHistorico = Literal["infer_removed_only_with_complete_coverage"]
PoliticaVazioHistorico = Literal["partial", "complete"]
OrigemPoliticaHistorico = Literal[
    "dataset_contract",
    "catalog_fallback",
    "auxiliary_contract",
    "unknown_member_fallback",
    "adapter_contract",
]


@dataclass(frozen=True)
class PoliticaHistoricoDataset:
    """Comparison contract for one normalized or raw dataset representation."""

    estrategia_identidade: EstrategiaIdentidadeHistorico
    contrato_chave: str
    campos_chave: tuple[str, ...]
    projecao_valores: ProjecaoHistorico
    evidencia_cobertura_completa: EvidenciaCoberturaHistorico
    politica_variantes: PoliticaVariantesHistorico
    politica_ausencia: PoliticaAusenciaHistorico
    politica_arquivo_vazio: PoliticaVazioHistorico
    versao_contrato: str
    origem: OrigemPoliticaHistorico


@dataclass(frozen=True)
class RegistroPoliticaHistorico:
    fonte: str
    dataset: str
    member_name_template: str
    row_kind: str
    obrigatorio: bool
    politica: PoliticaHistoricoDataset


@dataclass(frozen=True)
class DatasetFonte:
    dataset: str
    descricao: str
    member_name_template: str
    row_kind: str | None
    destino_promovido: str | None
    obrigatorio: bool
    status_suporte: StatusSuporte
    normalizador: str | None
    chaves_relacao: tuple[str, ...]
    observacoes: str | None = None
    delivery_index_role: str = "auto"
    header_compatibility: str = "strict"
    reconcile_policy: str = "member_replace"
    politica_historico: PoliticaHistoricoDataset = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "politica_historico",
            _politica_historico_dataset(row_kind=self.row_kind, normalizador=self.normalizador),
        )

    def render_member_name(self, *, ano: int | None) -> str:
        if "{ano}" in self.member_name_template:
            if ano is None:
                raise ValueError("ano_obrigatorio_para_member_template")
            return self.member_name_template.format(ano=ano)
        return self.member_name_template


def _politica_historico(
    *,
    estrategia: EstrategiaIdentidadeHistorico,
    contrato_chave: str,
    campos_chave: tuple[str, ...],
    projecao: ProjecaoHistorico,
    variantes: PoliticaVariantesHistorico,
    versao: str,
    origem: OrigemPoliticaHistorico,
) -> PoliticaHistoricoDataset:
    return PoliticaHistoricoDataset(
        estrategia_identidade=estrategia,
        contrato_chave=contrato_chave,
        campos_chave=campos_chave,
        projecao_valores=projecao,
        evidencia_cobertura_completa=(
            "all_source_rows_valid" if projecao == "normalized_values" else "all_source_rows_decoded"
        ),
        politica_variantes=variantes,
        politica_ausencia="infer_removed_only_with_complete_coverage",
        politica_arquivo_vazio="partial",
        versao_contrato=versao,
        origem=origem,
    )


_POLITICAS_CHAVE_NATURAL_HISTORICO: dict[str, PoliticaHistoricoDataset] = {
    "cadastro_registro_cvm": _politica_historico(
        estrategia="natural_key",
        contrato_chave="cadastro.fonte_codigo_cvm_ou_cnpj_origem-v2",
        campos_chave=("fonte_cadastro", "codigo_cvm", "cnpj_companhia_origem"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="cadastro-normalized-v2",
        origem="dataset_contract",
    ),
    "dfp_documento": _politica_historico(
        estrategia="natural_key",
        contrato_chave="financeiro.documento-v1",
        campos_chave=("tipo_formulario", "id_documento", "versao", "data_referencia"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="financial-normalized-v1",
        origem="dataset_contract",
    ),
    "itr_documento": _politica_historico(
        estrategia="natural_key",
        contrato_chave="financeiro.documento-v1",
        campos_chave=("tipo_formulario", "id_documento", "versao", "data_referencia"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="financial-normalized-v1",
        origem="dataset_contract",
    ),
    "dfp_demonstracao": _politica_historico(
        estrategia="natural_key",
        contrato_chave="financeiro.demonstracao-v1",
        campos_chave=(
            "tipo_formulario", "tipo_demonstracao", "escopo_demonstracao", "cnpj_companhia",
            "data_referencia", "versao", "grupo_demonstracao", "ordem_exercicio",
            "data_inicio_exercicio", "data_fim_exercicio", "codigo_conta", "coluna_df",
        ),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="financial-normalized-v1",
        origem="dataset_contract",
    ),
    "itr_demonstracao": _politica_historico(
        estrategia="natural_key",
        contrato_chave="financeiro.demonstracao-v1",
        campos_chave=(
            "tipo_formulario", "tipo_demonstracao", "escopo_demonstracao", "cnpj_companhia",
            "data_referencia", "versao", "grupo_demonstracao", "ordem_exercicio",
            "data_inicio_exercicio", "data_fim_exercicio", "codigo_conta", "coluna_df",
        ),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="financial-normalized-v1",
        origem="dataset_contract",
    ),
    "dfp_composicao_capital": _politica_historico(
        estrategia="natural_key",
        contrato_chave="financeiro.composicao_capital-v1",
        campos_chave=("tipo_formulario", "cnpj_companhia", "data_referencia", "versao"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="financial-normalized-v1",
        origem="dataset_contract",
    ),
    "itr_composicao_capital": _politica_historico(
        estrategia="natural_key",
        contrato_chave="financeiro.composicao_capital-v1",
        campos_chave=("tipo_formulario", "cnpj_companhia", "data_referencia", "versao"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="financial-normalized-v1",
        origem="dataset_contract",
    ),
    "dfp_parecer": _politica_historico(
        estrategia="natural_key",
        contrato_chave="financeiro.parecer-v1",
        campos_chave=(
            "tipo_formulario", "cnpj_companhia", "data_referencia", "versao",
            "tipo_relatorio_auditor", "tipo_parecer_declaracao", "numero_item_parecer_declaracao",
        ),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="financial-normalized-v1",
        origem="dataset_contract",
    ),
    "itr_parecer": _politica_historico(
        estrategia="natural_key",
        contrato_chave="financeiro.parecer-v1",
        campos_chave=(
            "tipo_formulario", "cnpj_companhia", "data_referencia", "versao",
            "tipo_relatorio_auditor", "tipo_parecer_declaracao", "numero_item_parecer_declaracao",
        ),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="financial-normalized-v1",
        origem="dataset_contract",
    ),
    "fre_documento": _politica_historico(
        estrategia="natural_key",
        contrato_chave="fre.documento-v1",
        campos_chave=("id_documento", "versao"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="fre-v1",
        origem="dataset_contract",
    ),
    "fca_documento": _politica_historico(
        estrategia="natural_key",
        contrato_chave="fca.documento-v1",
        campos_chave=("id_documento", "versao"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="fca-normalized-v1",
        origem="dataset_contract",
    ),
    "ipe_documento": _politica_historico(
        estrategia="natural_key_or_content_hash_multiset",
        contrato_chave="ipe.protocolo_tipo_versao-or-content-v1",
        campos_chave=("protocolo_entrega", "tipo", "versao"),
        projecao="normalized_values",
        variantes="natural_key_or_content_occurrences",
        versao="ipe-normalized-v2",
        origem="dataset_contract",
    ),
    "vlmo_documento": _politica_historico(
        estrategia="natural_key_or_content_hash_multiset",
        contrato_chave="vlmo.protocolo_versao-or-content-v1",
        campos_chave=("protocolo_entrega", "versao"),
        projecao="normalized_values",
        variantes="natural_key_or_content_occurrences",
        versao="vlmo-normalized-v2",
        origem="dataset_contract",
    ),
    "cgvn_documento": _politica_historico(
        estrategia="natural_key",
        contrato_chave="cgvn.documento-v1",
        campos_chave=("id_documento", "versao"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="cgvn-normalized-v1",
        origem="dataset_contract",
    ),
    "cgvn_pratica": _politica_historico(
        estrategia="natural_key",
        contrato_chave="cgvn.pratica-v1",
        campos_chave=("cnpj_companhia", "data_referencia", "id_documento", "versao", "id_item"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="cgvn-normalized-v1",
        origem="dataset_contract",
    ),
    "fii_geral": _politica_historico(
        estrategia="natural_key",
        contrato_chave="fii.informe-secao-v1",
        campos_chave=("cnpj", "tipo", "data_referencia", "versao"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="fii-informe-v2",
        origem="dataset_contract",
    ),
    "fii_complemento": _politica_historico(
        estrategia="natural_key",
        contrato_chave="fii.informe-secao-v1",
        campos_chave=("cnpj", "tipo", "data_referencia", "versao"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="fii-informe-v2",
        origem="dataset_contract",
    ),
    "fii_ativo_passivo": _politica_historico(
        estrategia="natural_key",
        contrato_chave="fii.informe-secao-v1",
        campos_chave=("cnpj", "tipo", "data_referencia", "versao"),
        projecao="normalized_values",
        variantes="group_by_identity_without_positional_pairing",
        versao="fii-informe-v2",
        origem="dataset_contract",
    ),
}


def _versao_historico_por_row_kind(row_kind: str | None, normalizador: str | None) -> str:
    if row_kind is None or normalizador is None:
        return "raw-csv-v1"
    for prefix, version in (
        ("dfp_", "financial-normalized-v1"),
        ("itr_", "financial-normalized-v1"),
        ("fre_", "fre-v1"),
        ("fca_", "fca-normalized-v1"),
        ("ipe_", "ipe-normalized-v1"),
        ("vlmo_", "vlmo-normalized-v1"),
        ("cgvn_", "cgvn-normalized-v1"),
        ("fii_", "fii-informe-v2"),
        ("cadastro_", "cadastro-normalized-v2"),
    ):
        if row_kind.startswith(prefix):
            return version
    return "normalized-record-v1"


def _politica_historico_dataset(*, row_kind: str | None, normalizador: str | None) -> PoliticaHistoricoDataset:
    if row_kind is None and normalizador is None:
        return _POLITICA_RAW_CSV
    politica = _POLITICAS_CHAVE_NATURAL_HISTORICO.get(row_kind or "")
    if politica is not None:
        return politica
    projecao: ProjecaoHistorico = "normalized_values" if normalizador is not None else "raw_csv_cells"
    return _politica_historico(
        estrategia="content_hash_multiset",
        contrato_chave="canonical-semantic-sha256-occurrences",
        campos_chave=(),
        projecao=projecao,
        variantes="preserve_content_occurrences",
        versao=_versao_historico_por_row_kind(row_kind, normalizador),
        origem="catalog_fallback",
    )


_POLITICA_RAW_CSV = _politica_historico(
    estrategia="content_hash_multiset",
    contrato_chave="raw-csv-canonical-row-sha256-occurrences",
    campos_chave=(),
    projecao="raw_csv_cells",
    variantes="preserve_content_occurrences",
    versao="raw-csv-v1",
    origem="catalog_fallback",
)
_POLITICA_RAW_TEXT = _politica_historico(
    estrategia="content_hash_multiset",
    contrato_chave="raw-text-fields-sha256-occurrences",
    campos_chave=(),
    projecao="raw_text_fields",
    variantes="preserve_content_occurrences",
    versao="raw-delimited-text-v1",
    origem="catalog_fallback",
)


_POLITICAS_AUXILIARES_HISTORICO: tuple[RegistroPoliticaHistorico, ...] = (
    RegistroPoliticaHistorico("isin", "isin_emissores_raw", "EMISSOR.txt", "raw_text", True, _POLITICA_RAW_TEXT),
    RegistroPoliticaHistorico("isin", "isin_referencias_raw", "NUMERACA.TXT", "raw_text", True, _POLITICA_RAW_TEXT),
    RegistroPoliticaHistorico(
        "isin", "isin_emissores", "EMISSOR.txt", "isin_emissor", True,
        _politica_historico(
            estrategia="natural_key", contrato_chave="isin.codigo_emissor-v1", campos_chave=("codigo_emissor",),
            projecao="normalized_values", variantes="group_by_identity_without_positional_pairing",
            versao="isin-normalized-v1", origem="auxiliary_contract",
        ),
    ),
    RegistroPoliticaHistorico(
        "isin", "isin_referencias", "NUMERACA.TXT", "isin_referencia", True,
        _politica_historico(
            estrategia="natural_key", contrato_chave="isin.codigo_isin_cnpj-v1", campos_chave=("codigo_isin",),
            projecao="normalized_values", variantes="group_by_identity_without_positional_pairing",
            versao="isin-effective-projection-v1", origem="auxiliary_contract",
        ),
    ),
)


def listar_politicas_historico() -> list[RegistroPoliticaHistorico]:
    """Return a resolved policy for every catalog dataset, plus ISIN inputs."""
    registrations = [
        RegistroPoliticaHistorico(
            fonte=fonte.fonte,
            dataset=dataset.dataset,
            member_name_template=dataset.member_name_template,
            row_kind=dataset.row_kind or "raw_csv",
            obrigatorio=dataset.obrigatorio,
            politica=dataset.politica_historico,
        )
        for fonte in _FONTES
        for dataset in fonte.datasets
    ]
    return registrations + list(_POLITICAS_AUXILIARES_HISTORICO)


def politica_historico_para_captura(
    *,
    fonte: str,
    row_kind: str,
    member_name: str,
    ano: int | None,
    dataset: str | None = None,
) -> PoliticaHistoricoDataset:
    """Resolve a catalog policy or a declared safe fallback for runtime members."""
    for registration in _POLITICAS_AUXILIARES_HISTORICO:
        if registration.fonte == fonte and registration.row_kind == row_kind:
            if registration.member_name_template == member_name or registration.dataset == dataset:
                return registration.politica

    if row_kind == "raw_csv":
        return _POLITICA_RAW_CSV
    if row_kind == "raw_text":
        return _POLITICA_RAW_TEXT

    for source in _FONTES:
        if source.fonte != fonte:
            continue
        for candidate in source.datasets:
            if row_kind == candidate.row_kind and row_kind is not None:
                return candidate.politica_historico
            if dataset == candidate.dataset and row_kind == candidate.row_kind:
                return candidate.politica_historico
            if ("{ano}" not in candidate.member_name_template or ano is not None) and (
                candidate.render_member_name(ano=ano) == member_name and candidate.row_kind == row_kind
            ):
                return candidate.politica_historico

    projection: ProjecaoHistorico = "raw_csv_cells" if row_kind in {"raw_csv", "raw_text"} else "normalized_values"
    return _politica_historico(
        estrategia="content_hash_multiset",
        contrato_chave="canonical-semantic-sha256-occurrences",
        campos_chave=(),
        projecao=projection,
        variantes="preserve_content_occurrences",
        versao="raw-csv-v1" if projection == "raw_csv_cells" else "normalized-record-v1",
        origem="unknown_member_fallback",
    )


@dataclass(frozen=True)
class FonteRegistry:
    fonte: FonteChave
    familia: str
    descricao: str
    tipo_distribuicao: TipoDistribuicao
    dataset_path_template: str
    arquivo_principal_template: str
    primeiro_ano: int | None
    ultimo_ano: int | None
    obrigatorio: bool
    status_suporte: StatusSuporte
    dependencias: tuple[FonteChave, ...]
    datasets: tuple[DatasetFonte, ...]
    artifact_type: str = "annual_package"
    update_cadence: str = "irregular"
    remote_probe_strategy: str = "ckan_head_sha"
    version_semantics: str = "all_versions_retained"
    reconcile_policy: str = "artifact_member_replace"

    @property
    def total_datasets(self) -> int:
        return len(self.datasets)

    @property
    def datasets_obrigatorios(self) -> int:
        return sum(1 for item in self.datasets if item.obrigatorio)

    @property
    def datasets_opcionais(self) -> int:
        return sum(1 for item in self.datasets if not item.obrigatorio)

    def render_arquivo_principal(self, *, ano: int | None) -> str:
        if "{ano}" in self.arquivo_principal_template:
            if ano is None:
                raise ValueError("ano_obrigatorio_para_arquivo_principal")
            return self.arquivo_principal_template.format(ano=ano)
        return self.arquivo_principal_template


def _datasets_financeiro(prefixo: Literal["dfp", "itr"]) -> tuple[DatasetFonte, ...]:
    datasets = [
        DatasetFonte(
            dataset="documento_principal",
            descricao=f"Cabecalho documental {prefixo.upper()}",
            member_name_template=f"{prefixo}_cia_aberta_{{ano}}.csv",
            row_kind=f"{prefixo}_documento",
            destino_promovido="documentos_financeiros",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_financeiro_row",
            chaves_relacao=("cnpj_companhia", "codigo_cvm", "id_documento"),
            observacoes="Arquivo base do pacote anual; deve ser processado antes dos membros dependentes.",
        ),
        DatasetFonte(
            dataset="composicao_capital",
            descricao=f"Composicao de capital {prefixo.upper()}",
            member_name_template=f"{prefixo}_cia_aberta_composicao_capital_{{ano}}.csv",
            row_kind=f"{prefixo}_composicao_capital",
            destino_promovido="composicoes_capital",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_financeiro_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="parecer",
            descricao=f"Pareceres e declaracoes {prefixo.upper()}",
            member_name_template=f"{prefixo}_cia_aberta_parecer_{{ano}}.csv",
            row_kind=f"{prefixo}_parecer",
            destino_promovido="pareceres_financeiros",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_financeiro_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
    ]
    for nome_arquivo, tipo_demonstracao, escopo in arquivos_demonstracao(prefixo, 2025):
        datasets.append(
            DatasetFonte(
                dataset=f"demonstracao_{tipo_demonstracao.lower()}_{escopo.lower()}",
                descricao=f"Demonstracao {tipo_demonstracao} {escopo} {prefixo.upper()}",
                member_name_template=nome_arquivo.replace("2025", "{ano}"),
                row_kind=f"{prefixo}_demonstracao",
                destino_promovido="demonstracoes_financeiras",
                obrigatorio=True,
                status_suporte="suportado",
                normalizador="normalizar_financeiro_row",
                chaves_relacao=("cnpj_companhia", "codigo_cvm", "id_documento"),
                observacoes=f"Tipo demonstracao={tipo_demonstracao}; escopo={escopo}.",
            )
        )
    return tuple(datasets)


def _datasets_fre() -> tuple[DatasetFonte, ...]:
    return (
        DatasetFonte(
            dataset="documentos",
            descricao="Cabecalho documental do FRE",
            member_name_template="fre_cia_aberta_{ano}.csv",
            row_kind="fre_documento",
            destino_promovido="fre_documentos",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "codigo_cvm", "id_documento"),
            observacoes="Processar primeiro para abastecer header_map de linhas filhas.",
        ),
        DatasetFonte(
            dataset="auditores",
            descricao="Informacoes de auditoria do FRE",
            member_name_template="fre_cia_aberta_auditor_{ano}.csv",
            row_kind="fre_auditor",
            destino_promovido="fre_auditores",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="capital_social",
            descricao="Capital social declarado no FRE",
            member_name_template="fre_cia_aberta_capital_social_{ano}.csv",
            row_kind="fre_capital_social",
            destino_promovido="fre_capital_social",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="posicao_acionaria",
            descricao="Posicao acionaria do FRE",
            member_name_template="fre_cia_aberta_posicao_acionaria_{ano}.csv",
            row_kind="fre_posicao_acionaria",
            destino_promovido="fre_posicoes_acionarias",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="remuneracao_total_orgao",
            descricao="Remuneracao total por orgao do FRE",
            member_name_template="fre_cia_aberta_remuneracao_total_orgao_{ano}.csv",
            row_kind="fre_remuneracao_total_orgao",
            destino_promovido="fre_remuneracoes_totais_orgaos",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="empregado_posicao_genero",
            descricao="Empregados por posicao e genero no FRE",
            member_name_template="fre_cia_aberta_empregado_posicao_declaracao_genero_{ano}.csv",
            row_kind="fre_empregado_posicao_genero",
            destino_promovido="fre_empregados_posicao_genero",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes="Membro opcional no MVP atual.",
        ),
        DatasetFonte(
            dataset="responsavel",
            descricao="Pessoas responsaveis pelo FRE",
            member_name_template="fre_cia_aberta_responsavel_{ano}.csv",
            row_kind="fre_responsavel",
            destino_promovido="fre_responsaveis",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="capital_social_classe_acao",
            descricao="Classes de acoes do capital social",
            member_name_template="fre_cia_aberta_capital_social_classe_acao_{ano}.csv",
            row_kind="fre_capital_social_classe_acao",
            destino_promovido="fre_capital_social_classes_acoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="capital_social_titulo_conversivel",
            descricao="Titulos conversiveis do capital social",
            member_name_template="fre_cia_aberta_capital_social_titulo_conversivel_{ano}.csv",
            row_kind="fre_capital_social_titulo_conversivel",
            destino_promovido="fre_capital_social_titulos_conversiveis",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="distribuicao_capital",
            descricao="Distribuicao de capital no FRE",
            member_name_template="fre_cia_aberta_distribuicao_capital_{ano}.csv",
            row_kind="fre_distribuicao_capital",
            destino_promovido="fre_distribuicao_capital",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="distribuicao_capital_classe_acao",
            descricao="Classes de acoes da distribuicao de capital",
            member_name_template="fre_cia_aberta_distribuicao_capital_classe_acao_{ano}.csv",
            row_kind="fre_distribuicao_capital_classe_acao",
            destino_promovido="fre_distribuicao_capital_classes_acoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="posicao_acionaria_classe_acao",
            descricao="Classes de acoes da posicao acionaria",
            member_name_template="fre_cia_aberta_posicao_acionaria_classe_acao_{ano}.csv",
            row_kind="fre_posicao_acionaria_classe_acao",
            destino_promovido="fre_posicoes_acionarias_classes_acoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="remuneracao_maxima_minima_media",
            descricao="Remuneracao maxima, minima e media do FRE",
            member_name_template="fre_cia_aberta_remuneracao_maxima_minima_media_{ano}.csv",
            row_kind="fre_remuneracao_maxima_minima_media",
            destino_promovido="fre_remuneracoes_maximas_minimas_medias",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="remuneracao_variavel",
            descricao="Remuneracao variavel do FRE",
            member_name_template="fre_cia_aberta_remuneracao_variavel_{ano}.csv",
            row_kind="fre_remuneracao_variavel",
            destino_promovido="fre_remuneracoes_variaveis",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="remuneracao_acao",
            descricao="Remuneracao baseada em acoes do FRE",
            member_name_template="fre_cia_aberta_remuneracao_acao_{ano}.csv",
            row_kind="fre_remuneracao_acao",
            destino_promovido="fre_remuneracoes_acoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="acao_entregue",
            descricao="Acoes entregues do FRE",
            member_name_template="fre_cia_aberta_acao_entregue_{ano}.csv",
            row_kind="fre_acao_entregue",
            destino_promovido="fre_acoes_entregues",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="auditor_responsavel",
            descricao="Auditores responsaveis do FRE",
            member_name_template="fre_cia_aberta_auditor_responsavel_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="informacao_financeira",
            descricao="Informacoes financeiras do FRE",
            member_name_template="fre_cia_aberta_informacao_financeira_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="distribuicao_dividendos",
            descricao="Distribuicao de dividendos do FRE",
            member_name_template="fre_cia_aberta_distribuicao_dividendos_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="distribuicao_dividendos_classe_acao",
            descricao="Classes de acoes na distribuicao de dividendos",
            member_name_template="fre_cia_aberta_distribuicao_dividendos_classe_acao_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="endividamento",
            descricao="Endividamento do emissor no FRE",
            member_name_template="fre_cia_aberta_endividamento_{ano}.csv",
            row_kind="fre_endividamento",
            destino_promovido="fre_endividamentos",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="obrigacao",
            descricao="Obrigacoes do emissor no FRE",
            member_name_template="fre_cia_aberta_obrigacao_{ano}.csv",
            row_kind="fre_obrigacao",
            destino_promovido="fre_obrigacoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="historico_emissor",
            descricao="Historico do emissor no FRE",
            member_name_template="fre_cia_aberta_historico_emissor_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="grupo_economico_reestruturacao",
            descricao="Grupo economico e reestruturacoes no FRE",
            member_name_template="fre_cia_aberta_grupo_economico_reestruturacao_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="ativo_imobilizado",
            descricao="Ativos imobilizados do FRE",
            member_name_template="fre_cia_aberta_ativo_imobilizado_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="ativo_intangivel",
            descricao="Ativos intangiveis do FRE",
            member_name_template="fre_cia_aberta_ativo_intangivel_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="participacao_sociedade",
            descricao="Participacoes em sociedades no FRE",
            member_name_template="fre_cia_aberta_participacao_sociedade_{ano}.csv",
            row_kind="fre_participacao_sociedade",
            destino_promovido="fre_participacoes_sociedades",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="participacao_sociedade_valorizacao_acao",
            descricao="Valorizacao de acoes em participacoes no FRE",
            member_name_template="fre_cia_aberta_participacao_sociedade_valorizacao_acao_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="administrador_membro_conselho_fiscal",
            descricao="Membros do conselho fiscal e administradores no FRE",
            member_name_template="fre_cia_aberta_administrador_membro_conselho_fiscal_{ano}.csv",
            row_kind="fre_administrador_membro_conselho_fiscal",
            destino_promovido="fre_administradores_membros_conselho_fiscal",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="membro_comite",
            descricao="Membros de comites no FRE",
            member_name_template="fre_cia_aberta_membro_comite_{ano}.csv",
            row_kind="fre_membro_comite",
            destino_promovido="fre_membros_comites",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="relacao_familiar",
            descricao="Relacoes familiares declaradas no FRE",
            member_name_template="fre_cia_aberta_relacao_familiar_{ano}.csv",
            row_kind="fre_relacao_familiar",
            destino_promovido="fre_relacoes_familiares",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="relacao_subordinacao",
            descricao="Relacoes de subordinacao declaradas no FRE",
            member_name_template="fre_cia_aberta_relacao_subordinacao_{ano}.csv",
            row_kind="fre_relacao_subordinacao",
            destino_promovido="fre_relacoes_subordinacao",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="transacao_parte_relacionada",
            descricao="Transacoes com partes relacionadas no FRE",
            member_name_template="fre_cia_aberta_transacao_parte_relacionada_{ano}.csv",
            row_kind="fre_transacao_parte_relacionada",
            destino_promovido="fre_transacoes_partes_relacionadas",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="capital_social_aumento",
            descricao="Aumentos de capital social no FRE",
            member_name_template="fre_cia_aberta_capital_social_aumento_{ano}.csv",
            row_kind="fre_capital_social_aumento",
            destino_promovido="fre_capital_social_aumentos",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="capital_social_aumento_classe_acao",
            descricao="Classes de acoes nos aumentos de capital social",
            member_name_template="fre_cia_aberta_capital_social_aumento_classe_acao_{ano}.csv",
            row_kind="fre_capital_social_aumento_classe_acao",
            destino_promovido="fre_capital_social_aumento_classes_acoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="capital_social_desdobramento",
            descricao="Desdobramentos de capital social no FRE",
            member_name_template="fre_cia_aberta_capital_social_desdobramento_{ano}.csv",
            row_kind="fre_capital_social_desdobramento",
            destino_promovido="fre_capital_social_desdobramentos",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="capital_social_desdobramento_classe_acao",
            descricao="Classes de acoes nos desdobramentos de capital social",
            member_name_template="fre_cia_aberta_capital_social_desdobramento_classe_acao_{ano}.csv",
            row_kind="fre_capital_social_desdobramento_classe_acao",
            destino_promovido="fre_capital_social_desdobramento_classes_acoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="capital_social_reducao",
            descricao="Reducoes de capital social no FRE",
            member_name_template="fre_cia_aberta_capital_social_reducao_{ano}.csv",
            row_kind="fre_capital_social_reducao",
            destino_promovido="fre_capital_social_reducoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="capital_social_reducao_classe_acao",
            descricao="Classes de acoes nas reducoes de capital social",
            member_name_template="fre_cia_aberta_capital_social_reducao_classe_acao_{ano}.csv",
            row_kind="fre_capital_social_reducao_classe_acao",
            destino_promovido="fre_capital_social_reducao_classes_acoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="direito_acao",
            descricao="Direitos de acoes declarados no FRE",
            member_name_template="fre_cia_aberta_direito_acao_{ano}.csv",
            row_kind="fre_direito_acao",
            destino_promovido="fre_direitos_acoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="volume_valor_mobiliario",
            descricao="Volume de valores mobiliarios no FRE",
            member_name_template="fre_cia_aberta_volume_valor_mobiliario_{ano}.csv",
            row_kind="fre_volume_valor_mobiliario",
            destino_promovido="fre_volumes_valores_mobiliarios",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="outro_valor_mobiliario",
            descricao="Outros valores mobiliarios no FRE",
            member_name_template="fre_cia_aberta_outro_valor_mobiliario_{ano}.csv",
            row_kind="fre_outro_valor_mobiliario",
            destino_promovido="fre_outros_valores_mobiliarios",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="titular_valor_mobiliario",
            descricao="Titulares de valores mobiliarios no FRE",
            member_name_template="fre_cia_aberta_titular_valor_mobiliario_{ano}.csv",
            row_kind="fre_titular_valor_mobiliario",
            destino_promovido="fre_titulares_valores_mobiliarios",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="mercado_estrangeiro",
            descricao="Mercados estrangeiros declarados no FRE",
            member_name_template="fre_cia_aberta_mercado_estrangeiro_{ano}.csv",
            row_kind="fre_mercado_estrangeiro",
            destino_promovido="fre_mercados_estrangeiros",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="titulo_exterior",
            descricao="Titulos emitidos no exterior no FRE",
            member_name_template="fre_cia_aberta_titulo_exterior_{ano}.csv",
            row_kind="fre_titulo_exterior",
            destino_promovido="fre_titulos_exterior",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="plano_recompra",
            descricao="Planos de recompra de acoes no FRE",
            member_name_template="fre_cia_aberta_plano_recompra_{ano}.csv",
            row_kind="fre_plano_recompra",
            destino_promovido="fre_planos_recompra",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="plano_recompra_classe_acao",
            descricao="Classes de acoes nos planos de recompra",
            member_name_template="fre_cia_aberta_plano_recompra_classe_acao_{ano}.csv",
            row_kind="fre_plano_recompra_classe_acao",
            destino_promovido="fre_plano_recompra_classes_acoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="valor_mobiliario_tesouraria_movimentacao",
            descricao="Movimentacoes de valores mobiliarios em tesouraria",
            member_name_template="fre_cia_aberta_valor_mobiliario_tesouraria_movimentacao_{ano}.csv",
            row_kind="fre_valor_mobiliario_tesouraria_movimentacao",
            destino_promovido="fre_valores_mobiliarios_tesouraria_movimentacoes",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="valor_mobiliario_tesouraria_ultimo_exercicio",
            descricao="Ultimo exercicio de valores mobiliarios em tesouraria",
            member_name_template="fre_cia_aberta_valor_mobiliario_tesouraria_ultimo_exercicio_{ano}.csv",
            row_kind="fre_valor_mobiliario_tesouraria_ultimo_exercicio",
            destino_promovido="fre_valores_mobiliarios_tesouraria_ultimos_exercicios",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="politica_negociacao",
            descricao="Politica de negociacao no FRE",
            member_name_template="fre_cia_aberta_politica_negociacao_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="politica_negociacao_cargo",
            descricao="Cargos e politicas de negociacao no FRE",
            member_name_template="fre_cia_aberta_politica_negociacao_cargo_{ano}.csv",
            row_kind=None,
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="pendente_mapeamento",
            normalizador=None,
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="administrador_pcd",
            descricao="Declaracao PCD dos administradores",
            member_name_template="fre_cia_aberta_administrador_PCD_{ano}.csv",
            row_kind="fre_administrador_pcd",
            destino_promovido="fre_administradores_pcd",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="administrador_declaracao_genero",
            descricao="Declaracao de genero dos administradores",
            member_name_template="fre_cia_aberta_administrador_declaracao_genero_{ano}.csv",
            row_kind="fre_administrador_declaracao_genero",
            destino_promovido="fre_administradores_declaracao_genero",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="administrador_declaracao_raca",
            descricao="Declaracao de raca dos administradores",
            member_name_template="fre_cia_aberta_administrador_declaracao_raca_{ano}.csv",
            row_kind="fre_administrador_declaracao_raca",
            destino_promovido="fre_administradores_declaracao_raca",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="empregado_posicao_declaracao_raca",
            descricao="Declaracao de raca por posicao de empregados",
            member_name_template="fre_cia_aberta_empregado_posicao_declaracao_raca_{ano}.csv",
            row_kind="fre_empregado_posicao_declaracao_raca",
            destino_promovido="fre_empregados_posicao_declaracao_raca",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="empregado_posicao_faixa_etaria",
            descricao="Faixa etaria por posicao de empregados",
            member_name_template="fre_cia_aberta_empregado_posicao_faixa_etaria_{ano}.csv",
            row_kind="fre_empregado_posicao_faixa_etaria",
            destino_promovido="fre_empregados_posicao_faixa_etaria",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="empregado_posicao_local",
            descricao="Localizacao por posicao de empregados",
            member_name_template="fre_cia_aberta_empregado_posicao_local_{ano}.csv",
            row_kind="fre_empregado_posicao_local",
            destino_promovido="fre_empregados_posicao_local",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="empregado_pcd",
            descricao="PCD por posicao de empregados",
            member_name_template="fre_cia_aberta_empregado_PCD_{ano}.csv",
            row_kind="fre_empregado_pcd",
            destino_promovido="fre_empregados_pcd",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="empregado_local_declaracao_genero",
            descricao="Declaracao de genero por localizacao de empregados",
            member_name_template="fre_cia_aberta_empregado_local_declaracao_genero_{ano}.csv",
            row_kind="fre_empregado_local_declaracao_genero",
            destino_promovido="fre_empregados_local_declaracao_genero",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="empregado_local_declaracao_raca",
            descricao="Declaracao de raca por localizacao de empregados",
            member_name_template="fre_cia_aberta_empregado_local_declaracao_raca_{ano}.csv",
            row_kind="fre_empregado_local_declaracao_raca",
            destino_promovido="fre_empregados_local_declaracao_raca",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
        DatasetFonte(
            dataset="empregado_local_faixa_etaria",
            descricao="Faixa etaria por localizacao de empregados",
            member_name_template="fre_cia_aberta_empregado_local_faixa_etaria_{ano}.csv",
            row_kind="fre_empregado_local_faixa_etaria",
            destino_promovido="fre_empregados_local_faixa_etaria",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fre_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
        ),
    )


def _datasets_fca() -> tuple[DatasetFonte, ...]:
    return (
        DatasetFonte(
            dataset="original",
            descricao="Cabecalho documental do FCA",
            member_name_template="fca_cia_aberta_{ano}.csv",
            row_kind="fca_documento",
            destino_promovido="fca_documentos",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "codigo_cvm", "id_documento"),
            observacoes="Processar primeiro para ancorar membros filhos do mesmo documento.",
        ),
        DatasetFonte(
            dataset="geral",
            descricao="Dados gerais do formulario cadastral",
            member_name_template="fca_cia_aberta_geral_{ano}.csv",
            row_kind="fca_geral",
            destino_promovido="fca_geral",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "codigo_cvm", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="endereco",
            descricao="Enderecos declarados no FCA",
            member_name_template="fca_cia_aberta_endereco_{ano}.csv",
            row_kind="fca_endereco",
            destino_promovido="fca_enderecos",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="dri",
            descricao="Diretor de relacoes com investidores",
            member_name_template="fca_cia_aberta_dri_{ano}.csv",
            row_kind="fca_dri",
            destino_promovido="fca_dri",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="auditor",
            descricao="Auditoria independente do FCA",
            member_name_template="fca_cia_aberta_auditor_{ano}.csv",
            row_kind="fca_auditor",
            destino_promovido="fca_auditores",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="valor_mobiliario",
            descricao="Valores mobiliarios negociados",
            member_name_template="fca_cia_aberta_valor_mobiliario_{ano}.csv",
            row_kind="fca_valor_mobiliario",
            destino_promovido="fca_valores_mobiliarios",
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes=None,
        ),
        DatasetFonte(
            dataset="escriturador",
            descricao="Escriturador de acoes",
            member_name_template="fca_cia_aberta_escriturador_{ano}.csv",
            row_kind="fca_escriturador",
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes="Suporte atual apenas em staging.",
        ),
        DatasetFonte(
            dataset="canal_divulgacao",
            descricao="Canais de divulgacao",
            member_name_template="fca_cia_aberta_canal_divulgacao_{ano}.csv",
            row_kind="fca_canal_divulgacao",
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes="Suporte atual apenas em staging.",
        ),
        DatasetFonte(
            dataset="departamento_acionistas",
            descricao="Departamento de acionistas",
            member_name_template="fca_cia_aberta_departamento_acionistas_{ano}.csv",
            row_kind="fca_departamento_acionistas",
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes="Suporte atual apenas em staging.",
        ),
        DatasetFonte(
            dataset="pais_estrangeiro_negociacao",
            descricao="Paises estrangeiros de negociacao",
            member_name_template="fca_cia_aberta_pais_estrangeiro_negociacao_{ano}.csv",
            row_kind="fca_pais_estrangeiro_negociacao",
            destino_promovido=None,
            obrigatorio=False,
            status_suporte="suportado",
            normalizador="normalizar_fca_row",
            chaves_relacao=("cnpj_companhia", "id_documento"),
            observacoes="Suporte atual apenas em staging.",
        ),
    )


def _datasets_ipe() -> tuple[DatasetFonte, ...]:
    return (
        DatasetFonte(
            dataset="original",
            descricao="Documento principal do IPE",
            member_name_template="ipe_cia_aberta_{ano}.csv",
            row_kind="ipe_documento",
            destino_promovido="ipe_documentos",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_ipe_row",
            chaves_relacao=("cnpj_companhia", "codigo_cvm", "protocolo_entrega"),
            observacoes="Arquivo unico do pacote anual IPE; deve ser processado primeiro.",
        ),
    )


def _datasets_vlmo() -> tuple[DatasetFonte, ...]:
    return (
        DatasetFonte(
            dataset="original",
            descricao="Documento principal do VLMO",
            member_name_template="vlmo_cia_aberta_{ano}.csv",
            row_kind="vlmo_documento",
            destino_promovido="vlmo_documentos",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_vlmo_row",
            chaves_relacao=("cnpj_companhia", "codigo_cvm", "protocolo_entrega"),
            observacoes="Processar primeiro para ancorar versao e cabecalho documental do pacote.",
        ),
        DatasetFonte(
            dataset="consolidado",
            descricao="Posicoes e movimentacoes consolidadas do VLMO",
            member_name_template="vlmo_cia_aberta_con_{ano}.csv",
            row_kind="vlmo_consolidado",
            destino_promovido="vlmo_consolidado",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_vlmo_row",
            chaves_relacao=("cnpj_companhia", "data_referencia", "versao"),
            observacoes="Cobertura consolidada de valores mobiliarios negociados e detidos.",
        ),
    )


def _datasets_fii() -> tuple[DatasetFonte, ...]:
    return tuple(
        DatasetFonte(
            dataset=secao,
            descricao=descricao,
            member_name_template=f"inf_mensal_fii_{secao}_{{ano}}.csv",
            row_kind=f"fii_{secao}",
            destino_promovido=f"fii_informes_{tabela}",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_fii_row",
            chaves_relacao=("CNPJ_Fundo_Classe", "Data_Referencia", "Versao"),
            observacoes="Os tres membros anuais sao preparados e publicados como uma unidade.",
        )
        for secao, descricao, tabela in (
            ("geral", "Perfil cadastral e operacional do informe mensal", "gerais"),
            ("complemento", "Patrimonio, cotistas e indicadores mensais", "complementos"),
            ("ativo_passivo", "Composicao dos ativos, direitos e passivos", "ativos_passivos"),
        )
    )


def _datasets_cgvn() -> tuple[DatasetFonte, ...]:
    return (
        DatasetFonte(
            dataset="original",
            descricao="Documento principal do CGVN",
            member_name_template="cgvn_cia_aberta_{ano}.csv",
            row_kind="cgvn_documento",
            destino_promovido="cgvn_documentos",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_cgvn_row",
            chaves_relacao=("cnpj_companhia", "codigo_cvm", "id_documento", "versao"),
            observacoes="Cabecalho documental e dados gerais do informe de governanca corporativa.",
        ),
        DatasetFonte(
            dataset="praticas",
            descricao="Praticas adotadas e justificativas do CGVN",
            member_name_template="cgvn_cia_aberta_praticas_{ano}.csv",
            row_kind="cgvn_pratica",
            destino_promovido="cgvn_praticas",
            obrigatorio=True,
            status_suporte="suportado",
            normalizador="normalizar_cgvn_row",
            chaves_relacao=("cnpj_companhia", "data_referencia", "versao", "id_item", "linha_origem"),
            observacoes="Adesao aos principios de governanca corporativa com explicacoes detalhadas.",
        ),
    )


_FONTES: tuple[FonteRegistry, ...] = (
    FonteRegistry(
        fonte="cadastro",
        familia="cadastro_cvm",
        descricao="Base cadastral de companhias abertas e emissor estrangeiro.",
        tipo_distribuicao="csv_unico",
        dataset_path_template="CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv",
        arquivo_principal_template="cad_cia_aberta.csv",
        primeiro_ano=None,
        ultimo_ano=None,
        obrigatorio=True,
        status_suporte="suportado",
        dependencias=(),
        datasets=(
            DatasetFonte(
                dataset="cadastro_aberta",
                descricao="Cadastro base de companhias abertas",
                member_name_template="cad_cia_aberta.csv",
                row_kind="cadastro_registro_cvm",
                destino_promovido="companhias",
                obrigatorio=True,
                status_suporte="suportado",
                normalizador="normalizar_linha_cadastro",
                chaves_relacao=("cnpj_companhia", "codigo_cvm"),
                observacoes="Raiz de identidade do dominio.",
            ),
            DatasetFonte(
                dataset="cadastro_estrangeira",
                descricao="Cadastro de emissor estrangeiro relacionado",
                member_name_template="cad_cia_estrang.csv",
                row_kind="cadastro_registro_cvm",
                destino_promovido="companhias",
                obrigatorio=True,
                status_suporte="suportado",
                normalizador="normalizar_linha_cadastro_estrangeira",
                chaves_relacao=("cnpj_companhia", "codigo_cvm"),
                observacoes="Complementa malha de identidade para documentos ancorados fora do cadastro aberto.",
            ),
        ),
        artifact_type="current_snapshot",
        update_cadence="weekday",
        version_semantics="current_state_only",
        reconcile_policy="current_snapshot_replace",
    ),
    FonteRegistry(
        fonte="dfp",
        familia="documentos_financeiros",
        descricao="Pacote anual DFP com cabecalho, demonstracoes, parecer e composicao de capital.",
        tipo_distribuicao="zip_anual",
        dataset_path_template="CIA_ABERTA/DOC/DFP/DADOS/dfp_cia_aberta_{ano}.zip",
        arquivo_principal_template="dfp_cia_aberta_{ano}.zip",
        primeiro_ano=2010,
        ultimo_ano=None,
        obrigatorio=True,
        status_suporte="suportado",
        dependencias=("cadastro",),
        datasets=_datasets_financeiro("dfp"),
        artifact_type="annual_zip_replacement",
        update_cadence="weekday_or_weekly",
    ),
    FonteRegistry(
        fonte="itr",
        familia="documentos_financeiros",
        descricao="Pacote anual ITR com cabecalho, demonstracoes, parecer e composicao de capital.",
        tipo_distribuicao="zip_anual",
        dataset_path_template="CIA_ABERTA/DOC/ITR/DADOS/itr_cia_aberta_{ano}.zip",
        arquivo_principal_template="itr_cia_aberta_{ano}.zip",
        primeiro_ano=2010,
        ultimo_ano=None,
        obrigatorio=True,
        status_suporte="suportado",
        dependencias=("cadastro",),
        datasets=_datasets_financeiro("itr"),
        artifact_type="annual_zip_replacement",
        update_cadence="weekday_or_weekly",
    ),
    FonteRegistry(
        fonte="fre",
        familia="formulario_referencia",
        descricao="Pacote anual FRE MVP com cabecalho e cinco grupos filhos promovidos.",
        tipo_distribuicao="zip_anual",
        dataset_path_template="CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{ano}.zip",
        arquivo_principal_template="fre_cia_aberta_{ano}.zip",
        primeiro_ano=2010,
        ultimo_ano=None,
        obrigatorio=True,
        status_suporte="suportado",
        dependencias=("cadastro",),
        datasets=_datasets_fre(),
        artifact_type="annual_zip_replacement",
        update_cadence="weekday_or_weekly",
    ),
    FonteRegistry(
        fonte="fca",
        familia="formulario_cadastral",
        descricao="Pacote anual FCA com promocao de datasets de maior valor e staging dos demais membros.",
        tipo_distribuicao="zip_anual",
        dataset_path_template="CIA_ABERTA/DOC/FCA/DADOS/fca_cia_aberta_{ano}.zip",
        arquivo_principal_template="fca_cia_aberta_{ano}.zip",
        primeiro_ano=2010,
        ultimo_ano=None,
        obrigatorio=True,
        status_suporte="suportado",
        dependencias=("cadastro",),
        datasets=_datasets_fca(),
        artifact_type="annual_zip_replacement",
        update_cadence="weekday_or_weekly",
    ),
    FonteRegistry(
        fonte="ipe",
        familia="informacoes_periodicas_eventuais",
        descricao="Pacote anual IPE com documento principal promovido.",
        tipo_distribuicao="zip_anual",
        dataset_path_template="CIA_ABERTA/DOC/IPE/DADOS/ipe_cia_aberta_{ano}.zip",
        arquivo_principal_template="ipe_cia_aberta_{ano}.zip",
        primeiro_ano=2003,
        ultimo_ano=None,
        obrigatorio=True,
        status_suporte="suportado",
        dependencias=("cadastro",),
        datasets=_datasets_ipe(),
        artifact_type="annual_zip_replacement",
        update_cadence="weekday_or_weekly",
    ),
    FonteRegistry(
        fonte="vlmo",
        familia="valores_mobiliarios_negociados_detidos",
        descricao="Pacote anual VLMO com documento principal e consolidado promovidos.",
        tipo_distribuicao="zip_anual",
        dataset_path_template="CIA_ABERTA/DOC/VLMO/DADOS/vlmo_cia_aberta_{ano}.zip",
        arquivo_principal_template="vlmo_cia_aberta_{ano}.zip",
        primeiro_ano=2018,
        ultimo_ano=None,
        obrigatorio=True,
        status_suporte="suportado",
        dependencias=("cadastro",),
        datasets=_datasets_vlmo(),
        artifact_type="annual_zip_replacement",
        update_cadence="weekday_or_weekly",
    ),
    FonteRegistry(
        fonte="cgvn",
        familia="governanca",
        descricao="Pacote anual CGVN/ICBGC com documento principal e praticas promovidos.",
        tipo_distribuicao="zip_anual",
        dataset_path_template="CIA_ABERTA/DOC/CGVN/DADOS/cgvn_cia_aberta_{ano}.zip",
        arquivo_principal_template="cgvn_cia_aberta_{ano}.zip",
        primeiro_ano=2018,
        ultimo_ano=None,
        obrigatorio=True,
        status_suporte="suportado",
        dependencias=("cadastro",),
        datasets=_datasets_cgvn(),
        artifact_type="annual_zip_replacement",
        update_cadence="weekday_or_weekly",
    ),
    FonteRegistry(
        fonte="fii",
        familia="fundos_de_investimento_imobiliario",
        descricao="Informe Mensal Estruturado de Fundos de Investimento Imobiliario.",
        tipo_distribuicao="zip_anual",
        dataset_path_template="FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_{ano}.zip",
        arquivo_principal_template="inf_mensal_fii_{ano}.zip",
        primeiro_ano=2016,
        ultimo_ano=None,
        obrigatorio=True,
        status_suporte="suportado",
        dependencias=(),
        datasets=_datasets_fii(),
        artifact_type="annual_zip_replacement",
        update_cadence="weekly",
    ),
)


def listar_fontes() -> list[FonteRegistry]:
    return list(_FONTES)


def fontes_implementadas() -> list[FonteRegistry]:
    return [fonte for fonte in _FONTES if fonte.status_suporte == "suportado"]


def obter_fonte(fonte: str) -> FonteRegistry | None:
    for item in _FONTES:
        if item.fonte == fonte:
            return item
    return None


def listar_datasets(fonte: str) -> list[DatasetFonte]:
    fonte_item = obter_fonte(fonte)
    return [] if fonte_item is None else list(fonte_item.datasets)


def dataset_por_row_kind(row_kind: str) -> DatasetFonte | None:
    for fonte in _FONTES:
        for dataset in fonte.datasets:
            if dataset.row_kind == row_kind:
                return dataset
    return None


def dataset_por_member_name(fonte: str, member_name: str, ano: int) -> DatasetFonte | None:
    fonte_item = obter_fonte(fonte)
    if fonte_item is None:
        return None
    for dataset in fonte_item.datasets:
        if dataset.render_member_name(ano=ano) == member_name:
            return dataset
    return None
