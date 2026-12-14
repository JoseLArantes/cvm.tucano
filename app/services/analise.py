from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections import OrderedDict, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast

from sqlalchemy import and_, delete, desc, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import get_settings
from app.models.analise import (
    AnaliseContextoRevision,
    AnaliseFatoRevision,
    AnaliseFundamentalistaSnapshot,
    AnaliseMaterializacaoCampanha,
    AnaliseMaterializacaoCampanhaItem,
    AnaliseMaterializacaoChunkExecucao,
    AnaliseMaterializacaoControle,
    AnaliseMaterializacaoExecucao,
)
from app.models.cgvn import CgvnDocumento, CgvnPratica
from app.models.companhia import Companhia
from app.models.financeiro import ComposicaoCapital, DemonstracaoFinanceira, DocumentoFinanceiro, ParecerFinanceiro
from app.models.fre import FreCapitalSocialAumento, FreEmpregadoPosicaoGenero, FreRemuneracaoTotalOrgao
from app.models.ingestion import IngestionRun
from app.models.ipe import IpeDocumento
from app.models.sincronizacao import ExecucaoSincronizacao
from app.models.vlmo import VlmoConsolidado
from app.schemas.analise import (
    AccountingJudgments,
    AnaliseBasePeriodo,
    AnaliseBriefReferencias,
    AnaliseBriefResposta,
    AnaliseCompanhiaResumo,
    AnaliseComparables,
    AnaliseComparacaoItem,
    AnaliseComparacoesResposta,
    AnaliseComparisonKind,
    AnaliseComparisonUnit,
    AnaliseContextoPadrao,
    AnaliseCoveragePeriodoItem,
    AnaliseCoverageResposta,
    AnaliseDiagnosticoLayer,
    AnaliseDiagnosticoReasonCode,
    AnaliseDiagnosticoRemediationCode,
    AnaliseEscopo,
    AnaliseEventBucket,
    AnaliseEvento,
    AnaliseEventosResposta,
    AnaliseEvidenceDocumentDetails,
    AnaliseEvidenceDossierItem,
    AnaliseEvidenceGraph,
    AnaliseEvidenceGraphEdge,
    AnaliseEvidenceGraphNode,
    AnaliseEvidenceItem,
    AnaliseEvidenceRelationship,
    AnaliseEvidenceTrailResponse,
    AnaliseForm,
    AnaliseFundamentalistaEtapas,
    AnaliseFundamentalistaEventosResposta,
    AnaliseFundamentalistaEvidenciaDetalhe,
    AnaliseFundamentalistaPeriodoResposta,
    AnaliseFundamentalistaResposta,
    AnaliseGovernancaResposta,
    AnaliseIssue,
    AnaliseLinkSet,
    AnaliseManifestoResposta,
    AnaliseMaterializacaoRepairItem,
    AnaliseMaterializacaoRepairRequest,
    AnaliseMaterializacaoRepairResposta,
    AnaliseMetricaCatalogoItem,
    AnaliseMetricaDisponibilidade,
    AnaliseMetricasCatalogoResposta,
    AnaliseMetricType,
    AnaliseNaturezaPeriodo,
    AnalisePainelPosicaoFinanceira,
    AnalisePeriodicidade,
    AnalisePeriodoDisponivel,
    AnalisePessoasResposta,
    AnalisePonteCaixaItem,
    AnalisePonteCaixaPeriodo,
    AnalisePonteCaixaUnavailableReason,
    AnaliseProvenienciaItem,
    AnaliseQualidadeResposta,
    AnaliseQualidadeResumo,
    AnaliseRecorteEfetivo,
    AnaliseResolutionMetadata,
    AnaliseRestatementContaAlterada,
    AnaliseRestatementItem,
    AnaliseRestatementsResposta,
    AnaliseSeriesDiagnosticoMetricReason,
    AnaliseSeriesDiagnosticoPeriodo,
    AnaliseSeriesDiagnosticoResposta,
    AnaliseSeriesObservation,
    AnaliseSeriesResposta,
    AnaliseSeriesUnavailable,
    AnaliseSignal,
    AnaliseSinaisResposta,
    AnaliseStageCaixaSolidez,
    AnaliseStageGovernancaConclusao,
    AnaliseStagePontoPartida,
    AnaliseStageResultadoEficiencia,
    AnaliseTemporalObservation,
    AnaliseUnit,
    AnaliseValueSource,
    CapitalAllocation,
    CapitalAllocationItem,
    CashReconciliation,
    CashReconciliationItem,
    CompactEvidenceRef,
    ComparabilityItemDetail,
    ComparabilityItems,
    DebtProfile,
    DiagnosticoFundamental,
    DiagnosticoFundamentalDimensao,
    DiagnosticoFundamentalObservation,
    MarginStack,
    MarginStackItem,
    MaterialChangeItem,
    MaterialChanges,
    NeutralConclusion,
    NextFilingWatchlist,
    NextFilingWatchlistItem,
    ProvisionPanel,
    ResultBridge,
    ResultBridgeItem,
    SegmentPanel,
    WorkingCapitalItem,
    WorkingCapitalPanel,
)
from app.services.financeiro_valores import valor_conta_ajustado

CALCULATION_VERSION: Literal["2026.4"] = "2026.4"
FUNDAMENTALISTA_REPORT_VERSION = "2.1.0"
_settings = get_settings()
logger = logging.getLogger(__name__)
DB_SCOPE_TO_API: dict[str, AnaliseEscopo] = {"consolidado": "consolidated", "individual": "individual"}
API_SCOPE_TO_DB: dict[AnaliseEscopo, str] = {"consolidated": "consolidado", "individual": "individual"}
FORM_FLOW_PRIORITY = ("ITR", "DFP")
_MATERIALIZACAO_ACTIVE_CAMPAIGN_STATUSES = {"pending", "running"}
_MATERIALIZACAO_ACTIVE_ITEM_STATUSES = {"pending", "running"}
_MATERIALIZACAO_ACTIVE_CHUNK_STATUSES = {"queued", "running"}
_MATERIALIZACAO_TERMINAL_CHUNK_STATUSES = {"success", "failed", "stale", "cancelled"}
_ANALYSIS_SESSION_CACHE_LIMIT = 4


@dataclass(frozen=True)
class FundamentalistaServiceResult:
    response: AnaliseFundamentalistaResposta
    source: Literal["db_snapshot", "compiled_canonical", "compiled_runtime"]
    generation: str
    fingerprint: str


def clear_analysis_session_cache(db: Session) -> None:
    db.info.pop("analysis_service_cache", None)


def _analysis_cache_get(db: Session, namespace: str, key: tuple[Any, ...]) -> tuple[bool, Any]:
    root = db.info.get("analysis_service_cache")
    if not isinstance(root, dict):
        return False, None
    if root.get("transaction") is not db.get_transaction():
        clear_analysis_session_cache(db)
        return False, None
    bucket = root.get(namespace)
    if not isinstance(bucket, OrderedDict) or key not in bucket:
        return False, None
    value = bucket.pop(key)
    bucket[key] = value
    return True, value


def _analysis_cache_set(db: Session, namespace: str, key: tuple[Any, ...], value: Any) -> Any:
    transaction = db.get_transaction()
    root = db.info.get("analysis_service_cache")
    if not isinstance(root, dict) or root.get("transaction") is not transaction:
        root = {"transaction": transaction}
        db.info["analysis_service_cache"] = root
    bucket = root.setdefault(namespace, OrderedDict())
    if not isinstance(bucket, OrderedDict):
        bucket = OrderedDict()
        root[namespace] = bucket
    bucket[key] = value
    bucket.move_to_end(key)
    while len(bucket) > _ANALYSIS_SESSION_CACHE_LIMIT:
        bucket.popitem(last=False)
    return value


@dataclass(frozen=True)
class MetricSpec:
    metric_id: str
    nome: str
    metric_type: AnaliseMetricType
    unit: AnaliseUnit
    period_nature: AnaliseNaturezaPeriodo
    candidate_accounts: tuple[str, ...] = ()
    formula: str | None = None
    direction: Literal["higher_is_better", "lower_is_better", "contextual"] = "contextual"
    strategy: str = ""
    bases: tuple[AnaliseBasePeriodo, ...] = ("fy",)
    vertical_denominator_metric_id: str | None = None
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True)
class MaterializacaoGateBlocker:
    source_type: str
    execution_id: str | None
    run_id: str | None
    year: int | None
    status: str
    phase: str | None
    started_at: datetime | None


@dataclass(frozen=True)
class MaterializacaoGateState:
    status: Literal["green", "red"]
    reason_code: str
    gate_enabled: bool
    manual_control: Literal["auto", "paused"]
    manual_reason: str | None
    blocking_ingestions: int
    pending_ingestions: int
    next_check_at: datetime | None
    blockers: tuple[MaterializacaoGateBlocker, ...]


@dataclass(frozen=True)
class MaterializacaoRecuperacaoResultado:
    recovered_chunks: int
    recovered_items: int
    affected_campaigns: tuple[str, ...]
    chunk_ids: tuple[str, ...]


@dataclass(frozen=True)
class MaterializacaoReativacaoClassificacao:
    reason_code: str
    recoverable: bool
    active_chunk_id: str | None
    stale_chunk_count: int
    running_execution_count: int
    age_seconds: int | None


@dataclass(frozen=True)
class MaterializacaoReativacaoResultado:
    status: str
    reason_code: str
    affected_campaigns: tuple[str, ...]
    requeued_campaigns: tuple[str, ...]
    recovered_chunks: int
    recovered_items: int
    dispatcher_enqueued: bool
    triggered_at: datetime


@dataclass(frozen=True)
class MaterializacaoReativacaoSweepResultado:
    status: str
    reason_code: str
    affected_campaigns: tuple[str, ...]
    requeued_campaigns: tuple[str, ...]
    recovered_chunks: int
    recovered_items: int
    dispatcher_enqueued: bool
    triggered_at: datetime
    scanned_campaigns: int
    recoverable_campaigns: int


@dataclass
class ResolvedFact:
    metric_id: str
    period_id: str
    fiscal_year: int
    quarter: int | None
    period_nature: AnaliseNaturezaPeriodo
    period_basis: AnaliseBasePeriodo
    start_date: date | None
    end_date: date
    value: Decimal
    unit: AnaliseUnit
    scope: AnaliseEscopo
    form: AnaliseForm
    version: int | None
    restated: bool
    value_source: AnaliseValueSource
    comparables: AnaliseComparables
    provenance: list[AnaliseProvenienciaItem]


@dataclass
class ContextData:
    companhia: Companhia
    rows: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]
    documents: list[DocumentoFinanceiro]
    qualidade: AnaliseQualidadeResumo
    periodos_disponiveis: list[AnalisePeriodoDisponivel]
    issues: list[AnaliseIssue]
    capital_by_filing: dict[tuple[str, date, int], ComposicaoCapital]


METRIC_SPECS: dict[str, MetricSpec] = {
    "receita_liquida": MetricSpec(
        metric_id="receita_liquida",
        nome="Receita líquida",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        candidate_accounts=("3.01",),
        direction="higher_is_better",
        strategy="Seleciona a conta 3.01 do exercício corrente (`ordem_exercicio=ÚLTIMO`) e deriva fluxo trimestral isolado quando necessário.",
        bases=("fy", "quarter", "ytd"),
        limitations=("ITR pode trazer acumulado e trimestre isolado simultaneamente; o backend preserva essa distinção.",),
    ),
    "lucro_bruto": MetricSpec(
        metric_id="lucro_bruto",
        nome="Lucro bruto",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        candidate_accounts=("3.03",),
        direction="higher_is_better",
        strategy="Seleciona a conta 3.03 corrente e deriva trimestres quando necessário.",
        bases=("fy", "quarter", "ytd"),
    ),
    "ebit": MetricSpec(
        metric_id="ebit",
        nome="EBIT",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        candidate_accounts=("3.05",),
        direction="higher_is_better",
        strategy="Seleciona a conta 3.05 corrente e deriva trimestres quando necessário.",
        bases=("fy", "quarter", "ytd"),
    ),
    "lucro_liquido": MetricSpec(
        metric_id="lucro_liquido",
        nome="Lucro líquido",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        candidate_accounts=("3.11", "3.09"),
        direction="higher_is_better",
        strategy="Tenta 3.11 antes de 3.09 e usa somente o exercício corrente.",
        bases=("fy", "quarter", "ytd"),
    ),
    "lucro_liquido_controladora": MetricSpec(
        metric_id="lucro_liquido_controladora",
        nome="Lucro líquido atribuível à controladora",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        candidate_accounts=("3.11.01",),
        direction="higher_is_better",
        strategy="Seleciona a conta CVM 3.11.01 no exercício corrente, sem substituir pelo lucro consolidado.",
        bases=("fy", "quarter", "ytd"),
        limitations=("A métrica depende da divulgação separada da parcela atribuível à controladora.",),
    ),
    "lucro_liquido_nao_controladores": MetricSpec(
        metric_id="lucro_liquido_nao_controladores",
        nome="Lucro líquido atribuível a não controladores",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        candidate_accounts=("3.11.02",),
        direction="contextual",
        strategy="Seleciona a conta CVM 3.11.02 no exercício corrente.",
        bases=("fy", "quarter", "ytd"),
        limitations=("A métrica depende da divulgação separada da parcela atribuível a não controladores.",),
    ),
    "caixa_operacional": MetricSpec(
        metric_id="caixa_operacional",
        nome="Caixa gerado nas operações",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        candidate_accounts=("6.01.01", "6.01"),
        direction="higher_is_better",
        strategy="Usa o fluxo de caixa operacional do exercício corrente, preferindo a rubrica mais específica.",
        bases=("fy", "quarter", "ytd"),
    ),
    "depreciacao_amortizacao": MetricSpec(
        metric_id="depreciacao_amortizacao",
        nome="Depreciação e amortização",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        candidate_accounts=("6.01.01.02", "6.01.01.03", "6.01.01.04"),
        direction="contextual",
        strategy="Soma rubricas de depreciação e amortização do fluxo operacional quando disponíveis.",
        bases=("fy", "quarter", "ytd"),
        limitations=("A disponibilidade depende da abertura do fluxo de caixa na companhia emissora.",),
    ),
    "capex": MetricSpec(
        metric_id="capex",
        nome="CAPEX",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        candidate_accounts=("6.02.01", "6.02.02", "6.02"),
        direction="lower_is_better",
        strategy="Agrega desembolsos de investimento associados a CAPEX a partir do fluxo de caixa de investimentos.",
        bases=("fy", "quarter", "ytd"),
        limitations=("Pode incluir componentes de investimento não puramente orgânicos, conforme a abertura publicada pela companhia.",),
    ),
    "ativo_total": MetricSpec(
        metric_id="ativo_total",
        nome="Ativo total",
        metric_type="stock",
        unit="BRL",
        period_nature="instant",
        candidate_accounts=("1",),
        direction="higher_is_better",
        strategy="Seleciona o saldo do ativo total na data de referência do período.",
        bases=("fy", "quarter", "ytd"),
        vertical_denominator_metric_id="ativo_total",
    ),
    "ativo_circulante": MetricSpec(
        metric_id="ativo_circulante",
        nome="Ativo circulante",
        metric_type="stock",
        unit="BRL",
        period_nature="instant",
        candidate_accounts=("1.01",),
        direction="higher_is_better",
        strategy="Seleciona o saldo do ativo circulante na data de referência.",
        bases=("fy", "quarter", "ytd"),
        vertical_denominator_metric_id="ativo_total",
    ),
    "caixa_equivalentes": MetricSpec(
        metric_id="caixa_equivalentes",
        nome="Caixa e equivalentes de caixa",
        metric_type="stock",
        unit="BRL",
        period_nature="instant",
        candidate_accounts=("1.01.01",),
        direction="higher_is_better",
        strategy="Seleciona o saldo de caixa e equivalentes na data de referência.",
        bases=("fy", "quarter", "ytd"),
        vertical_denominator_metric_id="ativo_total",
    ),
    "passivo_total": MetricSpec(
        metric_id="passivo_total",
        nome="Passivo total",
        metric_type="stock",
        unit="BRL",
        period_nature="instant",
        candidate_accounts=("2",),
        direction="lower_is_better",
        strategy="Seleciona o saldo do passivo total na data de referência.",
        bases=("fy", "quarter", "ytd"),
        vertical_denominator_metric_id="ativo_total",
    ),
    "divida_bruta": MetricSpec(
        metric_id="divida_bruta",
        nome="Dívida bruta",
        metric_type="stock",
        unit="BRL",
        period_nature="instant",
        candidate_accounts=("2.01.04", "2.02.01"),
        direction="lower_is_better",
        strategy="Soma passivos financeiros de curto e longo prazo na data de referência.",
        bases=("fy", "quarter", "ytd"),
        vertical_denominator_metric_id="ativo_total",
    ),
    "passivo_circulante": MetricSpec(
        metric_id="passivo_circulante",
        nome="Passivo circulante",
        metric_type="stock",
        unit="BRL",
        period_nature="instant",
        candidate_accounts=("2.01",),
        direction="lower_is_better",
        strategy="Seleciona o saldo do passivo circulante na data de referência.",
        bases=("fy", "quarter", "ytd"),
        vertical_denominator_metric_id="ativo_total",
    ),
    "patrimonio_liquido": MetricSpec(
        metric_id="patrimonio_liquido",
        nome="Patrimônio líquido",
        metric_type="stock",
        unit="BRL",
        period_nature="instant",
        candidate_accounts=("2.03",),
        direction="higher_is_better",
        strategy="Seleciona o saldo do patrimônio líquido na data de referência.",
        bases=("fy", "quarter", "ytd"),
        vertical_denominator_metric_id="ativo_total",
    ),
    "margem_liquida": MetricSpec(
        metric_id="margem_liquida",
        nome="Margem líquida",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="lucro_liquido / receita_liquida",
        direction="contextual",
        strategy="Calculada pela divisão de lucro líquido por receita líquida no mesmo período.",
        bases=("fy", "quarter", "ytd"),
        vertical_denominator_metric_id=None,
        limitations=("Retornada como razão decimal canônica com `unit=ratio`.",),
    ),
    "margem_bruta": MetricSpec(
        metric_id="margem_bruta",
        nome="Margem bruta",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="lucro_bruto / receita_liquida",
        direction="contextual",
        strategy="Calculada como lucro bruto dividido por receita líquida.",
        bases=("fy", "quarter", "ytd"),
    ),
    "margem_ebit": MetricSpec(
        metric_id="margem_ebit",
        nome="Margem EBIT",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="ebit / receita_liquida",
        direction="contextual",
        strategy="Calculada como EBIT dividido por receita líquida.",
        bases=("fy", "quarter", "ytd"),
    ),
    "margem_ebitda": MetricSpec(
        metric_id="margem_ebitda",
        nome="Margem EBITDA",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="ebitda / receita_liquida",
        direction="contextual",
        strategy="Calculada como EBITDA dividido por receita líquida.",
        bases=("fy", "quarter", "ytd"),
    ),
    "margem_liquida_controladora": MetricSpec(
        metric_id="margem_liquida_controladora",
        nome="Margem líquida atribuível à controladora",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="lucro_liquido_controladora / receita_liquida",
        direction="contextual",
        strategy="Calculada como lucro líquido atribuível à controladora dividido por receita líquida.",
        bases=("fy", "quarter", "ytd"),
    ),
    "giro_ativo": MetricSpec(
        metric_id="giro_ativo",
        nome="Giro do ativo",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="receita_liquida / ativo_total_medio",
        direction="contextual",
        strategy="Calculado como receita líquida dividida pelo ativo total médio da janela.",
        bases=("fy", "quarter", "ytd"),
        limitations=("Requer saldo de abertura para calcular o ativo médio.",),
    ),
    "capex_receita": MetricSpec(
        metric_id="capex_receita",
        nome="CAPEX sobre receita",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="capex / receita_liquida",
        direction="contextual",
        strategy="Calculado como CAPEX dividido por receita líquida; CAPEX é normalizado como desembolso positivo.",
        bases=("fy", "quarter", "ytd"),
    ),
    "margem_caixa_livre": MetricSpec(
        metric_id="margem_caixa_livre",
        nome="Margem de caixa livre",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="caixa_livre / receita_liquida",
        direction="contextual",
        strategy="Calculada como caixa livre dividido por receita líquida.",
        bases=("fy", "quarter", "ytd"),
    ),
    "ebitda": MetricSpec(
        metric_id="ebitda",
        nome="EBITDA",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        formula="ebit + depreciacao_amortizacao",
        direction="higher_is_better",
        strategy="Calculado como EBIT somado à depreciação e amortização no mesmo período.",
        bases=("fy", "quarter", "ytd"),
    ),
    "caixa_livre": MetricSpec(
        metric_id="caixa_livre",
        nome="Caixa livre",
        metric_type="flow",
        unit="BRL",
        period_nature="duration",
        formula="caixa_operacional - capex",
        direction="higher_is_better",
        strategy="Calculado como caixa operacional menos CAPEX.",
        bases=("fy", "quarter", "ytd"),
    ),
    "divida_liquida": MetricSpec(
        metric_id="divida_liquida",
        nome="Dívida líquida",
        metric_type="stock",
        unit="BRL",
        period_nature="instant",
        formula="divida_bruta - caixa_equivalentes",
        direction="lower_is_better",
        strategy="Calculada como dívida bruta menos caixa e equivalentes.",
        bases=("fy", "quarter", "ytd"),
        vertical_denominator_metric_id="ativo_total",
    ),
    "alavancagem": MetricSpec(
        metric_id="alavancagem",
        nome="Alavancagem",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="divida_liquida / ebitda",
        direction="lower_is_better",
        strategy="Calculada como dívida líquida dividida por EBITDA anual.",
        bases=("fy",),
        limitations=("Nesta etapa não é anualizada para trimestres nem convertida em TTM.",),
    ),
    "conversao_lucro_caixa": MetricSpec(
        metric_id="conversao_lucro_caixa",
        nome="Conversão lucro-caixa",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="caixa_operacional / lucro_liquido",
        direction="higher_is_better",
        strategy="Calculada como caixa operacional dividido por lucro líquido anual.",
        bases=("fy",),
        limitations=("Nesta etapa é publicada apenas para períodos anuais.",),
    ),
    "liquidez_corrente": MetricSpec(
        metric_id="liquidez_corrente",
        nome="Liquidez corrente",
        metric_type="ratio",
        unit="ratio",
        period_nature="instant",
        formula="ativo_circulante / passivo_circulante",
        direction="higher_is_better",
        strategy="Calculada pela divisão de ativo circulante por passivo circulante na mesma data.",
        bases=("fy", "quarter", "ytd"),
        limitations=("Retornada como razão decimal canônica com `unit=ratio`.",),
    ),
    "roe": MetricSpec(
        metric_id="roe",
        nome="ROE",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="lucro_liquido / média(patrimonio_liquido_abertura, patrimonio_liquido_encerramento)",
        direction="higher_is_better",
        strategy="Calculado como lucro líquido do período dividido pela média do patrimônio líquido na abertura e no encerramento do período.",
        bases=("fy", "quarter", "ytd"),
    ),
    "roa": MetricSpec(
        metric_id="roa",
        nome="ROA",
        metric_type="ratio",
        unit="ratio",
        period_nature="duration",
        formula="lucro_liquido / média(ativo_total_abertura, ativo_total_encerramento)",
        direction="higher_is_better",
        strategy="Calculado como lucro líquido do período dividido pela média do ativo total na abertura e no encerramento do período.",
        bases=("fy", "quarter", "ytd"),
    ),
}

_LPA_PREFIXES = {"basico": "3.99.01", "diluido": "3.99.02"}
_LPA_METRICS = {
    f"lpa_{kind}_{share_class.lower()}": (kind, share_class, prefix)
    for kind, prefix in _LPA_PREFIXES.items()
    for share_class in ("ON", "PN", "PNA", "PNB", "PNC", "PND", "PNE")
}
METRIC_SPECS.update({
    metric_id: MetricSpec(
        metric_id=metric_id,
        nome=f"LPA {'básico' if kind == 'basico' else 'diluído'} ({share_class})",
        metric_type="flow",
        unit="BRL/ação",
        period_nature="duration",
        candidate_accounts=(prefix,),
        direction="contextual",
        strategy=f"Seleciona uma conta filha de {prefix} que declare a classe {share_class} na DRE do período e usa o decimal original da CVM.",
        bases=("fy", "quarter", "ytd"),
        limitations=("Requer divulgação da modalidade e do recorte exatos. A escala da DRE e as diferenças entre acumulados não se aplicam.",),
    )
    for metric_id, (kind, share_class, prefix) in _LPA_METRICS.items()
})
METRIC_SPECS["vpa"] = MetricSpec(
    metric_id="vpa",
    nome="Valor patrimonial por ação (agregado)",
    metric_type="stock",
    unit="BRL/ação",
    period_nature="instant",
    candidate_accounts=("2.03", "2.03.09"),
    formula="patrimonio_liquido_atribuivel / (acoes_integralizadas - acoes_tesouraria)",
    direction="contextual",
    strategy="Usa PL da controladora e ações em circulação do mesmo formulário, data e versão. No consolidado, deduz a participação não controladora.",
    bases=("fy", "quarter", "ytd"),
    limitations=("Resultado agregado. Requer todos os insumos e uma quantidade positiva de ações em circulação.",),
)

METRIC_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "margem_liquida": ("lucro_liquido", "receita_liquida"),
    "margem_bruta": ("lucro_bruto", "receita_liquida"),
    "margem_ebit": ("ebit", "receita_liquida"),
    "margem_ebitda": ("ebitda", "receita_liquida"),
    "margem_liquida_controladora": ("lucro_liquido_controladora", "receita_liquida"),
    "giro_ativo": ("receita_liquida", "ativo_total"),
    "capex_receita": ("capex", "receita_liquida"),
    "margem_caixa_livre": ("caixa_livre", "receita_liquida"),
    "ebitda": ("ebit", "depreciacao_amortizacao"),
    "caixa_livre": ("caixa_operacional", "capex"),
    "divida_liquida": ("divida_bruta", "caixa_equivalentes"),
    "alavancagem": ("divida_liquida", "ebitda"),
    "conversao_lucro_caixa": ("caixa_operacional", "lucro_liquido"),
    "liquidez_corrente": ("ativo_circulante", "passivo_circulante"),
    "roe": ("lucro_liquido", "patrimonio_liquido"),
    "roa": ("lucro_liquido", "ativo_total"),
}

FUNDAMENTALISTA_SUMMARY_METRICS = [
    "receita_liquida", "lucro_bruto", "ebit", "ebitda", "lucro_liquido",
    "lucro_liquido_controladora", "lucro_liquido_nao_controladores",
    "margem_bruta", "margem_ebit", "margem_ebitda", "margem_liquida",
    "margem_liquida_controladora", "roe", "roa", "giro_ativo",
    "caixa_operacional", "capex", "caixa_livre", "capex_receita", "margem_caixa_livre",
    "caixa_equivalentes", "divida_bruta", "divida_liquida", "alavancagem", "conversao_lucro_caixa", "liquidez_corrente",
    "ativo_total", "patrimonio_liquido", "vpa", *_LPA_METRICS,
]


_ACCOUNT_LABELS: dict[str, str] = {
    "1": "Ativo total",
    "1.01": "Ativo circulante",
    "1.01.01": "Caixa e equivalentes de caixa",
    "2": "Passivo total",
    "2.01": "Passivo circulante",
    "2.01.04": "Empréstimos e financiamentos de curto prazo",
    "2.02.01": "Empréstimos e financiamentos de longo prazo",
    "2.03": "Patrimônio líquido",
    "3.01": "Receita líquida",
    "3.03": "Lucro bruto",
    "3.05": "EBIT",
    "3.09": "Lucro líquido",
    "3.11": "Lucro líquido",
    "6.01": "Caixa gerado nas operações",
    "6.01.01": "Caixa gerado nas operações",
    "6.01.01.02": "Depreciação e amortização",
    "6.01.01.03": "Depreciação e amortização",
    "6.01.01.04": "Depreciação e amortização",
    "6.02": "Fluxo de investimentos",
    "6.02.01": "CAPEX",
    "6.02.02": "CAPEX",
}
_STATEMENT_LABELS: dict[str, str] = {
    "demonstracao_resultado": "Demonstração do resultado",
    "demonstracao_fluxo_caixa": "Demonstração do fluxo de caixa",
    "balanco_patrimonial_ativo": "Balanço patrimonial - ativo",
    "balanco_patrimonial_passivo": "Balanço patrimonial - passivo",
    "composicao_capital": "Composição do capital",
}
_RESTATEMENT_FOCUS_ACCOUNTS = {
    "1.01.01",
    "2.01.04",
    "2.02.01",
    "3.01",
    "3.05",
    "3.11",
    "6.01.01",
    "6.02.01",
}


def _account_label(account_code: str | None) -> str | None:
    if not account_code:
        return None
    return _ACCOUNT_LABELS.get(account_code, f"Conta CVM {account_code}")


def _statement_label(statement_type: str | None) -> str | None:
    if not statement_type:
        return None
    return _STATEMENT_LABELS.get(statement_type, statement_type.replace("_", " ").title())


def _statement_unit(statement_type: str | None) -> AnaliseUnit | None:
    if statement_type == "composicao_capital":
        return "shares"
    if statement_type:
        return "BRL"
    return None


def _make_fundamentalista_evidence_id(
    companhia: Companhia,
    ev_type: str,
    scope: AnaliseEscopo,
    as_of: date | None,
    base_periodo: AnaliseBasePeriodo,
    *parts: str,
) -> str:
    as_of_part = as_of.isoformat() if as_of else "none"
    detail_part = "::".join(parts)
    return f"ev::{companhia.codigo_cvm}::{ev_type}::{scope}::{as_of_part}::{base_periodo}::{detail_part}"


def _expand_metric_dependencies(metric_ids: list[str]) -> list[str]:
    expanded: list[str] = []
    seen: set[str] = set()

    def visit(metric_id: str) -> None:
        if metric_id in seen:
            return
        seen.add(metric_id)
        for dependency in METRIC_DEPENDENCIES.get(metric_id, ()):
            visit(dependency)
        expanded.append(metric_id)

    for metric_id in metric_ids:
        visit(metric_id)
    return expanded


def _companhia_resumo(companhia: Companhia) -> AnaliseCompanhiaResumo:
    return AnaliseCompanhiaResumo(
        codigo_cvm=companhia.codigo_cvm or 0,
        cnpj_companhia=companhia.cnpj_companhia,
        denominacao_social=companhia.denominacao_social or "",
        situacao_registro=companhia.situacao_registro,
    )


def _safe_div(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    if denominator == 0:
        return None
    return numerator / denominator


def _stable_event_id(family: str, *parts: object) -> str:
    normalized = "|".join("" if part is None else str(part) for part in parts)
    digest = hashlib.sha256(f"{family}|{normalized}".encode()).hexdigest()[:24]
    return f"{family.lower()}_{digest}"


def _quarter_start(year: int, quarter: int) -> date:
    month = (quarter - 1) * 3 + 1
    return date(year, month, 1)


def _quarter_end(year: int, quarter: int) -> date:
    return date(year, quarter * 3, 31 if quarter in (1, 4) else 30)


def _quarter_from_date(value: date) -> int:
    return (value.month - 1) // 3 + 1


def _period_id_for(periodicidade: AnalisePeriodicidade, base_periodo: AnaliseBasePeriodo, year: int, quarter: int | None) -> str:
    if periodicidade == "annual":
        return f"FY{year}"
    if base_periodo == "ytd":
        assert quarter is not None
        return f"{year}-YTDQ{quarter}"
    assert quarter is not None
    return f"{year}-Q{quarter}"


def _opening_balance_period_id(period_id: str, base_periodo: AnaliseBasePeriodo) -> str | None:
    if period_id.startswith("FY"):
        return _get_opening_period_id(period_id, base_periodo)
    if "-YTDQ" in period_id:
        year_part = period_id.split("-YTDQ", 1)[0]
        return f"FY{int(year_part) - 1}" if year_part.isdigit() else None
    if "-Q" in period_id:
        try:
            year_part, quarter_part = period_id.split("-Q", 1)
            year, quarter = int(year_part), int(quarter_part)
        except ValueError:
            return None
        return f"{year}-Q{quarter - 1}" if quarter > 1 else f"{year - 1}-Q4"
    return None


def _document_known_on_or_before(as_of: date) -> ColumnElement[bool]:
    return or_(
        and_(DocumentoFinanceiro.data_recebimento.is_not(None), DocumentoFinanceiro.data_recebimento <= as_of),
        and_(DocumentoFinanceiro.data_recebimento.is_(None), DocumentoFinanceiro.data_referencia <= as_of),
    )


def _row_current_exercise(row: DemonstracaoFinanceira) -> bool:
    return row.ordem_exercicio == "ÚLTIMO"


def _row_matches_scope(row: DemonstracaoFinanceira, scope: AnaliseEscopo) -> bool:
    return DB_SCOPE_TO_API.get(row.escopo_demonstracao) == scope


def _lpa_kind(row: DemonstracaoFinanceira) -> str | None:
    if row.tipo_demonstracao != "demonstracao_resultado" or not row.codigo_conta:
        return None
    prefix, _, _ = row.codigo_conta.rpartition(".")
    return next((kind for kind, root in _LPA_PREFIXES.items() if root == prefix), None)


def _row_value(row: DemonstracaoFinanceira) -> Decimal | None:
    if row.valor_conta is None or _lpa_kind(row) is not None:
        return row.valor_conta
    return valor_conta_ajustado(row.valor_conta, row.escala_moeda)


def _provenance_for(
    row: DemonstracaoFinanceira, doc: DocumentoFinanceiro, form: AnaliseForm | None = None, *, per_share: bool = False,
) -> AnaliseProvenienciaItem:
    return AnaliseProvenienciaItem(
        source="CVM",
        dataset="demonstracoes_financeiras",
        form=form or row.tipo_formulario,  # type: ignore[arg-type]
        document_id=doc.id_documento,
        row_id=str(row.id),
        version=row.versao,
        account_code=row.codigo_conta,
        statement_type=row.tipo_demonstracao,
        order=row.ordem_exercicio,
        start_date=row.data_inicio_exercicio,
        end_date=row.data_fim_exercicio or row.data_referencia,
        filed_at=doc.data_recebimento,
        link_download=doc.link_documento,
        account_label=row.descricao_conta if per_share else None,
        source_file=row.arquivo_origem if per_share else None,
        source_line=row.linha_origem if per_share else None,
    )


def _resolved_from_row(
    *,
    metric_id: str,
    spec: MetricSpec,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    row: DemonstracaoFinanceira,
    doc: DocumentoFinanceiro,
    scope: AnaliseEscopo,
    value_source: AnaliseValueSource = "reported",
    provenance: list[AnaliseProvenienciaItem] | None = None,
    form: AnaliseForm | None = None,
    value: Decimal | None = None,
) -> ResolvedFact | None:
    final_value = value if value is not None else _row_value(row)
    if final_value is None:
        return None
    quarter = None if periodicidade == "annual" else _quarter_from_date(row.data_referencia)
    period_id = _period_id_for(periodicidade, base_periodo, row.data_referencia.year, quarter)
    return ResolvedFact(
        metric_id=metric_id,
        period_id=period_id,
        fiscal_year=row.data_referencia.year,
        quarter=quarter,
        period_nature=spec.period_nature,
        period_basis=base_periodo,
        start_date=row.data_inicio_exercicio if spec.period_nature == "duration" else None,
        end_date=row.data_fim_exercicio or row.data_referencia,
        value=final_value,
        unit=spec.unit,
        scope=scope,
        form=form or row.tipo_formulario,  # type: ignore[arg-type]
        version=row.versao,
        restated=row.versao > 1,
        value_source=value_source,
        comparables=AnaliseComparables(
            yoy_period_id=_period_id_for(periodicidade, base_periodo, row.data_referencia.year - 1, quarter),
            qoq_period_id=(
                None
                if periodicidade == "annual" or base_periodo == "ytd"
                else _period_id_for(
                    "quarterly",
                    "quarter",
                    row.data_referencia.year if quarter and quarter > 1 else row.data_referencia.year - 1,
                    (quarter - 1) if quarter and quarter > 1 else 4,
                )
            ),
        ),
        provenance=provenance or [_provenance_for(row, doc, form=form)],
    )


def _latest_document_subquery(cnpj: str, as_of: date | None) -> Any:
    stmt = (
        select(
            DocumentoFinanceiro.cnpj_companhia,
            DocumentoFinanceiro.tipo_formulario,
            DocumentoFinanceiro.data_referencia,
            func.max(DocumentoFinanceiro.versao).label("max_versao"),
        )
        .where(DocumentoFinanceiro.cnpj_companhia == cnpj)
    )
    if as_of is not None:
        stmt = stmt.where(_document_known_on_or_before(as_of))
    return stmt.group_by(
        DocumentoFinanceiro.cnpj_companhia,
        DocumentoFinanceiro.tipo_formulario,
        DocumentoFinanceiro.data_referencia,
    ).subquery()


def _load_context(db: Session, companhia: Companhia, scope: AnaliseEscopo, as_of: date | None) -> ContextData:
    cache_key = (companhia.id, companhia.codigo_cvm, scope, as_of)
    found, cached = _analysis_cache_get(db, "context", cache_key)
    if found:
        return cast(ContextData, cached)
    doc_sq = _latest_document_subquery(companhia.cnpj_companhia, as_of)
    rows = [
        (row, doc)
        for row, doc in db.execute(
        select(DemonstracaoFinanceira, DocumentoFinanceiro)
        .join(
            doc_sq,
            and_(
                DemonstracaoFinanceira.cnpj_companhia == doc_sq.c.cnpj_companhia,
                DemonstracaoFinanceira.tipo_formulario == doc_sq.c.tipo_formulario,
                DemonstracaoFinanceira.data_referencia == doc_sq.c.data_referencia,
                DemonstracaoFinanceira.versao == doc_sq.c.max_versao,
            ),
        )
        .join(
            DocumentoFinanceiro,
            and_(
                DocumentoFinanceiro.cnpj_companhia == DemonstracaoFinanceira.cnpj_companhia,
                DocumentoFinanceiro.tipo_formulario == DemonstracaoFinanceira.tipo_formulario,
                DocumentoFinanceiro.data_referencia == DemonstracaoFinanceira.data_referencia,
                DocumentoFinanceiro.versao == DemonstracaoFinanceira.versao,
            ),
        )
        .where(DemonstracaoFinanceira.cnpj_companhia == companhia.cnpj_companhia)
        .where(DemonstracaoFinanceira.escopo_demonstracao == API_SCOPE_TO_DB[scope])
        .where(DemonstracaoFinanceira.valor_conta.is_not(None))
        .order_by(
            DemonstracaoFinanceira.tipo_formulario,
            DemonstracaoFinanceira.data_referencia,
            DemonstracaoFinanceira.tipo_demonstracao,
            DemonstracaoFinanceira.codigo_conta,
        )
        ).all()
    ]

    documents_stmt = select(DocumentoFinanceiro).where(DocumentoFinanceiro.cnpj_companhia == companhia.cnpj_companhia)
    if as_of is not None:
        documents_stmt = documents_stmt.where(_document_known_on_or_before(as_of))
    documents = list(
        db.scalars(
            documents_stmt.order_by(
                DocumentoFinanceiro.tipo_formulario,
                DocumentoFinanceiro.data_referencia,
                DocumentoFinanceiro.versao,
            )
        ).all()
    )
    capital_by_filing = {
        (item.tipo_formulario, item.data_referencia, item.versao): item
        for item in db.scalars(
            select(ComposicaoCapital).join(
                doc_sq,
                and_(
                    ComposicaoCapital.cnpj_companhia == doc_sq.c.cnpj_companhia,
                    ComposicaoCapital.tipo_formulario == doc_sq.c.tipo_formulario,
                    ComposicaoCapital.data_referencia == doc_sq.c.data_referencia,
                    ComposicaoCapital.versao == doc_sq.c.max_versao,
                ),
            ).where(ComposicaoCapital.cnpj_companhia == companhia.cnpj_companhia)
        )
    }

    periodos_disponiveis = _available_periods(rows, scope)
    qualidade = _build_quality(db, companhia, rows, documents, scope, periodos_disponiveis)
    return cast(
        ContextData,
        _analysis_cache_set(
            db,
            "context",
            cache_key,
            ContextData(
                companhia=companhia,
                rows=rows,
                documents=documents,
                qualidade=qualidade,
                periodos_disponiveis=periodos_disponiveis,
                issues=list(qualidade.issues),
                capital_by_filing=capital_by_filing,
            ),
        ),
    )


def _available_periods(rows: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]], scope: AnaliseEscopo) -> list[AnalisePeriodoDisponivel]:
    seen: set[tuple[str, str, date]] = set()
    periodos: list[AnalisePeriodoDisponivel] = []
    annual_by_year: dict[int, tuple[DemonstracaoFinanceira, DocumentoFinanceiro]] = {}
    itr_by_quarter: dict[tuple[int, int], list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]] = defaultdict(list)

    for row, doc in rows:
        if not _row_current_exercise(row):
            continue
        if row.tipo_formulario == "DFP":
            annual_by_year[row.data_referencia.year] = (row, doc)
        elif row.tipo_formulario == "ITR":
            itr_by_quarter[(row.data_referencia.year, _quarter_from_date(row.data_referencia))].append((row, doc))

    for year, (row, _) in sorted(annual_by_year.items()):
        key = ("annual", "fy", row.data_referencia)
        if key not in seen:
            seen.add(key)
            periodos.append(
                AnalisePeriodoDisponivel(
                    period_id=f"FY{year}",
                    fiscal_year=year,
                    quarter=None,
                    periodicidade="annual",
                    base_periodo="fy",
                    period_nature="duration",
                    start_date=date(year, 1, 1),
                    end_date=row.data_fim_exercicio or row.data_referencia,
                    form="DFP",
                    scope=scope,
                    restated=row.versao > 1,
                )
            )
            periodos.append(
                AnalisePeriodoDisponivel(
                    period_id=f"{year}-Q4",
                    fiscal_year=year,
                    quarter=4,
                    periodicidade="quarterly",
                    base_periodo="quarter",
                    period_nature="duration",
                    start_date=date(year, 10, 1),
                    end_date=row.data_fim_exercicio or row.data_referencia,
                    form="DERIVED",
                    scope=scope,
                    restated=row.versao > 1,
                )
            )

    for (year, quarter), bucket in sorted(itr_by_quarter.items()):
        row = bucket[0][0]
        periodos.append(
            AnalisePeriodoDisponivel(
                period_id=f"{year}-Q{quarter}",
                fiscal_year=year,
                quarter=quarter,
                periodicidade="quarterly",
                base_periodo="quarter",
                period_nature="duration",
                start_date=_quarter_start(year, quarter),
                end_date=row.data_referencia,
                form="ITR",
                scope=scope,
                restated=row.versao > 1,
            )
        )
        periodos.append(
            AnalisePeriodoDisponivel(
                period_id=f"{year}-YTDQ{quarter}",
                fiscal_year=year,
                quarter=quarter,
                periodicidade="quarterly",
                base_periodo="ytd",
                period_nature="duration",
                start_date=date(year, 1, 1),
                end_date=row.data_referencia,
                form="ITR",
                scope=scope,
                restated=row.versao > 1,
            )
        )

    periodos.sort(key=lambda item: (item.fiscal_year, item.quarter or 0, item.periodicidade, item.base_periodo))
    return periodos


def _build_quality(
    db: Session,
    companhia: Companhia,
    rows: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]],
    documents: list[DocumentoFinanceiro],
    scope: AnaliseEscopo,
    periodos_disponiveis: list[AnalisePeriodoDisponivel],
) -> AnaliseQualidadeResumo:
    issues: list[AnaliseIssue] = []
    by_doc_period: dict[tuple[str, int, int | None], int] = defaultdict(int)
    itr_quarters_by_year: dict[int, set[int]] = defaultdict(set)

    for row, _ in rows:
        if row.tipo_formulario == "DFP" and row.ordem_exercicio != "ÚLTIMO":
            issues.append(
                AnaliseIssue(
                    code="NON_CURRENT_EXERCISE_PRESENT",
                    severity="warning",
                    message="Foram encontradas linhas comparativas no mesmo documento; a resolução atual usa somente `ordem_exercicio=ÚLTIMO`.",
                    affected_period_ids=[f"FY{row.data_referencia.year}"],
                )
            )
        if row.tipo_formulario == "ITR":
            itr_quarters_by_year[row.data_referencia.year].add(_quarter_from_date(row.data_referencia))
        by_doc_period[(row.tipo_formulario, row.data_referencia.year, _quarter_from_date(row.data_referencia) if row.tipo_formulario == "ITR" else None)] += 1

    for year, quarters in sorted(itr_quarters_by_year.items()):
        expected = {1, 2, 3}
        missing = sorted(expected - quarters)
        if missing:
            issues.append(
                AnaliseIssue(
                    code="MISSING_ITR_QUARTER",
                    severity="warning",
                    message=f"Faltam ITRs para os trimestres {missing} do exercício {year}.",
                    affected_period_ids=[f"{year}-Q{quarter}" for quarter in missing],
                )
            )

    restatements = sum(1 for doc in documents if doc.versao > 1)

    parecer_issue = db.scalar(
        select(func.count(ParecerFinanceiro.id)).where(
            ParecerFinanceiro.cnpj_companhia == companhia.cnpj_companhia,
            or_(
                ParecerFinanceiro.tipo_parecer_declaracao.ilike("%ressalva%"),
                ParecerFinanceiro.texto_parecer_declaracao.ilike("%ressalva%"),
            ),
        )
    ) or 0
    if parecer_issue:
        issues.append(
            AnaliseIssue(
                code="AUDITOR_WITH_QUALIFICATION",
                severity="warning",
                message="Foram encontrados pareceres com menção a ressalva.",
                affected_period_ids=[],
            )
        )

    completude: Literal["complete", "partial", "missing"]
    if periodos_disponiveis:
        completude = "complete" if not any(issue.code == "MISSING_ITR_QUARTER" for issue in issues) else "partial"
    else:
        completude = "missing"

    comparabilidade: Literal["complete", "partial", "missing"]
    if not periodos_disponiveis:
        comparabilidade = "missing"
    elif any(issue.code in {"MISSING_ITR_QUARTER"} for issue in issues):
        comparabilidade = "partial"
    else:
        comparabilidade = "complete"

    consistencia: Literal["complete", "partial", "missing"]
    consistencia = "partial" if restatements or parecer_issue else "complete"

    return AnaliseQualidadeResumo(
        completude=completude,
        comparabilidade=comparabilidade,
        consistencia=consistencia,
        restatements=restatements,
        issues=_dedupe_issues(issues),
        checked_at=datetime.now(UTC),
        ruleset_version=CALCULATION_VERSION,
    )


def _dedupe_issues(issues: list[AnaliseIssue]) -> list[AnaliseIssue]:
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    deduped: list[AnaliseIssue] = []
    for issue in issues:
        key = (issue.code, issue.message, tuple(issue.affected_period_ids))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(issue)
    return deduped


def _dedupe_unavailable(items: list[AnaliseSeriesUnavailable]) -> list[AnaliseSeriesUnavailable]:
    seen: set[tuple[str, str, str]] = set()
    deduped: list[AnaliseSeriesUnavailable] = []
    for item in items:
        key = (item.metric_id, item.period_id, item.reason_code)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _filter_metric_ids(metricas: list[str] | None) -> list[str]:
    if not metricas:
        return list(METRIC_SPECS.keys())
    return [metric_id for metric_id in metricas if metric_id in METRIC_SPECS]


def _index_rows_by_account(rows: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]) -> dict[str, list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]]:
    index: dict[str, list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]] = defaultdict(list)
    for row, doc in rows:
        if row.codigo_conta:
            index[row.codigo_conta].append((row, doc))
    return index


def _pick_annual_row(bucket: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]], year: int) -> tuple[DemonstracaoFinanceira, DocumentoFinanceiro] | None:
    current = [
        item
        for item in bucket
        if item[0].tipo_formulario == "DFP"
        and item[0].data_referencia.year == year
        and _row_current_exercise(item[0])
    ]
    if not current:
        return None
    current.sort(key=lambda item: (item[0].versao, item[1].data_recebimento or item[0].data_referencia), reverse=True)
    return current[0]


def _pick_itr_direct_row(bucket: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]], year: int, quarter: int) -> tuple[DemonstracaoFinanceira, DocumentoFinanceiro] | None:
    start = _quarter_start(year, quarter)
    end = _quarter_end(year, quarter)
    candidates = [
        item
        for item in bucket
        if item[0].tipo_formulario == "ITR"
        and item[0].data_referencia.year == year
        and _quarter_from_date(item[0].data_referencia) == quarter
        and _row_current_exercise(item[0])
        and item[0].data_inicio_exercicio == start
        and (item[0].data_fim_exercicio or item[0].data_referencia) == end
    ]
    candidates.sort(key=lambda item: item[0].versao, reverse=True)
    return candidates[0] if candidates else None


def _pick_itr_ytd_row(bucket: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]], year: int, quarter: int) -> tuple[DemonstracaoFinanceira, DocumentoFinanceiro] | None:
    end = _quarter_end(year, quarter)
    candidates = [
        item
        for item in bucket
        if item[0].tipo_formulario == "ITR"
        and item[0].data_referencia.year == year
        and _quarter_from_date(item[0].data_referencia) == quarter
        and _row_current_exercise(item[0])
        and item[0].data_inicio_exercicio == date(year, 1, 1)
        and (item[0].data_fim_exercicio or item[0].data_referencia) == end
    ]
    candidates.sort(key=lambda item: item[0].versao, reverse=True)
    return candidates[0] if candidates else None


def _pick_stock_quarter_row(bucket: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]], year: int, quarter: int) -> tuple[DemonstracaoFinanceira, DocumentoFinanceiro] | None:
    end = _quarter_end(year, quarter)
    form = "DFP" if quarter == 4 else "ITR"
    candidates = [
        item
        for item in bucket
        if item[0].tipo_formulario == form
        and item[0].data_referencia.year == year
        and (item[0].data_fim_exercicio or item[0].data_referencia) == end
        and _row_current_exercise(item[0])
    ]
    candidates.sort(key=lambda item: item[0].versao, reverse=True)
    return candidates[0] if candidates else None


def _pick_rows_by_prefix(
    rows_by_account: dict[str, list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]],
    prefixes: tuple[str, ...],
) -> list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]:
    matches: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]] = []
    for account_code, bucket in rows_by_account.items():
        if any(account_code == prefix or account_code.startswith(f"{prefix}.") for prefix in prefixes):
            matches.extend(bucket)
    return matches


def _pick_account_rows_for_period(
    bucket: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]],
    spec: MetricSpec,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    year: int,
    quarter: int | None,
) -> list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]:
    picked_rows: list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]] = []
    account_codes: set[str] = set()
    for row, doc in bucket:
        if row.codigo_conta in account_codes:
            continue
        chosen: tuple[DemonstracaoFinanceira, DocumentoFinanceiro] | None = None
        if periodicidade == "annual":
            chosen = _pick_annual_row([(row, doc)], year)
        else:
            assert quarter is not None
            if spec.metric_type == "stock":
                chosen = _pick_stock_quarter_row([(row, doc)], year, quarter)
            elif base_periodo == "ytd":
                chosen = _pick_itr_ytd_row([(row, doc)], year, quarter)
                if chosen is None and quarter == 4:
                    chosen = _pick_annual_row([(row, doc)], year)
            else:
                chosen = _pick_itr_direct_row([(row, doc)], year, quarter)
                if chosen is None and quarter == 1:
                    chosen = _pick_itr_ytd_row([(row, doc)], year, quarter)
                elif chosen is None and quarter in (2, 3):
                    continue
                elif chosen is None and quarter == 4:
                    continue
        if chosen is not None and chosen[0].codigo_conta:
            account_codes.add(chosen[0].codigo_conta)
            picked_rows.append(chosen)
    return picked_rows


def _resolve_aggregated_metric_for_period(
    rows_by_account: dict[str, list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]],
    spec: MetricSpec,
    scope: AnaliseEscopo,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    year: int,
    quarter: int | None,
    *,
    absolute_result: bool = False,
) -> ResolvedFact | None:
    bucket = _pick_rows_by_prefix(rows_by_account, spec.candidate_accounts)
    if not bucket:
        return None
    if periodicidade == "quarterly" and base_periodo == "quarter" and quarter in (2, 3, 4):
        return None
    picked_rows = _pick_account_rows_for_period(bucket, spec, periodicidade, base_periodo, year, quarter)
    if not picked_rows:
        return None
    values: list[Decimal] = []
    provenance: list[AnaliseProvenienciaItem] = []
    for row, doc in picked_rows:
        row_value = _row_value(row)
        if row_value is None:
            continue
        values.append(abs(row_value) if absolute_result else row_value)
        provenance.append(_provenance_for(row, doc))
    if not values:
        return None
    row, doc = picked_rows[0]
    return _resolved_from_row(
        metric_id=spec.metric_id,
        spec=spec,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        row=row,
        doc=doc,
        scope=scope,
        value=sum(values, Decimal("0")),
        provenance=provenance,
        form=row.tipo_formulario,  # type: ignore[arg-type]
    )


def _resolve_base_metric_for_period(
    rows_by_account: dict[str, list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]],
    spec: MetricSpec,
    scope: AnaliseEscopo,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    year: int,
    quarter: int | None,
) -> ResolvedFact | None:
    for account_code in spec.candidate_accounts:
        bucket = rows_by_account.get(account_code, [])
        if periodicidade == "annual":
            picked = _pick_annual_row(bucket, year)
            if picked:
                row, doc = picked
                return _resolved_from_row(
                    metric_id=spec.metric_id,
                    spec=spec,
                    periodicidade="annual",
                    base_periodo="fy",
                    row=row,
                    doc=doc,
                    scope=scope,
                )
            continue

        assert quarter is not None
        if spec.metric_type == "stock":
            picked = _pick_stock_quarter_row(bucket, year, quarter)
            if picked:
                row, doc = picked
                return _resolved_from_row(
                    metric_id=spec.metric_id,
                    spec=spec,
                    periodicidade="quarterly",
                    base_periodo=base_periodo,
                    row=row,
                    doc=doc,
                    scope=scope,
                )
            continue

        if base_periodo == "ytd":
            picked = _pick_itr_ytd_row(bucket, year, quarter)
            if picked:
                row, doc = picked
                return _resolved_from_row(
                    metric_id=spec.metric_id,
                    spec=spec,
                    periodicidade="quarterly",
                    base_periodo="ytd",
                    row=row,
                    doc=doc,
                    scope=scope,
                )
            if quarter == 4:
                picked = _pick_annual_row(bucket, year)
                if picked:
                    row, doc = picked
                    return _resolved_from_row(
                        metric_id=spec.metric_id,
                        spec=spec,
                        periodicidade="quarterly",
                        base_periodo="ytd",
                        row=row,
                        doc=doc,
                        scope=scope,
                        form="DFP",
                    )
            continue

        direct = _pick_itr_direct_row(bucket, year, quarter)
        if direct:
            row, doc = direct
            return _resolved_from_row(
                metric_id=spec.metric_id,
                spec=spec,
                periodicidade="quarterly",
                base_periodo="quarter",
                row=row,
                doc=doc,
                scope=scope,
            )

        if quarter == 1:
            ytd = _pick_itr_ytd_row(bucket, year, quarter)
            if ytd:
                row, doc = ytd
                return _resolved_from_row(
                    metric_id=spec.metric_id,
                    spec=spec,
                    periodicidade="quarterly",
                    base_periodo="quarter",
                    row=row,
                    doc=doc,
                    scope=scope,
                )
            continue

        if quarter in (2, 3):
            current_ytd = _pick_itr_ytd_row(bucket, year, quarter)
            previous_ytd = _pick_itr_ytd_row(bucket, year, quarter - 1)
            if current_ytd and previous_ytd:
                row_curr, doc_curr = current_ytd
                row_prev, doc_prev = previous_ytd
                value_curr = _row_value(row_curr)
                value_prev = _row_value(row_prev)
                if value_curr is not None and value_prev is not None:
                    return _resolved_from_row(
                        metric_id=spec.metric_id,
                        spec=spec,
                        periodicidade="quarterly",
                        base_periodo="quarter",
                        row=row_curr,
                        doc=doc_curr,
                        scope=scope,
                        value_source="derived_from_ytd_delta",
                        provenance=[_provenance_for(row_curr, doc_curr), _provenance_for(row_prev, doc_prev)],
                        form="DERIVED",
                        value=value_curr - value_prev,
                    )
            continue

        if quarter == 4:
            annual = _pick_annual_row(bucket, year)
            q3_ytd = _pick_itr_ytd_row(bucket, year, 3)
            if annual and q3_ytd:
                row_annual, doc_annual = annual
                row_q3, doc_q3 = q3_ytd
                annual_value = _row_value(row_annual)
                q3_value = _row_value(row_q3)
                if annual_value is not None and q3_value is not None:
                    return _resolved_from_row(
                        metric_id=spec.metric_id,
                        spec=spec,
                        periodicidade="quarterly",
                        base_periodo="quarter",
                        row=row_annual,
                        doc=doc_annual,
                        scope=scope,
                        value_source="derived_from_dfp_minus_ytd",
                        provenance=[_provenance_for(row_annual, doc_annual, form="DFP"), _provenance_for(row_q3, doc_q3, form="ITR")],
                        form="DERIVED",
                        value=annual_value - q3_value,
                    )
    return None


def _candidate_periods(
    context: ContextData,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    horizonte_anos: int | None = None,
) -> list[tuple[int, int | None]]:
    periods = []
    for item in context.periodos_disponiveis:
        if item.periodicidade != periodicidade:
            continue
        if item.base_periodo != base_periodo:
            continue
        periods.append((item.fiscal_year, item.quarter))
    deduped = sorted(set(periods))
    if periodicidade == "annual" and base_periodo == "fy" and horizonte_anos is not None and horizonte_anos > 0:
        deduped = deduped[-horizonte_anos:]
    return deduped


type PerShareRows = dict[tuple[str, date, str], list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]]


def _index_per_share_rows(context: ContextData) -> PerShareRows:
    indexed: PerShareRows = defaultdict(list)
    for row, doc in context.rows:
        if not _row_current_exercise(row) or row.codigo_conta is None:
            continue
        account = row.codigo_conta
        if row.tipo_demonstracao == "demonstracao_resultado":
            kind = _lpa_kind(row)
            if kind is None:
                continue
            share_class = "".join((row.descricao_conta or "").lower().split())
            account = f"lpa_{kind}_{share_class}"
            if account not in _LPA_METRICS:
                continue
        elif row.tipo_demonstracao != "balanco_patrimonial_passivo" or account not in {"2.03", "2.03.09"}:
            continue
        indexed[(row.tipo_formulario, row.data_referencia, account)].append((row, doc))
    return indexed


def _resolve_per_share(
    context: ContextData,
    indexed: PerShareRows,
    annual_references: dict[int, date],
    metric_id: str,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    year: int,
    quarter: int | None,
) -> ResolvedFact | AnaliseSeriesUnavailable:
    period_id = _period_id_for(periodicidade, base_periodo, year, quarter)

    def unavailable(code: str, message: str, missing: list[str]) -> AnaliseSeriesUnavailable:
        return AnaliseSeriesUnavailable(
            metric_id=metric_id, period_id=period_id, status="unavailable",
            reason_code=code, message=message, missing=missing,
        )

    is_lpa = metric_id in _LPA_METRICS
    annual_filing = quarter is None or (quarter == 4 and (not is_lpa or base_periodo == "ytd"))
    form: AnaliseForm = "DFP" if annual_filing else "ITR"
    reference = annual_references.get(year) if annual_filing else _quarter_end(year, cast(int, quarter))
    if reference is None:
        return unavailable("MISSING_SOURCE_FACT", "Formulário do período indisponível.", [form])

    def candidates(account: str) -> list[tuple[DemonstracaoFinanceira, DocumentoFinanceiro]]:
        return [
            (row, doc) for row, doc in indexed.get((form, reference, account), [])
            if (row.data_fim_exercicio or row.data_referencia) == reference
        ]

    if is_lpa:
        rows = candidates(metric_id)
        if quarter is not None:
            start = _quarter_start(year, quarter) if base_periodo == "quarter" else date(year, 1, 1)
            rows = [(row, doc) for row, doc in rows if row.data_inicio_exercicio == start]
        if not rows:
            return unavailable("MISSING_REPORTED_LPA", "A classe e modalidade não foram localizadas no recorte exato.", [metric_id])
        if any(not _is_brl(row) for row, _ in rows):
            return unavailable("INCOMPATIBLE_CURRENCY", "O LPA divulgado precisa estar em reais por ação.", ["moeda"])
        if len({row.valor_conta for row, _ in rows}) != 1:
            return unavailable("CONFLICTING_REPORTED_LPA", "Há valores distintos de LPA da mesma classe no formulário e recorte.", [])
        rows.sort(key=lambda pair: (pair[0].codigo_conta or "", pair[0].linha_origem or 0, str(pair[0].id)))
        row, doc = rows[0]
        return cast(ResolvedFact, _resolved_from_row(
            metric_id=metric_id, spec=METRIC_SPECS[metric_id], periodicidade=periodicidade, base_periodo=base_periodo,
            row=row, doc=doc, scope=scope,
            provenance=[_provenance_for(item, filing, per_share=True) for item, filing in rows],
        ))

    accounts = ("2.03", "2.03.09") if scope == "consolidated" else ("2.03",)
    balance_rows = [candidates(account) for account in accounts]
    missing = [account for account, rows in zip(accounts, balance_rows, strict=True) if not rows]
    if missing:
        return unavailable("MISSING_FORMULA_COMPONENT", "Faltam contas patrimoniais no balanço do período.", missing)
    if any(len(rows) != 1 for rows in balance_rows):
        return unavailable("AMBIGUOUS_BALANCE", "Há mais de uma linha patrimonial elegível no balanço.", [])
    balance = [rows[0] for rows in balance_rows]
    row, doc = balance[0]
    if any(not _is_brl(item) for item, _ in balance):
        return unavailable("INCOMPATIBLE_CURRENCY", "As contas patrimoniais precisam estar em reais.", ["moeda"])
    capital = context.capital_by_filing.get((form, reference, row.versao))
    if capital is None:
        return unavailable("MISSING_FORMULA_COMPONENT", "Falta composição de capital na mesma versão do balanço.", ["composicao_capital"])
    issued = capital.quantidade_total_acoes_capital_integralizado
    treasury = capital.quantidade_total_acoes_tesouraria
    if issued is None or treasury is None:
        missing = [
            field for field, value in (
                ("quantidade_total_acoes_capital_integralizado", issued),
                ("quantidade_total_acoes_tesouraria", treasury),
            ) if value is None
        ]
        return unavailable("MISSING_FORMULA_COMPONENT", "O formulário não informa todas as quantidades de ações.", missing)
    shares = issued - treasury
    if shares <= 0 or treasury < 0:
        return unavailable("INVALID_SHARES_OUTSTANDING", "As quantidades reportadas não formam um saldo válido de ações em circulação.", [])
    equity = cast(Decimal, _row_value(row))
    if scope == "consolidated":
        equity -= cast(Decimal, _row_value(balance[1][0]))
    provenance = [_provenance_for(item, filing, per_share=True) for item, filing in balance]
    provenance.append(AnaliseProvenienciaItem(
        dataset="composicoes_capital", form=form, document_id=doc.id_documento,
        row_id=str(capital.id), version=capital.versao, statement_type="composicao_capital",
        end_date=capital.data_referencia, filed_at=doc.data_recebimento, link_download=doc.link_documento,
        source_file=capital.arquivo_origem, source_line=capital.linha_origem,
    ))
    return cast(ResolvedFact, _resolved_from_row(
        metric_id=metric_id, spec=METRIC_SPECS[metric_id], periodicidade=periodicidade, base_periodo=base_periodo,
        row=row, doc=doc, scope=scope, value=equity / shares, provenance=provenance, value_source="derived_from_formula",
    ))


def _is_brl(row: DemonstracaoFinanceira) -> bool:
    return (row.moeda or "").strip().upper() in {"REAL", "BRL"}


def _resolve_series_facts(
    context: ContextData,
    metric_ids: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    horizonte_anos: int | None = None,
) -> tuple[list[ResolvedFact], list[AnaliseSeriesUnavailable], list[AnaliseIssue]]:
    requested_metric_ids = list(metric_ids)
    metric_ids = _expand_metric_dependencies(metric_ids)
    rows_by_account = _index_rows_by_account(context.rows)
    needs_per_share = any(metric_id == "vpa" or metric_id in _LPA_METRICS for metric_id in metric_ids)
    per_share_rows = _index_per_share_rows(context) if needs_per_share else {}
    annual_references = {
        doc.data_referencia.year: doc.data_referencia for doc in context.documents if doc.tipo_formulario == "DFP"
    } if needs_per_share else {}
    issues = list(context.issues)
    facts_by_metric_period: dict[tuple[str, str], ResolvedFact] = {}
    unavailable: list[AnaliseSeriesUnavailable] = []

    calculation_horizon = horizonte_anos + 1 if horizonte_anos and periodicidade == "annual" and base_periodo == "fy" else horizonte_anos
    calculation_periods = _candidate_periods(context, periodicidade, base_periodo, calculation_horizon)
    visible_period_ids = {
        _period_id_for(periodicidade, base_periodo, year, quarter)
        for year, quarter in _candidate_periods(context, periodicidade, base_periodo, horizonte_anos)
    }
    for year, quarter in calculation_periods:
        for metric_id in metric_ids:
            spec = METRIC_SPECS[metric_id]
            if base_periodo not in spec.bases:
                unavailable.append(
                    AnaliseSeriesUnavailable(
                        metric_id=metric_id,
                        period_id=_period_id_for(periodicidade, base_periodo, year, quarter),
                        status="unavailable",
                        reason_code="METRIC_BASE_NOT_SUPPORTED",
                        message=f"A métrica `{metric_id}` não suporta a base temporal `{base_periodo}`.",
                        missing=[base_periodo],
                    )
                )
                continue

            if metric_id == "vpa" or metric_id in _LPA_METRICS:
                per_share = _resolve_per_share(
                    context, per_share_rows, annual_references, metric_id, periodicidade, base_periodo, scope, year, quarter,
                )
                if isinstance(per_share, AnaliseSeriesUnavailable):
                    unavailable.append(per_share)
                else:
                    facts_by_metric_period[(metric_id, per_share.period_id)] = per_share
                continue

            if spec.formula:
                continue

            if metric_id == "divida_bruta":
                resolved = _resolve_aggregated_metric_for_period(
                    rows_by_account,
                    spec,
                    scope,
                    periodicidade,
                    base_periodo,
                    year,
                    quarter,
                )
                period_id = _period_id_for(periodicidade, base_periodo, year, quarter)
                if resolved is None:
                    unavailable.append(
                        AnaliseSeriesUnavailable(
                            metric_id=metric_id,
                            period_id=period_id,
                            status="unavailable",
                            reason_code="MISSING_SOURCE_FACT",
                            message=f"Não há fato corrente suficiente para resolver `{metric_id}` em `{period_id}`.",
                            missing=list(spec.candidate_accounts),
                        )
                    )
                    continue
                facts_by_metric_period[(metric_id, period_id)] = resolved
                continue

            if metric_id in {"capex", "depreciacao_amortizacao"}:
                resolved = _resolve_aggregated_metric_for_period(
                    rows_by_account,
                    spec,
                    scope,
                    periodicidade,
                    base_periodo,
                    year,
                    quarter,
                    absolute_result=(metric_id == "capex"),
                )
                period_id = _period_id_for(periodicidade, base_periodo, year, quarter)
                if resolved is None:
                    unavailable.append(
                        AnaliseSeriesUnavailable(
                            metric_id=metric_id,
                            period_id=period_id,
                            status="unavailable",
                            reason_code="MISSING_SOURCE_FACT",
                            message=f"Não há fato corrente suficiente para resolver `{metric_id}` em `{period_id}`.",
                            missing=list(spec.candidate_accounts),
                        )
                    )
                    continue
                facts_by_metric_period[(metric_id, period_id)] = resolved
                continue

            resolved = _resolve_base_metric_for_period(rows_by_account, spec, scope, periodicidade, base_periodo, year, quarter)
            period_id = _period_id_for(periodicidade, base_periodo, year, quarter)
            if resolved is None:
                unavailable.append(
                    AnaliseSeriesUnavailable(
                        metric_id=metric_id,
                        period_id=period_id,
                        status="unavailable",
                        reason_code="MISSING_SOURCE_FACT",
                        message=f"Não há fato corrente suficiente para resolver `{metric_id}` em `{period_id}`.",
                        missing=list(spec.candidate_accounts) or [metric_id],
                    )
                )
                continue
            facts_by_metric_period[(metric_id, period_id)] = resolved

    if periodicidade == "quarterly" and base_periodo == "ytd":
        # YTD ROE/ROA and asset turnover use the previous FY closing balance as their opening balance.
        # That stock belongs to a different series profile, so resolve only these two auxiliary facts
        # internally and exclude them from the visible quarterly/YTD response below.
        for year, _quarter in calculation_periods:
            opening_period_id = f"FY{year - 1}"
            for metric_id in ("ativo_total", "patrimonio_liquido"):
                if metric_id not in metric_ids:
                    continue
                opening_fact = _resolve_base_metric_for_period(
                    rows_by_account,
                    METRIC_SPECS[metric_id],
                    scope,
                    "annual",
                    "fy",
                    year - 1,
                    None,
                )
                if opening_fact is not None:
                    facts_by_metric_period[(metric_id, opening_period_id)] = opening_fact

    derived_metric_ids = [metric_id for metric_id in metric_ids if METRIC_SPECS[metric_id].formula]
    for year, quarter in calculation_periods:
        period_id = _period_id_for(periodicidade, base_periodo, year, quarter)
        for metric_id in derived_metric_ids:
            spec = METRIC_SPECS[metric_id]
            if metric_id in {
                "margem_liquida", "margem_bruta", "margem_ebit", "margem_ebitda",
                "margem_liquida_controladora", "capex_receita", "margem_caixa_livre", "giro_ativo",
            }:
                numerator_metric_id = {
                    "margem_liquida": "lucro_liquido",
                    "margem_bruta": "lucro_bruto",
                    "margem_ebit": "ebit",
                    "margem_ebitda": "ebitda",
                    "margem_liquida_controladora": "lucro_liquido_controladora",
                    "capex_receita": "capex",
                    "margem_caixa_livre": "caixa_livre",
                    "giro_ativo": "receita_liquida",
                }[metric_id]
                numerator = facts_by_metric_period.get((numerator_metric_id, period_id))
                denominator_metric_id = "ativo_total" if metric_id == "giro_ativo" else "receita_liquida"
                denominator = facts_by_metric_period.get((denominator_metric_id, period_id))
                components = [numerator, denominator]
                denominator_value = denominator.value if denominator is not None else None
                if metric_id == "giro_ativo":
                    ratio_opening_period_id = _opening_balance_period_id(period_id, base_periodo)
                    opening_assets = facts_by_metric_period.get(("ativo_total", ratio_opening_period_id)) if ratio_opening_period_id else None
                    components.append(opening_assets)
                    denominator_value = (
                        (denominator.value + opening_assets.value) / 2
                        if denominator is not None and opening_assets is not None
                        else None
                    )
                if all(component is not None for component in components) and numerator is not None and denominator_value is not None:
                    value = _safe_div(abs(numerator.value) if metric_id == "capex_receita" else numerator.value, denominator_value)
                    if value is not None:
                        resolved_components = [component for component in components if component is not None]
                        facts_by_metric_period[(metric_id, period_id)] = ResolvedFact(
                            metric_id=metric_id,
                            period_id=period_id,
                            fiscal_year=year,
                            quarter=quarter,
                            period_nature=spec.period_nature,
                            period_basis=base_periodo,
                            start_date=numerator.start_date,
                            end_date=numerator.end_date,
                            value=value,
                            unit=spec.unit,
                            scope=scope,
                            form="DERIVED",
                            version=max((component.version for component in resolved_components if component.version is not None), default=None),
                            restated=any(component.restated for component in resolved_components),
                            value_source="derived_from_formula",
                            comparables=numerator.comparables,
                            provenance=[provenance for component in resolved_components for provenance in component.provenance],
                        )
                        continue
                unavailable.append(AnaliseSeriesUnavailable(
                    metric_id=metric_id,
                    period_id=period_id,
                    status="unavailable",
                    reason_code="MISSING_FORMULA_COMPONENT",
                    message=f"Não foi possível calcular `{metric_id}` porque faltam componentes da fórmula ou o denominador é zero.",
                    missing=[denominator_metric_id, "ativo_total_anterior"] if metric_id == "giro_ativo" else [numerator_metric_id, "receita_liquida"],
                ))
            elif metric_id == "ebitda":
                ebit = facts_by_metric_period.get(("ebit", period_id))
                dep = facts_by_metric_period.get(("depreciacao_amortizacao", period_id))
                if ebit and dep:
                    facts_by_metric_period[(metric_id, period_id)] = ResolvedFact(
                        metric_id=metric_id,
                        period_id=period_id,
                        fiscal_year=year,
                        quarter=quarter,
                        period_nature=spec.period_nature,
                        period_basis=base_periodo,
                        start_date=ebit.start_date,
                        end_date=ebit.end_date,
                        value=ebit.value + dep.value,
                        unit=spec.unit,
                        scope=scope,
                        form="DERIVED",
                        version=max(filter(None, [ebit.version, dep.version]), default=None),
                        restated=ebit.restated or dep.restated,
                        value_source="derived_from_formula",
                        comparables=AnaliseComparables(yoy_period_id=ebit.comparables.yoy_period_id, qoq_period_id=ebit.comparables.qoq_period_id),
                        provenance=[*ebit.provenance, *dep.provenance],
                    )
                    continue
                unavailable.append(
                    AnaliseSeriesUnavailable(metric_id=metric_id, period_id=period_id, status="unavailable", reason_code="MISSING_FORMULA_COMPONENT", message=f"Não foi possível calcular `{metric_id}` porque faltam componentes da fórmula.", missing=["ebit", "depreciacao_amortizacao"])
                )
            elif metric_id == "caixa_livre":
                caixa = facts_by_metric_period.get(("caixa_operacional", period_id))
                capex = facts_by_metric_period.get(("capex", period_id))
                if caixa and capex:
                    facts_by_metric_period[(metric_id, period_id)] = ResolvedFact(
                        metric_id=metric_id,
                        period_id=period_id,
                        fiscal_year=year,
                        quarter=quarter,
                        period_nature=spec.period_nature,
                        period_basis=base_periodo,
                        start_date=caixa.start_date,
                        end_date=caixa.end_date,
                        value=caixa.value - capex.value,
                        unit=spec.unit,
                        scope=scope,
                        form="DERIVED",
                        version=max(filter(None, [caixa.version, capex.version]), default=None),
                        restated=caixa.restated or capex.restated,
                        value_source="derived_from_formula",
                        comparables=AnaliseComparables(yoy_period_id=caixa.comparables.yoy_period_id, qoq_period_id=caixa.comparables.qoq_period_id),
                        provenance=[*caixa.provenance, *capex.provenance],
                    )
                    continue
                unavailable.append(
                    AnaliseSeriesUnavailable(metric_id=metric_id, period_id=period_id, status="unavailable", reason_code="MISSING_FORMULA_COMPONENT", message=f"Não foi possível calcular `{metric_id}` porque faltam componentes da fórmula.", missing=["caixa_operacional", "capex"])
                )
            elif metric_id == "divida_liquida":
                bruta = facts_by_metric_period.get(("divida_bruta", period_id))
                caixa = facts_by_metric_period.get(("caixa_equivalentes", period_id))
                if bruta and caixa:
                    facts_by_metric_period[(metric_id, period_id)] = ResolvedFact(
                        metric_id=metric_id,
                        period_id=period_id,
                        fiscal_year=year,
                        quarter=quarter,
                        period_nature=spec.period_nature,
                        period_basis=base_periodo,
                        start_date=None,
                        end_date=bruta.end_date,
                        value=bruta.value - caixa.value,
                        unit=spec.unit,
                        scope=scope,
                        form="DERIVED",
                        version=max(filter(None, [bruta.version, caixa.version]), default=None),
                        restated=bruta.restated or caixa.restated,
                        value_source="derived_from_formula",
                        comparables=AnaliseComparables(yoy_period_id=bruta.comparables.yoy_period_id, qoq_period_id=bruta.comparables.qoq_period_id),
                        provenance=[*bruta.provenance, *caixa.provenance],
                    )
                    continue
                unavailable.append(
                    AnaliseSeriesUnavailable(metric_id=metric_id, period_id=period_id, status="unavailable", reason_code="MISSING_FORMULA_COMPONENT", message=f"Não foi possível calcular `{metric_id}` porque faltam componentes da fórmula.", missing=["divida_bruta", "caixa_equivalentes"])
                )
            elif metric_id == "alavancagem":
                divida = facts_by_metric_period.get(("divida_liquida", period_id))
                ebitda = facts_by_metric_period.get(("ebitda", period_id))
                if divida and ebitda:
                    ratio = _safe_div(divida.value, ebitda.value)
                    if ratio is not None:
                        facts_by_metric_period[(metric_id, period_id)] = ResolvedFact(
                            metric_id=metric_id,
                            period_id=period_id,
                            fiscal_year=year,
                            quarter=quarter,
                            period_nature=spec.period_nature,
                            period_basis=base_periodo,
                            start_date=None,
                            end_date=divida.end_date,
                            value=ratio,
                            unit=spec.unit,
                            scope=scope,
                            form="DERIVED",
                            version=max(filter(None, [divida.version, ebitda.version]), default=None),
                            restated=divida.restated or ebitda.restated,
                            value_source="derived_from_formula",
                            comparables=AnaliseComparables(yoy_period_id=divida.comparables.yoy_period_id, qoq_period_id=divida.comparables.qoq_period_id),
                            provenance=[*divida.provenance, *ebitda.provenance],
                        )
                        continue
                unavailable.append(
                    AnaliseSeriesUnavailable(metric_id=metric_id, period_id=period_id, status="unavailable", reason_code="MISSING_FORMULA_COMPONENT", message=f"Não foi possível calcular `{metric_id}` porque faltam componentes da fórmula.", missing=["divida_liquida", "ebitda"])
                )
            elif metric_id == "conversao_lucro_caixa":
                caixa = facts_by_metric_period.get(("caixa_operacional", period_id))
                lucro = facts_by_metric_period.get(("lucro_liquido", period_id))
                if caixa and lucro:
                    ratio = _safe_div(caixa.value, lucro.value)
                    if ratio is not None:
                        facts_by_metric_period[(metric_id, period_id)] = ResolvedFact(
                            metric_id=metric_id,
                            period_id=period_id,
                            fiscal_year=year,
                            quarter=quarter,
                            period_nature=spec.period_nature,
                            period_basis=base_periodo,
                            start_date=caixa.start_date,
                            end_date=caixa.end_date,
                            value=ratio,
                            unit=spec.unit,
                            scope=scope,
                            form="DERIVED",
                            version=max(filter(None, [caixa.version, lucro.version]), default=None),
                            restated=caixa.restated or lucro.restated,
                            value_source="derived_from_formula",
                            comparables=AnaliseComparables(yoy_period_id=caixa.comparables.yoy_period_id, qoq_period_id=caixa.comparables.qoq_period_id),
                            provenance=[*caixa.provenance, *lucro.provenance],
                        )
                        continue
                unavailable.append(
                    AnaliseSeriesUnavailable(metric_id=metric_id, period_id=period_id, status="unavailable", reason_code="MISSING_FORMULA_COMPONENT", message=f"Não foi possível calcular `{metric_id}` porque faltam componentes da fórmula.", missing=["caixa_operacional", "lucro_liquido"])
                )
            elif metric_id == "liquidez_corrente":
                ativo = facts_by_metric_period.get(("ativo_circulante", period_id))
                passivo = facts_by_metric_period.get(("passivo_circulante", period_id))
                if ativo and passivo:
                    ratio = _safe_div(ativo.value, passivo.value)
                    if ratio is not None:
                        facts_by_metric_period[(metric_id, period_id)] = ResolvedFact(
                            metric_id=metric_id,
                            period_id=period_id,
                            fiscal_year=year,
                            quarter=quarter,
                            period_nature=spec.period_nature,
                            period_basis=base_periodo,
                            start_date=None,
                            end_date=ativo.end_date,
                            value=ratio,
                            unit=spec.unit,
                            scope=scope,
                            form="DERIVED",
                            version=max(filter(None, [ativo.version, passivo.version]), default=None),
                            restated=ativo.restated or passivo.restated,
                            value_source="derived_from_formula",
                            comparables=AnaliseComparables(
                                yoy_period_id=ativo.comparables.yoy_period_id,
                                qoq_period_id=ativo.comparables.qoq_period_id,
                            ),
                            provenance=[*ativo.provenance, *passivo.provenance],
                        )
                        continue
                unavailable.append(
                    AnaliseSeriesUnavailable(
                        metric_id=metric_id,
                        period_id=period_id,
                        status="unavailable",
                        reason_code="MISSING_FORMULA_COMPONENT",
                        message=f"Não foi possível calcular `{metric_id}` porque faltam componentes da fórmula.",
                        missing=["ativo_circulante", "passivo_circulante"],
                    )
                )
            elif metric_id == "roe":
                lucro = facts_by_metric_period.get(("lucro_liquido", period_id))
                patrimonio = facts_by_metric_period.get(("patrimonio_liquido", period_id))
                opening_id = _opening_balance_period_id(period_id, base_periodo)
                patrimonio_abertura = facts_by_metric_period.get(("patrimonio_liquido", opening_id)) if opening_id else None
                patrimonio_medio = (patrimonio.value + patrimonio_abertura.value) / 2 if patrimonio and patrimonio_abertura else None
                if lucro is not None and patrimonio is not None and patrimonio_abertura is not None and patrimonio_medio is not None:
                    ratio = _safe_div(lucro.value, patrimonio_medio)
                    if ratio is not None:
                        facts_by_metric_period[(metric_id, period_id)] = ResolvedFact(
                            metric_id=metric_id,
                            period_id=period_id,
                            fiscal_year=year,
                            quarter=quarter,
                            period_nature=spec.period_nature,
                            period_basis=base_periodo,
                            start_date=lucro.start_date,
                            end_date=lucro.end_date,
                            value=ratio,
                            unit=spec.unit,
                            scope=scope,
                            form="DERIVED",
                            version=max(filter(None, [lucro.version, patrimonio.version, patrimonio_abertura.version]), default=None),
                            restated=lucro.restated or patrimonio.restated or patrimonio_abertura.restated,
                            value_source="derived_from_formula",
                            comparables=AnaliseComparables(
                                yoy_period_id=lucro.comparables.yoy_period_id,
                                qoq_period_id=lucro.comparables.qoq_period_id,
                            ),
                            provenance=[*lucro.provenance, *patrimonio.provenance, *patrimonio_abertura.provenance],
                        )
                        continue
                unavailable.append(
                    AnaliseSeriesUnavailable(
                        metric_id=metric_id,
                        period_id=period_id,
                        status="unavailable",
                        reason_code="MISSING_FORMULA_COMPONENT",
                        message=f"Não foi possível calcular `{metric_id}` porque faltam componentes da fórmula.",
                        missing=["lucro_liquido", "patrimonio_liquido", "patrimonio_liquido_abertura"],
                    )
                )
            elif metric_id == "roa":
                lucro = facts_by_metric_period.get(("lucro_liquido", period_id))
                ativo = facts_by_metric_period.get(("ativo_total", period_id))
                opening_id = _opening_balance_period_id(period_id, base_periodo)
                ativo_abertura = facts_by_metric_period.get(("ativo_total", opening_id)) if opening_id else None
                ativo_medio = (ativo.value + ativo_abertura.value) / 2 if ativo and ativo_abertura else None
                if lucro is not None and ativo is not None and ativo_abertura is not None and ativo_medio is not None:
                    ratio = _safe_div(lucro.value, ativo_medio)
                    if ratio is not None:
                        facts_by_metric_period[(metric_id, period_id)] = ResolvedFact(
                            metric_id=metric_id,
                            period_id=period_id,
                            fiscal_year=year,
                            quarter=quarter,
                            period_nature=spec.period_nature,
                            period_basis=base_periodo,
                            start_date=lucro.start_date,
                            end_date=lucro.end_date,
                            value=ratio,
                            unit=spec.unit,
                            scope=scope,
                            form="DERIVED",
                            version=max(filter(None, [lucro.version, ativo.version, ativo_abertura.version]), default=None),
                            restated=lucro.restated or ativo.restated or ativo_abertura.restated,
                            value_source="derived_from_formula",
                            comparables=AnaliseComparables(
                                yoy_period_id=lucro.comparables.yoy_period_id,
                                qoq_period_id=lucro.comparables.qoq_period_id,
                            ),
                            provenance=[*lucro.provenance, *ativo.provenance, *ativo_abertura.provenance],
                        )
                        continue
                unavailable.append(
                    AnaliseSeriesUnavailable(
                        metric_id=metric_id,
                        period_id=period_id,
                        status="unavailable",
                        reason_code="MISSING_FORMULA_COMPONENT",
                        message=f"Não foi possível calcular `{metric_id}` porque faltam componentes da fórmula.",
                        missing=["lucro_liquido", "ativo_total", "ativo_total_abertura"],
                    )
                )

    facts = sorted(
        [item for item in facts_by_metric_period.values() if item.metric_id in requested_metric_ids and item.period_id in visible_period_ids],
        key=lambda item: (item.fiscal_year, item.quarter or 0, item.metric_id),
    )
    filtered_unavailable = sorted(
        _dedupe_unavailable([item for item in unavailable if item.metric_id in requested_metric_ids and item.period_id in visible_period_ids]),
        key=lambda item: (_period_id_sort_key(item.period_id), item.metric_id),
    )
    return facts, filtered_unavailable, _dedupe_issues(issues)


def _observation_from_fact(fact: ResolvedFact) -> AnaliseSeriesObservation:
    return AnaliseSeriesObservation(
        metric_id=fact.metric_id,
        period_id=fact.period_id,
        fiscal_year=fact.fiscal_year,
        quarter=fact.quarter,
        period_nature=fact.period_nature,
        period_basis=fact.period_basis,
        start_date=fact.start_date,
        end_date=fact.end_date,
        value=fact.value,
        unit=fact.unit,
        scope=fact.scope,
        form=fact.form,
        version=fact.version,
        restated=fact.restated,
        value_source=fact.value_source,
        comparables=fact.comparables,
        provenance=fact.provenance,
    )


def listar_metricas() -> AnaliseMetricasCatalogoResposta:
    return AnaliseMetricasCatalogoResposta(
        calculation_version=CALCULATION_VERSION,
        metricas=[
            AnaliseMetricaCatalogoItem(
                id=spec.metric_id,
                nome=spec.nome,
                type=spec.metric_type,
                unit=spec.unit,
                formula=spec.formula,
                direction=spec.direction,
                contas_cvm_candidatas=list(spec.candidate_accounts),
                estrategia_resolucao=spec.strategy,
                disponibilidades=list(spec.bases),
                period_nature=spec.period_nature,
                vertical_denominator_metric_id=spec.vertical_denominator_metric_id,
                limitations=list(spec.limitations),
                calculation_version=CALCULATION_VERSION,
            )
            for spec in METRIC_SPECS.values()
        ],
    )


def _links_analise(companhia: Companhia) -> AnaliseLinkSet:
    return AnaliseLinkSet(
        series=f"/analise/companhias/{companhia.codigo_cvm}/series",
        comparacoes=f"/analise/companhias/{companhia.codigo_cvm}/comparacoes",
        qualidade=f"/analise/companhias/{companhia.codigo_cvm}/qualidade",
        sinais=f"/analise/companhias/{companhia.codigo_cvm}/sinais",
        eventos=f"/analise/companhias/{companhia.codigo_cvm}/eventos",
        restatements=f"/analise/companhias/{companhia.codigo_cvm}/restatements",
        governanca=f"/analise/companhias/{companhia.codigo_cvm}/governanca",
        pessoas=f"/analise/companhias/{companhia.codigo_cvm}/pessoas",
        brief=f"/analise/companhias/{companhia.codigo_cvm}/brief",
    )


def _runtime_resolution(as_of: date | None) -> AnaliseResolutionMetadata:
    return AnaliseResolutionMetadata(
        mode="runtime_fallback",
        materialization_execution_id=None,
        materialized_at=None,
        as_of=as_of,
    )


def _canonical_resolution(execucao: AnaliseMaterializacaoExecucao, as_of: date | None) -> AnaliseResolutionMetadata:
    return AnaliseResolutionMetadata(
        mode="canonical",
        materialization_execution_id=str(execucao.id),
        materialized_at=execucao.finished_at,
        as_of=as_of,
    )


def _jsonable_payload(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return json.loads(value.model_dump_json())
    if isinstance(value, list):
        return [_jsonable_payload(item) for item in value]
    if isinstance(value, dict):
        return {key: _jsonable_payload(item) for key, item in value.items()}
    return value


def _payload_fingerprint(value: Any) -> str:
    serialized = json.dumps(_jsonable_payload(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _situacao_registro_ativa(situacao_registro: str | None) -> bool:
    return (situacao_registro or "").strip().upper() == "ATIVO"


def _companhia_tem_registro_ativo(companhia: Companhia) -> bool:
    return _situacao_registro_ativa(companhia.situacao_registro)


def _default_period_id(periodos: list[AnalisePeriodoDisponivel]) -> str:
    annual_periods = [periodo for periodo in periodos if periodo.periodicidade == "annual" and periodo.base_periodo == "fy"]
    return annual_periods[-1].period_id if annual_periods else "FY0"


def _latest_successful_materialization(
    db: Session,
    companhia: Companhia,
    scope: AnaliseEscopo,
) -> AnaliseMaterializacaoExecucao | None:
    cache_key = (companhia.id, companhia.codigo_cvm, scope, CALCULATION_VERSION)
    found, cached = _analysis_cache_get(db, "latest_materialization", cache_key)
    if found:
        return cast(AnaliseMaterializacaoExecucao | None, cached)
    execution = db.scalar(
        select(AnaliseMaterializacaoExecucao)
        .where(
            AnaliseMaterializacaoExecucao.codigo_cvm == companhia.codigo_cvm,
            AnaliseMaterializacaoExecucao.escopo == scope,
            AnaliseMaterializacaoExecucao.calculation_version == CALCULATION_VERSION,
            AnaliseMaterializacaoExecucao.status == "success",
            AnaliseMaterializacaoExecucao.coverage_complete.is_(True),
        )
        .order_by(
            AnaliseMaterializacaoExecucao.finished_at.desc(),
            AnaliseMaterializacaoExecucao.created_at.desc(),
            AnaliseMaterializacaoExecucao.id.desc(),
        )
        .limit(1)
    )
    return cast(
        AnaliseMaterializacaoExecucao | None,
        _analysis_cache_set(db, "latest_materialization", cache_key, execution),
    )


def _context_revision_for_as_of(
    db: Session,
    companhia: Companhia,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> tuple[AnaliseMaterializacaoExecucao, AnaliseContextoRevision] | None:
    cache_key = (companhia.id, companhia.codigo_cvm, scope, CALCULATION_VERSION, as_of)
    found, cached = _analysis_cache_get(db, "context_revision", cache_key)
    if found:
        return cast(tuple[AnaliseMaterializacaoExecucao, AnaliseContextoRevision] | None, cached)
    execucao = _latest_successful_materialization(db, companhia, scope)
    if execucao is None:
        return cast(
            tuple[AnaliseMaterializacaoExecucao, AnaliseContextoRevision] | None,
            _analysis_cache_set(db, "context_revision", cache_key, None),
        )
    stmt = (
        select(AnaliseContextoRevision)
        .where(
            AnaliseContextoRevision.codigo_cvm == companhia.codigo_cvm,
            AnaliseContextoRevision.escopo == scope,
            AnaliseContextoRevision.calculation_version == CALCULATION_VERSION,
        )
    )
    if as_of is None:
        stmt = stmt.where(AnaliseContextoRevision.known_to.is_(None))
    else:
        stmt = stmt.where(
            AnaliseContextoRevision.known_from <= as_of,
            or_(AnaliseContextoRevision.known_to.is_(None), AnaliseContextoRevision.known_to > as_of),
        )
    stmt = stmt.order_by(AnaliseContextoRevision.known_from.desc()).limit(1)
    revision = db.scalar(stmt)
    if revision is None:
        return cast(
            tuple[AnaliseMaterializacaoExecucao, AnaliseContextoRevision] | None,
            _analysis_cache_set(db, "context_revision", cache_key, None),
        )
    return cast(
        tuple[AnaliseMaterializacaoExecucao, AnaliseContextoRevision],
        _analysis_cache_set(db, "context_revision", cache_key, (execucao, revision)),
    )


def _series_from_canonical(
    db: Session,
    companhia: Companhia,
    *,
    metricas: list[str] | None,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
    period_ids: Sequence[str] | None = None,
) -> AnaliseSeriesResposta | None:
    context_pair = _context_revision_for_as_of(db, companhia, scope, as_of)
    if context_pair is None:
        return None
    execucao, context_revision = context_pair
    metric_ids = _filter_metric_ids(metricas)
    stmt = (
        select(AnaliseFatoRevision)
        .where(
            AnaliseFatoRevision.codigo_cvm == companhia.codigo_cvm,
            AnaliseFatoRevision.escopo == scope,
            AnaliseFatoRevision.calculation_version == CALCULATION_VERSION,
            AnaliseFatoRevision.periodicidade == periodicidade,
            AnaliseFatoRevision.base_periodo == base_periodo,
            AnaliseFatoRevision.metric_id.in_(metric_ids),
        )
    )
    if as_of is None:
        stmt = stmt.where(AnaliseFatoRevision.known_to.is_(None))
    else:
        stmt = stmt.where(
            AnaliseFatoRevision.known_from <= as_of,
            or_(AnaliseFatoRevision.known_to.is_(None), AnaliseFatoRevision.known_to > as_of),
        )
    if period_ids is not None:
        stmt = stmt.where(AnaliseFatoRevision.period_id.in_(period_ids))
    revisions = db.scalars(stmt.order_by(AnaliseFatoRevision.fiscal_year, AnaliseFatoRevision.quarter, AnaliseFatoRevision.metric_id)).all()
    if not revisions:
        return None

    observacoes: list[AnaliseSeriesObservation] = []
    indisponibilidades: list[AnaliseSeriesUnavailable] = []
    for revision in revisions:
        if revision.status == "available" and revision.observation_payload is not None:
            observacoes.append(AnaliseSeriesObservation.model_validate(revision.observation_payload))
        elif revision.status == "unavailable" and revision.unavailable_payload is not None:
            indisponibilidades.append(AnaliseSeriesUnavailable.model_validate(revision.unavailable_payload))

    return AnaliseSeriesResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        escopo=scope,
        metricas=metric_ids,
        resolution=_canonical_resolution(execucao, as_of),
        observacoes=observacoes,
        indisponibilidades=indisponibilidades,
        issues=[AnaliseIssue.model_validate(item) for item in context_revision.issues],
    )


def _obter_manifesto_runtime(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
) -> AnaliseManifestoResposta:
    context = _load_context(db, companhia, scope, as_of)
    annual_periods = [periodo for periodo in context.periodos_disponiveis if periodo.periodicidade == "annual" and periodo.base_periodo == "fy"]
    latest_period = annual_periods[-1].period_id if annual_periods else "FY0"
    return AnaliseManifestoResposta(
        companhia=_companhia_resumo(companhia),
        contexto_padrao=AnaliseContextoPadrao(periodo_id=latest_period, periodicidade="annual", escopo=scope),
        periodos_disponiveis=context.periodos_disponiveis,
        periodos_disponiveis_por_metrica=_periodos_disponiveis_por_metrica_runtime(context, scope),
        qualidade=context.qualidade,
        calculation_version=CALCULATION_VERSION,
        resolution=_runtime_resolution(as_of),
        links=_links_analise(companhia),
    )


def obter_manifesto(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
) -> AnaliseManifestoResposta:
    context_pair = _context_revision_for_as_of(db, companhia, scope, as_of)
    if context_pair is None:
        return _obter_manifesto_runtime(db, companhia, scope=scope, as_of=as_of)
    execucao, revision = context_pair
    periodos = [_periodo_disponivel_from_payload(item, scope) for item in revision.periodos_disponiveis]
    revisions_by_period = _fact_revisions_by_period(db, companhia, scope, as_of)
    return AnaliseManifestoResposta(
        companhia=_companhia_resumo(companhia),
        contexto_padrao=AnaliseContextoPadrao(
            periodo_id=revision.default_period_id,
            periodicidade="annual",
            escopo=scope,
        ),
        periodos_disponiveis=periodos,
        periodos_disponiveis_por_metrica=_periodos_disponiveis_por_metrica_from_revisions(revisions_by_period),
        qualidade=AnaliseQualidadeResumo.model_validate(revision.qualidade),
        calculation_version=CALCULATION_VERSION,
        resolution=_canonical_resolution(execucao, as_of),
        links=_links_analise(companhia),
    )


def _obter_series_runtime(
    db: Session,
    companhia: Companhia,
    *,
    metricas: list[str] | None,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
    horizonte_anos: int | None = None,
) -> AnaliseSeriesResposta:
    context = _load_context(db, companhia, scope, as_of)
    metric_ids = _filter_metric_ids(metricas)
    facts, unavailable, issues = _resolve_series_facts(context, metric_ids, periodicidade, base_periodo, scope, horizonte_anos)
    return AnaliseSeriesResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        escopo=scope,
        horizonte_anos=horizonte_anos if periodicidade == "annual" and base_periodo == "fy" else None,
        metricas=metric_ids,
        resolution=_runtime_resolution(as_of),
        observacoes=[_observation_from_fact(fact) for fact in facts],
        indisponibilidades=unavailable,
        issues=issues,
    )


def obter_series(
    db: Session,
    companhia: Companhia,
    *,
    metricas: list[str] | None,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
    horizonte_anos: int | None = None,
) -> AnaliseSeriesResposta:
    canonical = _series_from_canonical(
        db,
        companhia,
        metricas=metricas,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    if canonical is not None:
        if periodicidade == "annual" and base_periodo == "fy" and horizonte_anos is not None and horizonte_anos > 0:
            all_period_ids = {obs.period_id for obs in canonical.observacoes} | {item.period_id for item in canonical.indisponibilidades}
            allowed_period_ids = set(sorted(all_period_ids, key=_period_id_sort_key)[-horizonte_anos:])
            canonical.observacoes = [obs for obs in canonical.observacoes if obs.period_id in allowed_period_ids]
            canonical.indisponibilidades = [item for item in canonical.indisponibilidades if item.period_id in allowed_period_ids]
            canonical.horizonte_anos = horizonte_anos
        return canonical
    return _obter_series_runtime(
        db,
        companhia,
        metricas=metricas,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
        horizonte_anos=horizonte_anos,
    )


def obter_fundamentalista_periodo(
    db: Session,
    companhia: Companhia,
    *,
    fiscal_year: int,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
) -> tuple[AnaliseFundamentalistaPeriodoResposta, str, str] | None:
    period_id = f"FY{fiscal_year}"
    previous_period_id = f"FY{fiscal_year - 1}"
    context_pair = _context_revision_for_as_of(db, companhia, scope, as_of)
    execution = context_pair[0] if context_pair else None
    context_revision = context_pair[1] if context_pair else None

    context: ContextData | None = None
    if context_revision is not None:
        periods = [_periodo_disponivel_from_payload(item, scope) for item in context_revision.periodos_disponiveis]
        available_annual_period_ids = {item.period_id for item in periods if item.periodicidade == "annual"}
        periodo = next((item for item in periods if item.period_id == period_id and item.periodicidade == "annual"), None)
    else:
        context = _load_context(db, companhia, scope, as_of)
        available_annual_period_ids = {item.period_id for item in context.periodos_disponiveis if item.periodicidade == "annual"}
        periodo = next((item for item in context.periodos_disponiveis if item.period_id == period_id and item.periodicidade == "annual"), None)
    if periodo is None:
        return None

    period_ids = {period_id, previous_period_id}
    metric_ids = list(FUNDAMENTALISTA_SUMMARY_METRICS)
    source = "compiled_runtime"
    generation = str(execution.id) if execution is not None else "runtime"
    observations: list[AnaliseSeriesObservation] = []
    unavailable: list[AnaliseSeriesUnavailable] = []
    issues: list[AnaliseIssue] = []

    if context_revision is not None and execution is not None:
        stmt = select(AnaliseFatoRevision).where(
            AnaliseFatoRevision.codigo_cvm == companhia.codigo_cvm,
            AnaliseFatoRevision.escopo == scope,
            AnaliseFatoRevision.calculation_version == CALCULATION_VERSION,
            AnaliseFatoRevision.periodicidade == "annual",
            AnaliseFatoRevision.base_periodo == "fy",
            AnaliseFatoRevision.metric_id.in_(metric_ids),
            AnaliseFatoRevision.period_id.in_(period_ids),
        )
        if as_of is None:
            stmt = stmt.where(AnaliseFatoRevision.known_to.is_(None))
        else:
            stmt = stmt.where(
                AnaliseFatoRevision.known_from <= as_of,
                or_(AnaliseFatoRevision.known_to.is_(None), AnaliseFatoRevision.known_to > as_of),
            )
        revisions = db.scalars(stmt.order_by(AnaliseFatoRevision.fiscal_year, AnaliseFatoRevision.metric_id)).all()
        for revision in revisions:
            if revision.status == "available" and revision.observation_payload is not None:
                observations.append(AnaliseSeriesObservation.model_validate(revision.observation_payload))
            elif revision.status == "unavailable" and revision.unavailable_payload is not None:
                unavailable.append(AnaliseSeriesUnavailable.model_validate(revision.unavailable_payload))
        # An incomplete canonical projection falls back as a whole, preserving a single resolution mode.
        expected_period_ids = {period_id}
        if previous_period_id in available_annual_period_ids:
            expected_period_ids.add(previous_period_id)
        canonical_statuses: set[tuple[str, str]] = {
            (item.metric_id, item.period_id) for item in observations
        }
        canonical_statuses.update((item.metric_id, item.period_id) for item in unavailable)
        projection_complete = all(
            (metric_id, expected_period_id) in canonical_statuses
            for expected_period_id in expected_period_ids
            for metric_id in metric_ids
        )
        if projection_complete:
            source = "canonical_facts"
            issues = [AnaliseIssue.model_validate(item) for item in context_revision.issues]
        else:
            context_pair = None

    if context_pair is None or source == "compiled_runtime":
        context = context or _load_context(db, companhia, scope, as_of)
        facts, runtime_unavailable, runtime_issues = _resolve_series_facts(
            context,
            metric_ids,
            "annual",
            "fy",
            scope,
        )
        observations = [_observation_from_fact(fact) for fact in facts if fact.period_id in period_ids]
        unavailable = [item for item in runtime_unavailable if item.period_id in period_ids]
        issues = runtime_issues
        source = "compiled_runtime"
        generation = "runtime"

    current_observations = [item for item in observations if item.period_id == period_id]
    previous_observations = {item.metric_id: item for item in observations if item.period_id == previous_period_id}
    comparisons: list[AnaliseComparacaoItem] = []
    for current in current_observations:
        spec = METRIC_SPECS[current.metric_id]
        previous = previous_observations.get(current.metric_id)
        comparisons.append(
            _build_comparison_item(current, previous, "YoY", spec)
            if previous is not None
            else _comparison_unavailable(
                current.metric_id,
                period_id,
                "YoY",
                current.unit,
                "percentage_point" if spec.metric_type == "ratio" else "ratio",
                "MISSING_COMPARABLE_PERIOD",
                "O exercício fiscal imediatamente anterior não possui observação comparável.",
            )
        )

    evidence_index: dict[str, CompactEvidenceRef] = {}
    for observation in current_observations:
        evidence_id = _make_fundamentalista_evidence_id(
            companhia,
            "metric",
            scope,
            as_of,
            "fy",
            observation.metric_id,
            observation.period_id,
        )
        evidence_index[evidence_id] = CompactEvidenceRef(
            id=evidence_id,
            type="observation",
            label=f"{METRIC_SPECS[observation.metric_id].nome} ({observation.period_id})",
            period_id=observation.period_id,
        )
    response = AnaliseFundamentalistaPeriodoResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        periodo=periodo,
        escopo=scope,
        as_of=as_of,
        resolution=_canonical_resolution(execution, as_of) if source == "canonical_facts" and execution else _runtime_resolution(as_of),
        metricas=metric_ids,
        observacoes=current_observations,
        indisponibilidades=[item for item in unavailable if item.period_id == period_id],
        comparacoes=comparisons,
        issues=issues,
        evidence_index=evidence_index,
    )
    return response, source, generation


def _current_fact_revisions_stmt(
    companhia: Companhia,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> Any:
    stmt = select(AnaliseFatoRevision).where(
        AnaliseFatoRevision.codigo_cvm == companhia.codigo_cvm,
        AnaliseFatoRevision.escopo == scope,
        AnaliseFatoRevision.calculation_version == CALCULATION_VERSION,
    )
    if as_of is None:
        return stmt.where(AnaliseFatoRevision.known_to.is_(None))
    return stmt.where(
        AnaliseFatoRevision.known_from <= as_of,
        or_(AnaliseFatoRevision.known_to.is_(None), AnaliseFatoRevision.known_to > as_of),
    )


def _fact_revisions_by_period(
    db: Session,
    companhia: Companhia,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> dict[str, list[AnaliseFatoRevision]]:
    cache_key = (companhia.id, companhia.codigo_cvm, scope, CALCULATION_VERSION, as_of)
    found, cached = _analysis_cache_get(db, "facts_by_period", cache_key)
    if found:
        return cast(dict[str, list[AnaliseFatoRevision]], cached)
    revisions = db.scalars(_current_fact_revisions_stmt(companhia, scope, as_of)).all()
    by_period: dict[str, list[AnaliseFatoRevision]] = defaultdict(list)
    for revision in revisions:
        by_period[revision.period_id].append(revision)
    return cast(
        dict[str, list[AnaliseFatoRevision]],
        _analysis_cache_set(db, "facts_by_period", cache_key, by_period),
    )


def _periodo_sort_key(period_id: str, periodos: dict[str, AnalisePeriodoDisponivel]) -> tuple[int, int, str]:
    periodo = periodos.get(period_id)
    if periodo is None:
        return (0, 0, period_id)
    return (periodo.fiscal_year, periodo.quarter or 0, period_id)


def _period_id_sort_key(period_id: str) -> tuple[int, int, str]:
    if period_id.startswith("FY") and period_id[2:].isdigit():
        return (int(period_id[2:]), 0, period_id)
    if "-YTDQ" in period_id:
        year_token, quarter_token = period_id.split("-YTDQ", 1)
        if year_token.isdigit() and quarter_token.isdigit():
            return (int(year_token), int(quarter_token), period_id)
    if "-Q" in period_id:
        year_token, quarter_token = period_id.split("-Q", 1)
        if year_token.isdigit() and quarter_token.isdigit():
            return (int(year_token), int(quarter_token), period_id)
    return (0, 0, period_id)


def _periodo_disponivel_from_payload(payload: dict[str, Any], scope: AnaliseEscopo) -> AnalisePeriodoDisponivel:
    period_id = str(payload.get("period_id") or "")
    fiscal_year = int(payload.get("fiscal_year") or payload.get("ano") or (period_id[:4] if period_id[:4].isdigit() else period_id.replace("FY", "")[:4] or 0))
    quarter = payload.get("quarter")
    if quarter is None and "-Q" in period_id:
        quarter = int(period_id.rsplit("-Q", 1)[1])
    periodicidade = cast(AnalisePeriodicidade, payload.get("periodicidade") or ("annual" if period_id.startswith("FY") else "quarterly"))
    base_periodo = cast(AnaliseBasePeriodo, payload.get("base_periodo") or ("fy" if periodicidade == "annual" else "quarter"))
    return AnalisePeriodoDisponivel(
        period_id=period_id,
        fiscal_year=fiscal_year,
        quarter=quarter,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        period_nature=cast(Any, payload.get("period_nature") or "duration"),
        start_date=payload.get("start_date"),
        end_date=payload.get("end_date") or date(fiscal_year, 12, 31),
        form=cast(AnaliseForm, payload.get("form") or ("DFP" if periodicidade == "annual" else "ITR")),
        scope=cast(AnaliseEscopo, payload.get("scope") or scope),
        restated=bool(payload.get("restated", False)),
    )


def _periodos_disponiveis_por_metrica_from_revisions(
    revisions_by_period: dict[str, list[AnaliseFatoRevision]],
) -> list[AnaliseMetricaDisponibilidade]:
    periodos_by_metric: dict[str, set[str]] = defaultdict(set)
    for period_id, revisions in revisions_by_period.items():
        for revision in revisions:
            if revision.status == "available":
                periodos_by_metric[revision.metric_id].add(period_id)
    return [
        AnaliseMetricaDisponibilidade(metric_id=metric_id, period_ids=sorted(period_ids))
        for metric_id, period_ids in sorted(periodos_by_metric.items())
    ]


def _periodos_disponiveis_por_metrica_runtime(context: ContextData, scope: AnaliseEscopo) -> list[AnaliseMetricaDisponibilidade]:
    periodos_by_metric: dict[str, set[str]] = defaultdict(set)
    metric_ids = list(METRIC_SPECS.keys())
    for periodicidade, base_periodo in (("annual", "fy"), ("quarterly", "quarter"), ("quarterly", "ytd")):
        facts, _, _ = _resolve_series_facts(
            context,
            metric_ids,
            cast(AnalisePeriodicidade, periodicidade),
            cast(AnaliseBasePeriodo, base_periodo),
            scope,
        )
        for fact in facts:
            periodos_by_metric[fact.metric_id].add(fact.period_id)
    return [
        AnaliseMetricaDisponibilidade(metric_id=metric_id, period_ids=sorted(period_ids))
        for metric_id, period_ids in sorted(periodos_by_metric.items())
    ]


def _filtrar_periodos_coverage(
    items: list[AnaliseCoveragePeriodoItem],
    *,
    periodicidade: AnalisePeriodicidade | None,
    base_periodo: AnaliseBasePeriodo | None,
    horizonte_anos: int | None,
) -> list[AnaliseCoveragePeriodoItem]:
    filtered = [
        item
        for item in items
        if (periodicidade is None or item.periodicidade == periodicidade)
        and (base_periodo is None or item.base_periodo == base_periodo)
    ]
    if periodicidade == "annual" and base_periodo == "fy" and horizonte_anos is not None and horizonte_anos > 0:
        return filtered[:horizonte_anos]
    return filtered


def _latest_materializacao_execucao(
    db: Session,
    companhia: Companhia,
    scope: AnaliseEscopo,
) -> AnaliseMaterializacaoExecucao | None:
    return db.scalar(
        select(AnaliseMaterializacaoExecucao)
        .where(
            AnaliseMaterializacaoExecucao.codigo_cvm == companhia.codigo_cvm,
            AnaliseMaterializacaoExecucao.escopo == scope,
            AnaliseMaterializacaoExecucao.calculation_version == CALCULATION_VERSION,
        )
        .order_by(
            AnaliseMaterializacaoExecucao.updated_at.desc().nullslast(),
            AnaliseMaterializacaoExecucao.started_at.desc().nullslast(),
            AnaliseMaterializacaoExecucao.created_at.desc(),
        )
        .limit(1)
    )


def _active_materializacao_item(
    db: Session,
    companhia: Companhia,
    scope: AnaliseEscopo,
) -> AnaliseMaterializacaoCampanhaItem | None:
    return db.scalar(
        select(AnaliseMaterializacaoCampanhaItem)
        .join(
            AnaliseMaterializacaoCampanha,
            AnaliseMaterializacaoCampanha.id == AnaliseMaterializacaoCampanhaItem.campanha_id,
        )
        .where(
            AnaliseMaterializacaoCampanhaItem.codigo_cvm == companhia.codigo_cvm,
            AnaliseMaterializacaoCampanhaItem.escopo == scope,
            AnaliseMaterializacaoCampanhaItem.status.in_(_MATERIALIZACAO_ACTIVE_ITEM_STATUSES),
            AnaliseMaterializacaoCampanha.status.in_(_MATERIALIZACAO_ACTIVE_CAMPAIGN_STATUSES),
        )
        .order_by(
            AnaliseMaterializacaoCampanhaItem.updated_at.desc(),
            AnaliseMaterializacaoCampanhaItem.created_at.desc(),
        )
        .limit(1)
    )


def _materialization_status_for_period(
    *,
    period_id: str,
    latest_execucao: AnaliseMaterializacaoExecucao | None,
    active_item: AnaliseMaterializacaoCampanhaItem | None,
) -> tuple[str | None, str | None]:
    fiscal_year = _year_from_period_id(period_id)
    if active_item is not None:
        if active_item.invalidated_from is None or fiscal_year is None or fiscal_year >= active_item.invalidated_from.year:
            return active_item.status, str(active_item.materializacao_execucao_id) if active_item.materializacao_execucao_id is not None else None
    if latest_execucao is None:
        return None, None
    return latest_execucao.status, str(latest_execucao.id)


def _year_from_period_id(period_id: str) -> int | None:
    if period_id.startswith("FY") and period_id[2:6].isdigit():
        return int(period_id[2:6])
    if len(period_id) >= 4 and period_id[:4].isdigit():
        return int(period_id[:4])
    return None


def obter_coverage(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
    periodicidade: AnalisePeriodicidade | None = None,
    base_periodo: AnaliseBasePeriodo | None = None,
    horizonte_anos: int | None = None,
) -> AnaliseCoverageResposta:
    runtime_context = _load_context(db, companhia, scope, as_of)
    context_pair = _context_revision_for_as_of(db, companhia, scope, as_of)
    execucao: AnaliseMaterializacaoExecucao | None = None
    context_revision: AnaliseContextoRevision | None = None
    if context_pair is not None:
        execucao, context_revision = context_pair

    raw_periods = {periodo.period_id: periodo for periodo in runtime_context.periodos_disponiveis}
    canonical_periods: dict[str, AnalisePeriodoDisponivel] = {}
    if context_revision is not None:
        canonical_periods = {periodo.period_id: periodo for periodo in (_periodo_disponivel_from_payload(item, scope) for item in context_revision.periodos_disponiveis)}
    revisions_by_period = _fact_revisions_by_period(db, companhia, scope, as_of)

    period_lookup = {**canonical_periods, **raw_periods}
    period_ids = sorted(set(raw_periods) | set(canonical_periods) | set(revisions_by_period), key=lambda item: _periodo_sort_key(item, period_lookup), reverse=True)
    items: list[AnaliseCoveragePeriodoItem] = []
    for period_id in period_ids:
        periodo = raw_periods.get(period_id) or canonical_periods.get(period_id)
        if periodo is None:
            revisions = revisions_by_period[period_id]
            first_revision = revisions[0]
            periodo = AnalisePeriodoDisponivel(
                period_id=period_id,
                fiscal_year=first_revision.fiscal_year,
                quarter=first_revision.quarter,
                periodicidade=cast(AnalisePeriodicidade, first_revision.periodicidade),
                base_periodo=cast(AnaliseBasePeriodo, first_revision.base_periodo),
                period_nature="duration",
                start_date=None,
                end_date=first_revision.known_from,
                form="DERIVED",
                scope=scope,
                restated=False,
            )
        revisions = revisions_by_period.get(period_id, [])
        available_metrics = sorted({revision.metric_id for revision in revisions if revision.status == "available"})
        unavailable_metrics = sorted({revision.metric_id for revision in revisions if revision.status == "unavailable"})
        has_canonical_facts = bool(available_metrics or unavailable_metrics)
        items.append(
            AnaliseCoveragePeriodoItem(
                period_id=period_id,
                ano=periodo.fiscal_year,
                periodicidade=periodo.periodicidade,
                base_periodo=periodo.base_periodo,
                escopo=scope,
                form=periodo.form,
                has_raw_data=period_id in raw_periods,
                has_canonical_context=period_id in canonical_periods,
                has_canonical_facts=has_canonical_facts,
                has_materialized_metrics=bool(available_metrics),
                has_series=bool(available_metrics),
                metrics_count=len(available_metrics),
                unavailable_count=len(unavailable_metrics),
                metrics_available=available_metrics,
                metrics_unavailable=unavailable_metrics,
                latest_execution_id=str(execucao.id) if execucao is not None else None,
                materialized_at=execucao.finished_at if execucao is not None else None,
            )
        )

    return AnaliseCoverageResposta(
        companhia=_companhia_resumo(companhia),
        escopo=scope,
        as_of=as_of,
        resolution=_canonical_resolution(execucao, as_of) if execucao is not None else _runtime_resolution(as_of),
        periodos=_filtrar_periodos_coverage(
            items,
            periodicidade=periodicidade,
            base_periodo=base_periodo,
            horizonte_anos=horizonte_anos,
        ),
    )


def _diagnostico_metric_reason(
    *,
    metric_id: str,
    period_id: str,
    coverage_item: AnaliseCoveragePeriodoItem | None,
    unavailable: AnaliseSeriesUnavailable | None,
    scope_mismatch: bool,
    materialization_status: str | None,
    materialization_execution_id: str | None,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
) -> AnaliseSeriesDiagnosticoMetricReason:
    if metric_id not in METRIC_SPECS:
        return _reason(
            metric_id,
            "METRIC_MAPPING_MISSING",
            f"A métrica `{metric_id}` não está registrada no catálogo analítico.",
            "metric_calculation",
            "FIX_METRIC_MAPPING",
            f"Registrar o mapeamento canônico da métrica `{metric_id}` antes de usá-la em gráficos.",
        )
    if scope_mismatch:
        other_scope = "individual" if scope == "consolidated" else "consolidated"
        return _reason(
            metric_id,
            "SCOPE_MISMATCH",
            f"O período `{period_id}` existe no escopo `{other_scope}`, mas não no escopo `{scope}` solicitado.",
            "scope",
            "CHANGE_SCOPE",
            f"Consultar o gráfico com escopo `{other_scope}` ou ingerir/materializar dados para `{scope}`.",
        )
    if coverage_item is None or not coverage_item.has_raw_data:
        return _reason(
            metric_id,
            "RAW_DATA_MISSING",
            f"O período `{period_id}` não possui dado bruto CVM promovido para o escopo `{scope}`.",
            "raw",
            "INGEST_SOURCE",
            f"Ingerir a fonte CVM que contém `{period_id}` antes de materializar a análise.",
        )
    if unavailable is not None and unavailable.reason_code == "METRIC_BASE_NOT_SUPPORTED":
        return _reason(
            metric_id,
            "BASE_PERIOD_MISMATCH",
            f"A métrica `{metric_id}` não suporta a base temporal `{base_periodo}`.",
            "filter",
            "CHANGE_BASE_PERIOD",
            f"Escolher uma base temporal suportada para `{metric_id}` ou outra métrica.",
        )
    if not coverage_item.has_canonical_context:
        remediation: AnaliseDiagnosticoRemediationCode = "WAIT_MATERIALIZATION" if materialization_status in {"pending", "running"} else "RUN_MATERIALIZATION"
        return _reason(
            metric_id,
            "CANONICAL_CONTEXT_MISSING",
            f"O período `{period_id}` tem dado bruto, mas não está listado no contexto canônico atual.",
            "canonical_context",
            remediation,
            f"Executar repair/materialização para codigo_cvm, escopo `{scope}` e period_id `{period_id}`.",
        )
    if materialization_status in {"pending", "queued"}:
        return _reason(
            metric_id,
            "MATERIALIZATION_PENDING",
            f"A materialização para `{period_id}` está pendente.",
            "materialization",
            "WAIT_MATERIALIZATION",
            "Aguardar a campanha de materialização ou reativar a campanha se ela ficar stale.",
        )
    if materialization_status == "running":
        return _reason(
            metric_id,
            "MATERIALIZATION_RUNNING",
            f"A materialização para `{period_id}` está em execução.",
            "materialization",
            "WAIT_MATERIALIZATION",
            f"Aguardar a execução `{materialization_execution_id}` concluir antes de avaliar o gráfico.",
        )
    if materialization_status == "failed":
        return _reason(
            metric_id,
            "MATERIALIZATION_FAILED",
            f"A última materialização relevante para `{period_id}` falhou.",
            "materialization",
            "RUN_MATERIALIZATION",
            f"Executar repair/materialização para codigo_cvm, escopo `{scope}` e period_id `{period_id}`.",
        )
    if not coverage_item.has_canonical_facts:
        return _reason(
            metric_id,
            "CANONICAL_FACTS_MISSING",
            f"O período `{period_id}` tem contexto canônico, mas não possui fatos canônicos materializados.",
            "canonical_fact",
            "RUN_MATERIALIZATION",
            f"Executar repair/materialização para codigo_cvm, escopo `{scope}` e period_id `{period_id}`.",
        )
    if unavailable is not None and unavailable.reason_code == "MISSING_SOURCE_FACT":
        return _reason(
            metric_id,
            "METRIC_INPUT_ACCOUNT_MISSING",
            unavailable.message,
            "metric_calculation",
            "FIX_METRIC_MAPPING",
            f"Revisar o mapeamento da métrica `{metric_id}` ou a disponibilidade das contas {', '.join(unavailable.missing)}.",
        )
    if unavailable is not None:
        return _reason(
            metric_id,
            "METRIC_CALCULATION_UNAVAILABLE",
            unavailable.message,
            "metric_calculation",
            "SELECT_DIFFERENT_METRIC",
            f"Selecionar outra métrica ou revisar os insumos necessários para `{metric_id}`.",
        )
    if coverage_item.has_materialized_metrics and metric_id in coverage_item.metrics_available:
        return _reason(
            metric_id,
            "INSUFFICIENT_SERIES_POINTS",
            f"A métrica `{metric_id}` está materializada para `{period_id}`, mas não entrou na resposta de `/series` com os filtros atuais.",
            "filter",
            "CHANGE_PERIODICITY",
            "Revisar os filtros de `periodicidade`, `base_periodo`, `horizonte_anos` e `as_of`; não é necessário executar repair para este período/métrica.",
        )
    return _reason(
        metric_id,
        "MATERIALIZATION_MISSING",
        f"A métrica `{metric_id}` não foi retornada para `{period_id}` apesar de haver dado bruto candidato.",
        "materialization",
        "RUN_MATERIALIZATION",
        f"Executar repair/materialização para codigo_cvm, escopo `{scope}` e period_id `{period_id}`.",
    )


def _reason(
    metric_id: str,
    reason_code: AnaliseDiagnosticoReasonCode,
    reason_message: str,
    layer: AnaliseDiagnosticoLayer,
    remediation_code: AnaliseDiagnosticoRemediationCode,
    remediation_message: str,
) -> AnaliseSeriesDiagnosticoMetricReason:
    return AnaliseSeriesDiagnosticoMetricReason(
        metric_id=metric_id,
        reason_code=reason_code,
        reason_message=reason_message,
        layer=layer,
        remediation_code=remediation_code,
        remediation_message=remediation_message,
    )


def _unavailable_by_metric(items: list[AnaliseSeriesUnavailable]) -> dict[str, AnaliseSeriesUnavailable]:
    return {item.metric_id: item for item in items}


def obter_series_diagnostico(
    db: Session,
    companhia: Companhia,
    *,
    metricas: list[str] | None,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
    horizonte_anos: int | None = None,
) -> AnaliseSeriesDiagnosticoResposta:
    metric_ids = _filter_metric_ids(metricas)
    runtime_context = _load_context(db, companhia, scope, as_of)
    candidate_tuples = _candidate_periods(runtime_context, periodicidade, base_periodo, horizonte_anos)
    candidate_period_ids = [_period_id_for(periodicidade, base_periodo, year, quarter) for year, quarter in candidate_tuples]
    _, runtime_unavailable, runtime_issues = _resolve_series_facts(runtime_context, metric_ids, periodicidade, base_periodo, scope, horizonte_anos)
    series = obter_series(
        db,
        companhia,
        metricas=metric_ids,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
        horizonte_anos=horizonte_anos,
    )
    returned_by_period: dict[str, set[str]] = defaultdict(set)
    for observation in series.observacoes:
        returned_by_period[observation.period_id].add(observation.metric_id)
    unavailable_by_period: dict[str, list[AnaliseSeriesUnavailable]] = defaultdict(list)
    for item in [*runtime_unavailable, *series.indisponibilidades]:
        unavailable_by_period[item.period_id].append(item)

    other_scope: AnaliseEscopo = "individual" if scope == "consolidated" else "consolidated"
    other_context = _load_context(db, companhia, other_scope, as_of)
    other_period_tuples = _candidate_periods(other_context, periodicidade, base_periodo, horizonte_anos)
    other_periods = {
        _period_id_for(periodicidade, base_periodo, year, quarter): (year, quarter)
        for year, quarter in other_period_tuples
    }
    coverage = obter_coverage(
        db,
        companhia,
        scope=scope,
        as_of=as_of,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        horizonte_anos=horizonte_anos,
    )
    coverage_by_period = {item.period_id: item for item in coverage.periodos}
    latest_execucao = _latest_materializacao_execucao(db, companhia, scope)
    active_item = _active_materializacao_item(db, companhia, scope)

    rejected: list[AnaliseSeriesDiagnosticoPeriodo] = []
    for year, quarter in candidate_tuples:
        period_id = _period_id_for(periodicidade, base_periodo, year, quarter)
        returned_metrics = sorted(returned_by_period.get(period_id, set()))
        rejected_metrics = sorted(set(metric_ids) - set(returned_metrics))
        unavailable = _dedupe_unavailable(unavailable_by_period.get(period_id, []))
        coverage_item = coverage_by_period.get(period_id)
        materialization_mismatch = (
            coverage_item is not None
            and coverage_item.has_raw_data
            and (not coverage_item.has_canonical_context or bool(rejected_metrics))
            and series.resolution.mode == "canonical"
        )
        materialization_status, materialization_execution_id = _materialization_status_for_period(
            period_id=period_id,
            latest_execucao=latest_execucao,
            active_item=active_item,
        )
        unavailable_metric_map = _unavailable_by_metric(unavailable)
        metric_reasons = [
            _diagnostico_metric_reason(
                metric_id=metric_id,
                period_id=period_id,
                coverage_item=coverage_item,
                unavailable=unavailable_metric_map.get(metric_id),
                scope_mismatch=False,
                materialization_status=materialization_status,
                materialization_execution_id=materialization_execution_id,
                periodicidade=periodicidade,
                base_periodo=base_periodo,
                scope=scope,
            )
            for metric_id in rejected_metrics
        ]
        if not rejected_metrics and not unavailable and not materialization_mismatch:
            continue
        rejected.append(
            AnaliseSeriesDiagnosticoPeriodo(
                period_id=period_id,
                ano=year,
                quarter=quarter,
                returned_metrics=returned_metrics,
                rejected_metrics=rejected_metrics,
                unavailable_reasons=unavailable,
                missing_accounts=sorted({missing for item in unavailable for missing in item.missing if missing and missing[0].isdigit()}),
                missing_forms=(
                    []
                    if coverage_item is not None and coverage_item.has_raw_data
                    else ["DFP" if periodicidade == "annual" else "ITR"]
                ),
                scope_mismatch=False,
                materialization_mismatch=materialization_mismatch,
                has_raw_data=coverage_item.has_raw_data if coverage_item is not None else False,
                has_canonical_context=coverage_item.has_canonical_context if coverage_item is not None else False,
                has_canonical_facts=coverage_item.has_canonical_facts if coverage_item is not None else False,
                has_materialized_metrics=coverage_item.has_materialized_metrics if coverage_item is not None else False,
                materialization_status=materialization_status,
                materialization_execution_id=materialization_execution_id,
                latest_execution_id=coverage_item.latest_execution_id if coverage_item is not None else materialization_execution_id,
                metrics_count=coverage_item.metrics_count if coverage_item is not None else 0,
                unavailable_count=coverage_item.unavailable_count if coverage_item is not None else 0,
                metric_reasons=metric_reasons,
            )
        )

    for period_id, (year, quarter) in sorted(other_periods.items()):
        if period_id in candidate_period_ids:
            continue
        materialization_status, materialization_execution_id = _materialization_status_for_period(
            period_id=period_id,
            latest_execucao=latest_execucao,
            active_item=active_item,
        )
        rejected.append(
            AnaliseSeriesDiagnosticoPeriodo(
                period_id=period_id,
                ano=year,
                quarter=quarter,
                returned_metrics=[],
                rejected_metrics=metric_ids,
                unavailable_reasons=[],
                missing_accounts=[],
                missing_forms=[],
                scope_mismatch=True,
                materialization_mismatch=False,
                has_raw_data=False,
                has_canonical_context=False,
                has_canonical_facts=False,
                has_materialized_metrics=False,
                materialization_status=materialization_status,
                materialization_execution_id=materialization_execution_id,
                latest_execution_id=materialization_execution_id,
                metrics_count=0,
                unavailable_count=0,
                metric_reasons=[
                    _diagnostico_metric_reason(
                        metric_id=metric_id,
                        period_id=period_id,
                        coverage_item=None,
                        unavailable=None,
                        scope_mismatch=True,
                        materialization_status=materialization_status,
                        materialization_execution_id=materialization_execution_id,
                        periodicidade=periodicidade,
                        base_periodo=base_periodo,
                        scope=scope,
                    )
                    for metric_id in metric_ids
                ],
            )
        )

    return AnaliseSeriesDiagnosticoResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        escopo=scope,
        horizonte_anos=horizonte_anos if periodicidade == "annual" and base_periodo == "fy" else None,
        resolution=series.resolution,
        requested_metrics=metric_ids,
        candidate_periods=candidate_period_ids,
        returned_periods=sorted(returned_by_period),
        rejected_periods=rejected,
        unavailable_reasons=_dedupe_unavailable([*runtime_unavailable, *series.indisponibilidades]),
        issues=_dedupe_issues([*runtime_issues, *series.issues]),
    )


def _fact_map(series: AnaliseSeriesResposta) -> dict[tuple[str, str], AnaliseSeriesObservation]:
    return {(obs.metric_id, obs.period_id): obs for obs in series.observacoes}


def _comparison_unavailable(
    metric_id: str,
    period_id: str,
    kind: AnaliseComparisonKind,
    metric_unit: AnaliseUnit,
    comparison_unit: AnaliseComparisonUnit | None,
    reason: str,
    note: str,
) -> AnaliseComparacaoItem:
    return AnaliseComparacaoItem(
        metric_id=metric_id,
        period_id=period_id,
        comparison_kind=kind,
        status="unavailable",
        reason_code=reason,
        current_value=None,
        comparable_period_id=None,
        comparable_metric_id=None,
        comparable_value=None,
        absolute_change=None,
        relative_change=None,
        percentage_point_change=None,
        base100_value=None,
        metric_unit=metric_unit,
        comparison_unit=comparison_unit,
        evidence=[AnaliseEvidenceItem(note=note)],
    )


def _build_comparison_item(
    current: AnaliseSeriesObservation,
    comparable: AnaliseSeriesObservation | None,
    kind: AnaliseComparisonKind,
    spec: MetricSpec,
) -> AnaliseComparacaoItem:
    current_value = current.value
    if comparable is None:
        return _comparison_unavailable(
            current.metric_id,
            current.period_id,
            kind,
            current.unit,
            "ratio" if kind in {"YoY", "QoQ", "CAGR", "VERTICAL"} else None,
            "MISSING_COMPARABLE_PERIOD",
            "O período comparável não está disponível na série resolvida.",
        )

    absolute_change = current_value - comparable.value
    relative_change = _safe_div(absolute_change, abs(comparable.value))
    percentage_point_change = None
    if spec.metric_type == "ratio":
        percentage_point_change = absolute_change * Decimal("100")

    return AnaliseComparacaoItem(
        metric_id=current.metric_id,
        period_id=current.period_id,
        comparison_kind=kind,
        status="available",
        reason_code=None,
        current_value=current_value,
        comparable_period_id=comparable.period_id,
        comparable_metric_id=None,
        comparable_value=comparable.value,
        absolute_change=absolute_change,
        relative_change=relative_change,
        percentage_point_change=percentage_point_change,
        base100_value=None,
        metric_unit=current.unit,
        comparison_unit="percentage_point" if spec.metric_type == "ratio" and percentage_point_change is not None else "ratio",
        evidence=[
            AnaliseEvidenceItem(metric_id=current.metric_id, period_id=current.period_id, value=current_value, unit=current.unit, note="Valor atual."),
            AnaliseEvidenceItem(metric_id=comparable.metric_id, period_id=comparable.period_id, value=comparable.value, unit=comparable.unit, note="Valor comparável."),
        ],
    )


def obter_comparacoes(
    db: Session,
    companhia: Companhia,
    *,
    metricas: list[str] | None,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
    horizonte_anos: int | None = None,
    series: AnaliseSeriesResposta | None = None,
) -> AnaliseComparacoesResposta:
    if series is None:
        series = obter_series(
            db,
            companhia,
            metricas=metricas,
            periodicidade=periodicidade,
            base_periodo=base_periodo,
            scope=scope,
            as_of=as_of,
            horizonte_anos=horizonte_anos,
        )
    fact_map = _fact_map(series)
    items: list[AnaliseComparacaoItem] = []

    for obs in series.observacoes:
        spec = METRIC_SPECS[obs.metric_id]
        yoy = fact_map.get((obs.metric_id, obs.comparables.yoy_period_id)) if obs.comparables.yoy_period_id else None
        items.append(_build_comparison_item(obs, yoy, "YoY", spec))

        if periodicidade == "quarterly" and base_periodo == "quarter":
            qoq = fact_map.get((obs.metric_id, obs.comparables.qoq_period_id)) if obs.comparables.qoq_period_id else None
            items.append(_build_comparison_item(obs, qoq, "QoQ", spec))
        elif periodicidade == "quarterly" and base_periodo == "ytd" and spec.metric_type == "flow":
            items.append(
                _comparison_unavailable(
                    obs.metric_id,
                    obs.period_id,
                    "QoQ",
                    obs.unit,
                    None,
                    "QOQ_NOT_SUPPORTED_FOR_YTD_FLOW",
                    "QoQ não é calculado sobre acumulados YTD de métricas de fluxo.",
                )
            )

        denominator_id = spec.vertical_denominator_metric_id
        if denominator_id and denominator_id != obs.metric_id:
            denominator = fact_map.get((denominator_id, obs.period_id))
            if denominator is None:
                items.append(
                    _comparison_unavailable(
                        obs.metric_id,
                        obs.period_id,
                        "VERTICAL",
                        obs.unit,
                        None,
                        "MISSING_VERTICAL_DENOMINATOR",
                        "Faltou a métrica denominadora para análise vertical.",
                    )
                )
            else:
                vertical_value = _safe_div(obs.value, denominator.value)
                if vertical_value is not None:
                    items.append(
                        AnaliseComparacaoItem(
                            metric_id=obs.metric_id,
                            period_id=obs.period_id,
                            comparison_kind="VERTICAL",
                            status="available",
                            reason_code=None,
                            current_value=obs.value,
                            comparable_period_id=obs.period_id,
                            comparable_metric_id=denominator_id,
                            comparable_value=denominator.value,
                            absolute_change=None,
                            relative_change=vertical_value,
                            percentage_point_change=(vertical_value * Decimal("100")) if spec.metric_type == "ratio" else None,
                            base100_value=None,
                            metric_unit=obs.unit,
                            comparison_unit="percentage_point" if spec.metric_type == "ratio" else "ratio",
                            evidence=[
                                AnaliseEvidenceItem(metric_id=obs.metric_id, period_id=obs.period_id, value=obs.value, unit=obs.unit, note="Numerador da análise vertical."),
                                AnaliseEvidenceItem(metric_id=denominator_id, period_id=obs.period_id, value=denominator.value, unit=denominator.unit, note="Denominador da análise vertical."),
                            ],
                        )
                    )

        metric_periods = [candidate for candidate in series.observacoes if candidate.metric_id == obs.metric_id]
        metric_periods.sort(key=lambda candidate: (candidate.fiscal_year, candidate.quarter or 0))
        base_obs = metric_periods[0] if metric_periods else None
        if base_obs is not None:
            index_value = _safe_div(obs.value, base_obs.value)
            if index_value is not None:
                items.append(
                    AnaliseComparacaoItem(
                        metric_id=obs.metric_id,
                        period_id=obs.period_id,
                        comparison_kind="BASE100",
                        status="available",
                        reason_code=None,
                        current_value=obs.value,
                        comparable_period_id=base_obs.period_id,
                        comparable_metric_id=None,
                        comparable_value=base_obs.value,
                        absolute_change=obs.value - base_obs.value,
                        relative_change=_safe_div(obs.value - base_obs.value, abs(base_obs.value)),
                        percentage_point_change=((obs.value - base_obs.value) * Decimal("100")) if spec.metric_type == "ratio" else None,
                        base100_value=index_value * Decimal("100"),
                        metric_unit=obs.unit,
                        comparison_unit="index",
                        evidence=[
                            AnaliseEvidenceItem(metric_id=obs.metric_id, period_id=base_obs.period_id, value=base_obs.value, unit=base_obs.unit, note="Base do índice 100."),
                        ],
                    )
                )

        if periodicidade == "annual":
            annuals = [candidate for candidate in series.observacoes if candidate.metric_id == obs.metric_id and candidate.period_id.startswith("FY")]
            annuals.sort(key=lambda candidate: candidate.fiscal_year)
            oldest = next((candidate for candidate in annuals if candidate.fiscal_year < obs.fiscal_year), None)
            if oldest is None:
                items.append(
                    _comparison_unavailable(
                            obs.metric_id,
                            obs.period_id,
                            "CAGR",
                            obs.unit,
                            None,
                            "INSUFFICIENT_HISTORY_FOR_CAGR",
                            "É necessário pelo menos um período anual anterior para calcular CAGR.",
                        )
                )
            else:
                years = obs.fiscal_year - oldest.fiscal_year
                if years > 0 and oldest.value > 0 and obs.value > 0:
                    cagr = (obs.value / oldest.value) ** (Decimal("1") / Decimal(years)) - Decimal("1")
                    items.append(
                        AnaliseComparacaoItem(
                            metric_id=obs.metric_id,
                            period_id=obs.period_id,
                            comparison_kind="CAGR",
                            status="available",
                            reason_code=None,
                            current_value=obs.value,
                            comparable_period_id=oldest.period_id,
                            comparable_metric_id=None,
                            comparable_value=oldest.value,
                            absolute_change=obs.value - oldest.value,
                            relative_change=cagr,
                            percentage_point_change=cagr * Decimal("100") if spec.metric_type == "ratio" else None,
                            base100_value=None,
                            metric_unit=obs.unit,
                            comparison_unit="percentage_point" if spec.metric_type == "ratio" else "ratio",
                            evidence=[
                                AnaliseEvidenceItem(metric_id=obs.metric_id, period_id=oldest.period_id, value=oldest.value, unit=oldest.unit, note="Período base do CAGR."),
                            ],
                        )
                    )
                else:
                    items.append(
                        _comparison_unavailable(
                            obs.metric_id,
                            obs.period_id,
                            "CAGR",
                            obs.unit,
                            None,
                            "INVALID_VALUES_FOR_CAGR",
                            "CAGR exige valores positivos e histórico anual comparável.",
                        )
                    )

    return AnaliseComparacoesResposta(
        companhia=series.companhia,
        calculation_version=CALCULATION_VERSION,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        escopo=scope,
        horizonte_anos=series.horizonte_anos,
        metricas=series.metricas,
        resolution=series.resolution,
        comparacoes=items,
        issues=series.issues,
    )


def _obter_qualidade_runtime(
    db: Session,
    companhia: Companhia,
    *,
    periodicidade: AnalisePeriodicidade,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
) -> AnaliseQualidadeResposta:
    context = _load_context(db, companhia, scope, as_of)
    return AnaliseQualidadeResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        periodicidade=periodicidade,
        escopo=scope,
        resolution=_runtime_resolution(as_of),
        qualidade=context.qualidade,
    )


def obter_qualidade(
    db: Session,
    companhia: Companhia,
    *,
    periodicidade: AnalisePeriodicidade,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
) -> AnaliseQualidadeResposta:
    context_pair = _context_revision_for_as_of(db, companhia, scope, as_of)
    if context_pair is None:
        return _obter_qualidade_runtime(db, companhia, periodicidade=periodicidade, scope=scope, as_of=as_of)
    execucao, revision = context_pair
    return AnaliseQualidadeResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        periodicidade=periodicidade,
        escopo=scope,
        resolution=_canonical_resolution(execucao, as_of),
        qualidade=AnaliseQualidadeResumo.model_validate(revision.qualidade),
    )


def _series_value(series: AnaliseSeriesResposta, metric_id: str, period_id: str) -> Decimal | None:
    for obs in series.observacoes:
        if obs.metric_id == metric_id and obs.period_id == period_id:
            return obs.value
    return None


def _latest_period_id(series: AnaliseSeriesResposta) -> str | None:
    if not series.observacoes:
        return None
    ordered = sorted(series.observacoes, key=lambda obs: (obs.fiscal_year, obs.quarter or 0))
    return ordered[-1].period_id


def _remuneracao_yoy(db: Session, companhia: Companhia) -> tuple[int | None, Decimal | None]:
    rows = db.execute(
        select(
            FreRemuneracaoTotalOrgao.ano_origem,
            func.sum(FreRemuneracaoTotalOrgao.total_remuneracao_orgao),
        )
        .where(FreRemuneracaoTotalOrgao.cnpj_companhia == companhia.cnpj_companhia)
        .group_by(FreRemuneracaoTotalOrgao.ano_origem)
        .order_by(FreRemuneracaoTotalOrgao.ano_origem)
    ).all()
    if len(rows) < 2:
        return None, None
    current_year, current_total = rows[-1]
    _, previous_total = rows[-2]
    if current_year is None or current_total is None or previous_total in (None, 0):
        return None, None
    assert current_total is not None and previous_total is not None
    return int(current_year), (Decimal(current_total) - Decimal(previous_total)) / abs(Decimal(previous_total))


def obter_sinais(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
    annual_series: AnaliseSeriesResposta | None = None,
    quarterly_series: AnaliseSeriesResposta | None = None,
    restatements_res: AnaliseRestatementsResposta | None = None,
) -> AnaliseSinaisResposta:
    annual = annual_series or obter_series(
        db,
        companhia,
        metricas=["receita_liquida", "lucro_liquido", "caixa_operacional", "margem_liquida", "liquidez_corrente"],
        periodicidade="annual",
        base_periodo="fy",
        scope=scope,
        as_of=as_of,
    )
    quarterly = quarterly_series or obter_series(
        db,
        companhia,
        metricas=["margem_liquida"],
        periodicidade="quarterly",
        base_periodo="quarter",
        scope=scope,
        as_of=as_of,
    )
    restatements = restatements_res or obter_restatements(db, companhia, scope=scope, as_of=as_of)

    signals: list[AnaliseSignal] = []

    latest_quarter_id = _latest_period_id(quarterly)
    if latest_quarter_id:
        current_margin = _series_value(quarterly, "margem_liquida", latest_quarter_id)
        obs = next((item for item in quarterly.observacoes if item.metric_id == "margem_liquida" and item.period_id == latest_quarter_id), None)
        if current_margin is not None and obs and obs.comparables.yoy_period_id:
            prior_margin = _series_value(quarterly, "margem_liquida", obs.comparables.yoy_period_id)
            if prior_margin is not None:
                delta_pp = (current_margin - prior_margin) * Decimal("100")
                if delta_pp <= Decimal("-2"):
                    signals.append(
                        AnaliseSignal(
                            rule_id="FIN_MARGIN_COMPRESSION",
                            rule_version="1.2",
                            severity="watch",
                            period_id=latest_quarter_id,
                            title="Compressão de margem líquida",
                            explanation=f"Redução de {delta_pp} pontos percentuais contra o período comparável.",
                            threshold=Decimal("2"),
                            observed=delta_pp,
                            unit="percentage_point",
                            evidence=[
                                AnaliseEvidenceItem(metric_id="margem_liquida", period_id=latest_quarter_id, value=current_margin, unit="ratio", note="Margem líquida atual."),
                                AnaliseEvidenceItem(metric_id="margem_liquida", period_id=obs.comparables.yoy_period_id, value=prior_margin, unit="ratio", note="Margem líquida comparável."),
                            ],
                        )
                    )

    latest_annual_id = _latest_period_id(annual)
    if latest_annual_id:
        lucro = _series_value(annual, "lucro_liquido", latest_annual_id)
        caixa = _series_value(annual, "caixa_operacional", latest_annual_id)
        if lucro is not None and caixa is not None and lucro > 0 > caixa:
            signals.append(
                AnaliseSignal(
                    rule_id="FIN_PROFIT_CASH_DIVERGENCE",
                    rule_version="1.0",
                    severity="warning",
                    period_id=latest_annual_id,
                    title="Lucro positivo com caixa operacional negativo",
                    explanation="O lucro líquido reportado é positivo enquanto o caixa operacional do período é negativo.",
                    threshold=Decimal("0"),
                    observed=caixa,
                    unit="BRL",
                    evidence=[
                        AnaliseEvidenceItem(metric_id="lucro_liquido", period_id=latest_annual_id, value=lucro, unit="BRL", note="Lucro líquido do período."),
                        AnaliseEvidenceItem(metric_id="caixa_operacional", period_id=latest_annual_id, value=caixa, unit="BRL", note="Caixa operacional do período."),
                    ],
                )
            )
        liquidez = _series_value(annual, "liquidez_corrente", latest_annual_id)
        if liquidez is not None and liquidez < Decimal("1"):
            signals.append(
                AnaliseSignal(
                    rule_id="FIN_LOW_CURRENT_RATIO",
                    rule_version="1.0",
                    severity="warning",
                    period_id=latest_annual_id,
                    title="Liquidez corrente inferior a 1,0",
                    explanation="O ativo circulante é inferior ao passivo circulante no período mais recente.",
                    threshold=Decimal("1"),
                    observed=liquidez,
                    unit="ratio",
                    evidence=[AnaliseEvidenceItem(metric_id="liquidez_corrente", period_id=latest_annual_id, value=liquidez, unit="ratio", note="Liquidez corrente calculada.")],
                )
            )

    if restatements.restatements:
        latest = sorted(restatements.restatements, key=lambda item: (item.restated_at or date.min, item.current_version), reverse=True)[0]
        signals.append(
            AnaliseSignal(
                rule_id="FIN_RESTATEMENT",
                rule_version="1.0",
                severity="watch",
                period_id=latest.period_id,
                title="Reapresentação detectada",
                explanation=f"O formulário {latest.form} do período {latest.period_id} foi reapresentado para a versão {latest.current_version}.",
                threshold=None,
                observed=Decimal(len(latest.changed_accounts)),
                unit="count",
                evidence=[AnaliseEvidenceItem(period_id=latest.period_id, value=Decimal(len(latest.changed_accounts)), unit="count", note="Quantidade de contas alteradas entre versões consecutivas.")],
            )
        )

    year, remun_yoy = _remuneracao_yoy(db, companhia)
    if year and remun_yoy is not None and remun_yoy >= Decimal("0.5"):
        signals.append(
            AnaliseSignal(
                rule_id="REMUNERATION_GROWTH_ABNORMAL",
                rule_version="1.0",
                severity="watch",
                period_id=f"FY{year}",
                title="Crescimento anormal de remuneração",
                explanation="A remuneração agregada dos órgãos cresceu mais de 50% contra o exercício anterior.",
                threshold=Decimal("0.5"),
                observed=remun_yoy,
                unit="ratio",
                evidence=[AnaliseEvidenceItem(period_id=f"FY{year}", value=remun_yoy, unit="ratio", note="Variação anual da remuneração agregada.")],
            )
        )

    return AnaliseSinaisResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        resolution=annual.resolution if annual.resolution.mode == quarterly.resolution.mode else _runtime_resolution(as_of),
        sinais=signals,
        issues=_dedupe_issues([*annual.issues, *quarterly.issues, *restatements.issues]),
    )


def obter_eventos(db: Session, companhia: Companhia, *, as_of: date | None = None) -> AnaliseEventosResposta:
    events: list[AnaliseEvento] = []

    ipe_query = select(IpeDocumento).where(IpeDocumento.cnpj_companhia == companhia.cnpj_companhia)
    if as_of:
        ipe_query = ipe_query.where(func.coalesce(IpeDocumento.data_entrega, IpeDocumento.data_referencia) <= as_of)
    ipe_docs = db.scalars(
        ipe_query.order_by(desc(IpeDocumento.data_entrega)).limit(100)
    ).all()
    for ipe_doc in ipe_docs:
        occurred_at = ipe_doc.data_entrega or ipe_doc.data_referencia
        if occurred_at is None:
            continue
        period_id = None
        if ipe_doc.data_referencia:
            quarter = _quarter_from_date(ipe_doc.data_referencia)
            period_id = f"{ipe_doc.data_referencia.year}-Q{quarter}"
        events.append(
            AnaliseEvento(
                event_id=_stable_event_id("IPE", ipe_doc.id, ipe_doc.id_documento if hasattr(ipe_doc, "id_documento") else None, occurred_at, ipe_doc.assunto, ipe_doc.tipo),
                occurred_at=occurred_at,
                family="IPE",
                event_type=ipe_doc.categoria or ipe_doc.tipo or "Documento IPE",
                severity="warning" if ipe_doc.categoria in {"Fato Relevante", "Aviso aos Acionistas"} else "info",
                title=ipe_doc.assunto or ipe_doc.tipo or "Documento IPE",
                explanation=f"Documento IPE classificado como {ipe_doc.categoria or ipe_doc.tipo}.",
                period_id=period_id,
                link_documento=ipe_doc.link_download,
            )
        )

    fin_query = select(DocumentoFinanceiro).where(DocumentoFinanceiro.cnpj_companhia == companhia.cnpj_companhia, DocumentoFinanceiro.versao > 1)
    if as_of:
        fin_query = fin_query.where(func.coalesce(DocumentoFinanceiro.data_recebimento, DocumentoFinanceiro.data_referencia) <= as_of)
    financeiro_docs = db.scalars(
        fin_query.order_by(desc(DocumentoFinanceiro.data_recebimento)).limit(50)
    ).all()
    for fin_doc in financeiro_docs:
        events.append(
            AnaliseEvento(
                event_id=_stable_event_id("FINANCEIRO", fin_doc.tipo_formulario, fin_doc.id_documento, fin_doc.data_referencia, fin_doc.versao),
                occurred_at=fin_doc.data_recebimento or fin_doc.data_referencia,
                family="FINANCEIRO",
                event_type="Reapresentação",
                severity="warning",
                title=f"Reapresentação de {fin_doc.tipo_formulario}",
                explanation=f"Versão {fin_doc.versao} do formulário {fin_doc.tipo_formulario} referente a {fin_doc.data_referencia.isoformat()}.",
                period_id=(
                    f"FY{fin_doc.data_referencia.year}"
                    if fin_doc.tipo_formulario == "DFP"
                    else f"{fin_doc.data_referencia.year}-Q{_quarter_from_date(fin_doc.data_referencia)}"
                ),
                link_documento=fin_doc.link_documento,
            )
        )

    fre_query = select(FreCapitalSocialAumento).where(FreCapitalSocialAumento.cnpj_companhia == companhia.cnpj_companhia)
    if as_of:
        fre_query = fre_query.where(func.coalesce(FreCapitalSocialAumento.data_deliberacao, FreCapitalSocialAumento.data_referencia) <= as_of)
    aumentos = db.scalars(
        fre_query.order_by(desc(FreCapitalSocialAumento.data_deliberacao)).limit(50)
    ).all()
    for aumento in aumentos:
        occurred_at = aumento.data_deliberacao or aumento.data_referencia
        if occurred_at is None:
            continue
        events.append(
            AnaliseEvento(
                event_id=_stable_event_id("FRE", "capital", aumento.id_documento, aumento.data_deliberacao, aumento.origem_aumento, aumento.linha_origem),
                occurred_at=occurred_at,
                family="FRE",
                event_type="Capital",
                severity="info",
                title="Alteração de capital social",
                explanation=f"Aumento deliberado com origem `{aumento.origem_aumento or 'não informada'}`.",
                period_id=f"FY{aumento.ano_origem}" if aumento.ano_origem else None,
                link_documento=None,
            )
        )

    vlmo_query = select(VlmoConsolidado).where(VlmoConsolidado.cnpj_companhia == companhia.cnpj_companhia, VlmoConsolidado.volume > 100000)
    if as_of:
        vlmo_query = vlmo_query.where(func.coalesce(VlmoConsolidado.data_movimentacao, VlmoConsolidado.data_referencia) <= as_of)
    trades = db.scalars(
        vlmo_query.order_by(desc(VlmoConsolidado.data_movimentacao)).limit(100)
    ).all()
    for trade in trades:
        occurred_at = trade.data_movimentacao or trade.data_referencia
        if occurred_at is None:
            continue
        quarter = _quarter_from_date(trade.data_referencia)
        events.append(
            AnaliseEvento(
                event_id=_stable_event_id("VLMO", trade.id, trade.data_movimentacao, trade.indice_ocorrencia, trade.tipo_operacao, trade.volume),
                occurred_at=occurred_at,
                family="VLMO",
                event_type="Negociação relevante",
                severity="info",
                title=f"{trade.tipo_operacao} relevante por insiders",
                explanation=f"{trade.tipo_cargo or 'Insider'} realizou {trade.tipo_operacao} com volume superior a R$ 100 mil.",
                period_id=f"{trade.data_referencia.year}-Q{quarter}",
                link_documento=None,
            )
        )

    events.sort(key=lambda item: item.occurred_at, reverse=True)
    return AnaliseEventosResposta(companhia=_companhia_resumo(companhia), eventos=events)


def _latest_rows_by_year(items: Sequence[Any], year_getter: Any, version_getter: Any, as_of_getter: Any) -> list[Any]:
    by_year: dict[int, Any] = {}
    for item in items:
        year = year_getter(item)
        existing = by_year.get(year)
        if existing is None:
            by_year[year] = item
            continue
        existing_sort = (version_getter(existing), as_of_getter(existing))
        current_sort = (version_getter(item), as_of_getter(item))
        if current_sort > existing_sort:
            by_year[year] = item
    return [by_year[year] for year in sorted(by_year)]


def obter_governanca(
    db: Session,
    companhia: Companhia,
    *,
    as_of: date | None = None,
    horizonte_anos: int = 5,
    scope: AnaliseEscopo = "consolidated",
) -> AnaliseGovernancaResposta:
    docs_stmt = select(CgvnDocumento).where(CgvnDocumento.cnpj_companhia == companhia.cnpj_companhia)
    if as_of is not None:
        docs_stmt = docs_stmt.where(CgvnDocumento.data_entrega <= as_of)
    docs = db.scalars(docs_stmt.order_by(CgvnDocumento.data_referencia, CgvnDocumento.versao)).all()
    latest_docs = _latest_rows_by_year(docs, lambda item: item.data_referencia.year, lambda item: item.versao, lambda item: item.data_entrega)
    latest_docs = latest_docs[-horizonte_anos:]
    observations: list[AnaliseTemporalObservation] = []
    issues: list[AnaliseIssue] = []

    for doc in latest_docs:
        praticas = db.scalars(
            select(CgvnPratica).where(
                CgvnPratica.cnpj_companhia == companhia.cnpj_companhia,
                CgvnPratica.data_referencia == doc.data_referencia,
                CgvnPratica.versao == doc.versao,
            )
        ).all()
        total = len(praticas)
        adotadas = sum(1 for item in praticas if (item.pratica_adotada or "").strip().upper() in {"SIM", "S", "ADOTADA"})
        explicadas = sum(1 for item in praticas if item.explicacao)
        period_id = f"FY{doc.data_referencia.year}"
        if total == 0:
            issues.append(
                AnaliseIssue(code="MISSING_CGVN_PRACTICES", severity="warning", message=f"Não há práticas CGVN materializáveis para {period_id}.", affected_period_ids=[period_id])
            )
            continue
        observations.append(
            AnaliseTemporalObservation(
                metric_id="governanca_praticas_adotadas_ratio",
                period_id=period_id,
                fiscal_year=doc.data_referencia.year,
                start_date=doc.data_inicio_exercicio_social or date(doc.data_referencia.year, 1, 1),
                end_date=doc.data_fim_exercicio_social or doc.data_referencia,
                value=Decimal(adotadas) / Decimal(total),
                unit="ratio",
                source_dataset="cgvn_praticas",
                document_id=doc.id_documento,
                version=doc.versao,
                restated=doc.versao > 1,
                details={"total_praticas": total, "praticas_adotadas": adotadas},
            )
        )
        observations.append(
            AnaliseTemporalObservation(
                metric_id="governanca_praticas_com_explicacao",
                period_id=period_id,
                fiscal_year=doc.data_referencia.year,
                start_date=doc.data_inicio_exercicio_social or date(doc.data_referencia.year, 1, 1),
                end_date=doc.data_fim_exercicio_social or doc.data_referencia,
                value=Decimal(explicadas),
                unit="count",
                source_dataset="cgvn_praticas",
                document_id=doc.id_documento,
                version=doc.versao,
                restated=doc.versao > 1,
                details={"total_praticas": total},
            )
        )

    return AnaliseGovernancaResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        as_of=as_of,
        horizonte_anos=horizonte_anos,
        resolution=_runtime_resolution(as_of),
        observacoes=observations,
        issues=_dedupe_issues(issues),
    )


def obter_pessoas(
    db: Session,
    companhia: Companhia,
    *,
    as_of: date | None = None,
    horizonte_anos: int = 5,
    scope: AnaliseEscopo = "consolidated",
) -> AnalisePessoasResposta:
    remuneracoes_stmt = select(FreRemuneracaoTotalOrgao).where(FreRemuneracaoTotalOrgao.cnpj_companhia == companhia.cnpj_companhia)
    if as_of is not None:
        remuneracoes_stmt = remuneracoes_stmt.where(FreRemuneracaoTotalOrgao.data_referencia <= as_of)
    remuneracoes = db.scalars(remuneracoes_stmt.order_by(FreRemuneracaoTotalOrgao.data_referencia, FreRemuneracaoTotalOrgao.versao)).all()
    empregados_stmt = select(FreEmpregadoPosicaoGenero).where(FreEmpregadoPosicaoGenero.cnpj_companhia == companhia.cnpj_companhia)
    if as_of is not None:
        empregados_stmt = empregados_stmt.where(FreEmpregadoPosicaoGenero.data_referencia <= as_of)
    empregados = db.scalars(empregados_stmt.order_by(FreEmpregadoPosicaoGenero.data_referencia, FreEmpregadoPosicaoGenero.versao)).all()

    latest_remuneracoes = _latest_rows_by_year(remuneracoes, lambda item: item.data_referencia.year, lambda item: item.versao, lambda item: item.data_referencia)[-horizonte_anos:]
    latest_empregados = _latest_rows_by_year(empregados, lambda item: item.data_referencia.year, lambda item: item.versao, lambda item: item.data_referencia)[-horizonte_anos:]

    observations: list[AnaliseTemporalObservation] = []
    for item in latest_remuneracoes:
        value = item.total_remuneracao or item.total_remuneracao_orgao
        if value is None:
            continue
        observations.append(
            AnaliseTemporalObservation(
                metric_id="pessoas_remuneracao_total_orgao",
                period_id=f"FY{item.data_referencia.year}",
                fiscal_year=item.data_referencia.year,
                start_date=item.data_inicio_exercicio_social or date(item.data_referencia.year, 1, 1),
                end_date=item.data_fim_exercicio_social or item.data_referencia,
                value=value,
                unit="BRL",
                source_dataset="fre_remuneracao_total_orgao",
                document_id=item.id_documento,
                version=item.versao,
                restated=item.versao > 1,
                details={"orgao_administracao": item.orgao_administracao, "numero_membros": item.numero_membros},
            )
        )
    for item in latest_empregados:
        total = sum(
            valor or 0
            for valor in (
                item.quantidade_feminino,
                item.quantidade_masculino,
                item.quantidade_nao_binario,
                item.quantidade_outros,
                item.quantidade_sem_resposta,
            )
        )
        observations.append(
            AnaliseTemporalObservation(
                metric_id="pessoas_empregados_total",
                period_id=f"FY{item.data_referencia.year}",
                fiscal_year=item.data_referencia.year,
                start_date=date(item.data_referencia.year, 1, 1),
                end_date=item.data_referencia,
                value=Decimal(total),
                unit="count",
                source_dataset="fre_empregado_posicao_genero",
                document_id=item.id_documento,
                version=item.versao,
                restated=item.versao > 1,
                details={"posicao": item.posicao, "feminino": item.quantidade_feminino, "masculino": item.quantidade_masculino},
            )
        )

    observations.sort(key=lambda item: (item.fiscal_year, item.metric_id, str(item.details)))
    return AnalisePessoasResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        as_of=as_of,
        horizonte_anos=horizonte_anos,
        resolution=_runtime_resolution(as_of),
        observacoes=observations,
        issues=[],
    )


def obter_brief(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
    metricas: list[str] | None = None,
    incluir_eventos: bool = True,
) -> AnaliseBriefResposta:
    quarterly = obter_series(db, companhia, metricas=metricas, periodicidade="quarterly", base_periodo="quarter", scope=scope, as_of=as_of)
    annual = obter_series(db, companhia, metricas=metricas, periodicidade="annual", base_periodo="fy", scope=scope, as_of=as_of, horizonte_anos=2)
    quarterly_comparacoes = obter_comparacoes(db, companhia, metricas=metricas, periodicidade="quarterly", base_periodo="quarter", scope=scope, as_of=as_of)
    annual_comparacoes = obter_comparacoes(db, companhia, metricas=metricas, periodicidade="annual", base_periodo="fy", scope=scope, as_of=as_of, horizonte_anos=2)
    sinais = obter_sinais(db, companhia, scope=scope, as_of=as_of)
    qualidade = obter_qualidade(db, companhia, periodicidade="annual", scope=scope, as_of=as_of)
    eventos = obter_eventos(db, companhia).eventos if incluir_eventos else []

    q_periods = sorted({(obs.fiscal_year, obs.quarter, obs.period_id) for obs in quarterly.observacoes if obs.quarter is not None})
    fy_periods = sorted({(obs.fiscal_year, obs.period_id) for obs in annual.observacoes})
    quarter_current = q_periods[-1][2] if q_periods else None
    quarter_previous = q_periods[-2][2] if len(q_periods) > 1 else None
    quarter_yoy = None
    if q_periods:
        year, quarter, _ = q_periods[-1]
        quarter_yoy = f"{year - 1}-Q{quarter}"
    fy_current = fy_periods[-1][1] if fy_periods else None
    fy_previous = fy_periods[-2][1] if len(fy_periods) > 1 else None

    relevant_periods = {item for item in {quarter_current, quarter_previous, quarter_yoy, fy_current, fy_previous} if item is not None}
    metric_obs = [obs for obs in [*quarterly.observacoes, *annual.observacoes] if obs.period_id in relevant_periods]
    comparacoes = [
        item
        for item in [*quarterly_comparacoes.comparacoes, *annual_comparacoes.comparacoes]
        if item.period_id in relevant_periods
    ]

    return AnaliseBriefResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        as_of=as_of,
        escopo=scope,
        periodos_referencia=AnaliseBriefReferencias(
            quarter_current=quarter_current,
            quarter_previous=quarter_previous,
            quarter_yoy=quarter_yoy,
            fy_current=fy_current,
            fy_previous=fy_previous,
        ),
        metricas=metric_obs,
        comparacoes=comparacoes,
        sinais=sinais.sinais,
        qualidade=qualidade.qualidade,
        eventos=eventos[:10],
        issues=_dedupe_issues([*quarterly.issues, *annual.issues, *quarterly_comparacoes.issues, *annual_comparacoes.issues, *sinais.issues]),
    )


def obter_restatements(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    as_of: date | None = None,
) -> AnaliseRestatementsResposta:
    docs_stmt = select(DocumentoFinanceiro).where(DocumentoFinanceiro.cnpj_companhia == companhia.cnpj_companhia)
    if as_of is not None:
        docs_stmt = docs_stmt.where(_document_known_on_or_before(as_of))
    documents = db.scalars(
        docs_stmt.order_by(DocumentoFinanceiro.tipo_formulario, DocumentoFinanceiro.data_referencia, DocumentoFinanceiro.versao)
    ).all()
    by_key: dict[tuple[str, date], list[DocumentoFinanceiro]] = defaultdict(list)
    for doc in documents:
        by_key[(doc.tipo_formulario, doc.data_referencia)].append(doc)

    demonstration_rows = db.scalars(
        select(DemonstracaoFinanceira)
        .where(
            DemonstracaoFinanceira.cnpj_companhia == companhia.cnpj_companhia,
            DemonstracaoFinanceira.escopo_demonstracao == API_SCOPE_TO_DB[scope],
        )
        .order_by(
            DemonstracaoFinanceira.tipo_formulario,
            DemonstracaoFinanceira.data_referencia,
            DemonstracaoFinanceira.versao,
        )
    ).all()
    rows_by_version: dict[tuple[str, date, int], list[DemonstracaoFinanceira]] = defaultdict(list)
    for row in demonstration_rows:
        rows_by_version[(row.tipo_formulario, row.data_referencia, row.versao)].append(row)

    items: list[AnaliseRestatementItem] = []
    issues: list[AnaliseIssue] = []

    for (form, data_referencia), versions in sorted(by_key.items()):
        versions.sort(key=lambda item: item.versao)
        if len(versions) < 2:
            continue
        for previous_doc, current_doc in zip(versions, versions[1:], strict=False):
            previous_rows = rows_by_version[(form, data_referencia, previous_doc.versao)]
            current_rows = rows_by_version[(form, data_referencia, current_doc.versao)]

            def key_fn(row: DemonstracaoFinanceira) -> tuple[str | None, str | None, str | None, date | None, date | None, str | None, str]:
                return (
                    row.tipo_demonstracao,
                    row.grupo_demonstracao,
                    row.ordem_exercicio,
                    row.data_inicio_exercicio,
                    row.data_fim_exercicio,
                    row.codigo_conta,
                    row.coluna_df,
                )
            previous_map = {key_fn(row): row for row in previous_rows}
            current_map = {key_fn(row): row for row in current_rows}
            changed_accounts: list[AnaliseRestatementContaAlterada] = []
            for natural_key in sorted(set(previous_map) | set(current_map)):
                before = previous_map.get(natural_key)
                after = current_map.get(natural_key)
                before_value = _row_value(before) if before else None
                after_value = _row_value(after) if after else None
                if before_value == after_value:
                    continue
                absolute_change = None
                relative_change = None
                if before_value is not None and after_value is not None:
                    absolute_change = after_value - before_value
                    relative_change = _safe_div(absolute_change, abs(before_value)) if before_value != 0 else None
                reference_row = after or before
                if reference_row is None:
                    continue
                is_lpa = _lpa_kind(reference_row) is not None
                changed_accounts.append(
                    AnaliseRestatementContaAlterada(
                        account_code=reference_row.codigo_conta or "",
                        account_label=reference_row.descricao_conta if is_lpa else _account_label(reference_row.codigo_conta),
                        statement_type=reference_row.tipo_demonstracao,
                        statement_label=_statement_label(reference_row.tipo_demonstracao),
                        unit="BRL/ação" if is_lpa and _is_brl(reference_row) else _statement_unit(reference_row.tipo_demonstracao),
                        is_focus=(reference_row.codigo_conta or "") in _RESTATEMENT_FOCUS_ACCOUNTS,
                        reason_if_available="Valor da conta difere entre versões consecutivas do mesmo documento.",
                        evidence_id=_make_fundamentalista_evidence_id(
                            companhia,
                            "restatement",
                            scope,
                            as_of,
                            "fy" if form == "DFP" else "quarter",
                            f"FY{data_referencia.year}" if form == "DFP" else f"{data_referencia.year}-Q{_quarter_from_date(data_referencia)}",
                            str(current_doc.versao),
                        ),
                        order=reference_row.ordem_exercicio,
                        start_date=reference_row.data_inicio_exercicio,
                        end_date=reference_row.data_fim_exercicio or reference_row.data_referencia,
                        before_value=before_value,
                        after_value=after_value,
                        absolute_change=absolute_change,
                        relative_change=relative_change,
                    )
                )
            changed_accounts.sort(
                key=lambda item: (
                    0 if item.is_focus else 1,
                    item.statement_type or "",
                    item.account_code,
                    item.order or "",
                    item.start_date or date.min,
                    item.end_date or date.min,
                )
            )
            for rank, account in enumerate(changed_accounts, start=1):
                account.display_rank = rank
            if not changed_accounts:
                issues.append(
                    AnaliseIssue(
                        code="RESTATEMENT_WITHOUT_VALUE_CHANGE",
                        severity="info",
                        message=f"A reapresentação de {form} em {data_referencia.isoformat()} não alterou valores das linhas no escopo selecionado.",
                        affected_period_ids=[],
                    )
                )
                continue
            period_id = f"FY{data_referencia.year}" if form == "DFP" else f"{data_referencia.year}-Q{_quarter_from_date(data_referencia)}"
            items.append(
                AnaliseRestatementItem(
                    form=form,  # type: ignore[arg-type]
                    period_id=period_id,
                    previous_version=previous_doc.versao,
                    current_version=current_doc.versao,
                    restated_at=current_doc.data_recebimento,
                    document_link=current_doc.link_documento,
                    changed_accounts=changed_accounts,
                )
            )

    return AnaliseRestatementsResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        restatements=items,
        issues=_dedupe_issues(issues),
    )


def _metric_evidence_id_for_observation(
    companhia: Companhia,
    scope: AnaliseEscopo,
    as_of: date | None,
    base_periodo: AnaliseBasePeriodo,
    observation: AnaliseSeriesObservation,
) -> str:
    return _make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, observation.metric_id, observation.period_id)


def _build_painel_posicao_financeira(cash_obs: list[AnaliseSeriesObservation]) -> AnalisePainelPosicaoFinanceira:
    monetary = [obs for obs in cash_obs if obs.unit == "BRL"]
    ratios = [obs for obs in cash_obs if obs.unit in ("ratio", "percentage_point", "index")]
    return AnalisePainelPosicaoFinanceira(
        monetary_series=sorted(monetary, key=lambda item: (item.period_id, item.metric_id)),
        ratio_series=sorted(ratios, key=lambda item: (item.period_id, item.metric_id)),
    )


def _build_ponte_caixa(
    companhia: Companhia,
    *,
    scope: AnaliseEscopo,
    as_of: date | None,
    base_periodo: AnaliseBasePeriodo,
    cash_obs: list[AnaliseSeriesObservation],
) -> list[AnalisePonteCaixaPeriodo]:
    by_period: dict[str, dict[str, AnaliseSeriesObservation]] = defaultdict(dict)
    period_dates: dict[str, date] = {}
    for obs in cash_obs:
        by_period[obs.period_id][obs.metric_id] = obs
        period_dates[obs.period_id] = obs.end_date

    ordered_periods = sorted(by_period, key=lambda period_id: (period_dates.get(period_id, date.min), period_id))
    previous_cash_by_period: dict[str, AnaliseSeriesObservation] = {}
    previous_cash: AnaliseSeriesObservation | None = None
    for period_id in ordered_periods:
        if previous_cash is not None:
            previous_cash_by_period[period_id] = previous_cash
        current_cash = by_period[period_id].get("caixa_equivalentes")
        if current_cash and current_cash.unit == "BRL":
            previous_cash = current_cash

    bridges: list[AnalisePonteCaixaPeriodo] = []
    for period_id in reversed(ordered_periods):
        metrics = by_period[period_id]
        operating = metrics.get("caixa_operacional")
        capex = metrics.get("capex")
        free_cash = metrics.get("caixa_livre")
        if not operating or not capex or operating.unit != "BRL" or capex.unit != "BRL":
            if any(metric_id in metrics for metric_id in ("caixa_operacional", "capex", "caixa_livre", "caixa_equivalentes")):
                missing = [
                    metric_id
                    for metric_id, obs in (("caixa_operacional", operating), ("capex", capex))
                    if obs is None or obs.unit != "BRL"
                ]
                bridges.append(
                    AnalisePonteCaixaPeriodo(
                        period_id=period_id,
                        unit="BRL",
                        items=[],
                        unavailable_reason=AnalisePonteCaixaUnavailableReason(
                            reason_code="MISSING_CASH_COMPONENT",
                            message=f"Componentes incompatíveis ou ausentes para ponte de caixa: {', '.join(missing)}.",
                        ),
                    )
                )
            continue

        items: list[AnalisePonteCaixaItem] = []
        opening = previous_cash_by_period.get(period_id)
        if opening is not None:
            items.append(
                AnalisePonteCaixaItem(
                    metric_id="caixa_equivalentes",
                    label="Caixa e equivalentes no período anterior",
                    value=opening.value,
                    unit="BRL",
                    role="opening",
                    evidence_ids=[_metric_evidence_id_for_observation(companhia, scope, as_of, base_periodo, opening)],
                )
            )
        items.extend(
            [
                AnalisePonteCaixaItem(
                    metric_id="caixa_operacional",
                    label=METRIC_SPECS["caixa_operacional"].nome,
                    value=operating.value,
                    unit="BRL",
                    role="operating_cash",
                    evidence_ids=[_metric_evidence_id_for_observation(companhia, scope, as_of, base_periodo, operating)],
                ),
                AnalisePonteCaixaItem(
                    metric_id="capex",
                    label=METRIC_SPECS["capex"].nome,
                    value=capex.value,
                    unit="BRL",
                    role="capex",
                    evidence_ids=[_metric_evidence_id_for_observation(companhia, scope, as_of, base_periodo, capex)],
                ),
            ]
        )
        free_value = free_cash.value if free_cash is not None else operating.value - capex.value
        free_evidence_ids = [
            _metric_evidence_id_for_observation(companhia, scope, as_of, base_periodo, operating),
            _metric_evidence_id_for_observation(companhia, scope, as_of, base_periodo, capex),
        ]
        if free_cash is not None:
            free_evidence_ids.insert(0, _metric_evidence_id_for_observation(companhia, scope, as_of, base_periodo, free_cash))
        items.append(
            AnalisePonteCaixaItem(
                metric_id="caixa_livre",
                label=METRIC_SPECS["caixa_livre"].nome,
                value=free_value,
                unit="BRL",
                role="free_cash",
                evidence_ids=sorted(set(free_evidence_ids)),
            )
        )
        bridges.append(AnalisePonteCaixaPeriodo(period_id=period_id, unit="BRL", items=items))

    return bridges


def _get_opening_period_id(period_id: str, base_periodo: str) -> str | None:
    if period_id.startswith("FY") and period_id[2:].isdigit():
        year = int(period_id[2:])
        return f"FY{year - 1}"
    if "-YTDQ" in period_id:
        try:
            parts = period_id.split("-YTDQ")
            year_part = parts[0]
            q_part = parts[1]
            if year_part.isdigit():
                return f"{int(year_part) - 1}-YTDQ{q_part}"
        except Exception:
            return None
    elif "-Q" in period_id:
        try:
            parts = period_id.split("-Q")
            year_part = parts[0]
            q_part = parts[1]
            if year_part.isdigit():
                return f"{int(year_part) - 1}-Q{q_part}"
        except Exception:
            return None
    return None


def _get_ttm_value(
    metric_id: str,
    period_id: str,
    base_periodo: AnaliseBasePeriodo,
    obs_lookup: dict[tuple[str, str], Decimal],
) -> Decimal | None:
    if base_periodo == "fy":
        return obs_lookup.get((metric_id, period_id))

    if base_periodo == "ytd":
        if "-YTDQ" in period_id:
            try:
                year_part, q_part = period_id.split("-YTDQ")
                year = int(year_part)
                q = int(q_part)
            except ValueError:
                return None
            
            ytd_atual = obs_lookup.get((metric_id, period_id))
            fy_anterior = obs_lookup.get((metric_id, f"FY{year - 1}"))
            ytd_anterior = obs_lookup.get((metric_id, f"{year - 1}-YTDQ{q}"))
            
            if ytd_atual is not None and fy_anterior is not None and ytd_anterior is not None:
                return ytd_atual + fy_anterior - ytd_anterior
            return None

    if base_periodo == "quarter":
        if "-Q" in period_id:
            try:
                year_part, q_part = period_id.split("-Q")
                year = int(year_part)
                q = int(q_part)
            except ValueError:
                return None
            
            quarters = []
            for i in range(4):
                curr_q = q - i
                curr_y = year
                while curr_q <= 0:
                    curr_q += 4
                    curr_y -= 1
                quarters.append(f"{curr_y}-Q{curr_q}")
                
            vals = [obs_lookup.get((metric_id, q_id)) for q_id in quarters]
            if all(v is not None for v in vals):
                return sum((v for v in vals if v is not None), Decimal(0))
            return None

    return None


def _get_period_id_12_months_ago(
    period_id: str,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
) -> str | None:
    if periodicidade == "annual":
        if period_id.startswith("FY"):
            try:
                year = int(period_id[2:])
                return f"FY{year - 1}"
            except ValueError:
                return None
    elif periodicidade == "quarterly":
        if base_periodo == "ytd":
            if "-YTDQ" in period_id:
                try:
                    year_part, q_part = period_id.split("-YTDQ")
                    year = int(year_part)
                    return f"{year - 1}-YTDQ{q_part}"
                except ValueError:
                    return None
        elif base_periodo == "quarter":
            if "-Q" in period_id:
                try:
                    year_part, q_part = period_id.split("-Q")
                    year = int(year_part)
                    return f"{year - 1}-Q{q_part}"
                except ValueError:
                    return None
    return None


def _get_period_value_for_basis(
    metric_id: str,
    period_id: str,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    obs_lookup: dict[tuple[str, str], Decimal],
) -> Decimal | None:
    if metric_id == "roe":
        lucro_val = _get_ttm_value("lucro_liquido", period_id, base_periodo, obs_lookup) if periodicidade == "quarterly" else obs_lookup.get(("lucro_liquido", period_id))
        patrimonio_atual = obs_lookup.get(("patrimonio_liquido", period_id))
        prev_p = _get_period_id_12_months_ago(period_id, periodicidade, base_periodo)
        patrimonio_anterior = obs_lookup.get(("patrimonio_liquido", prev_p)) if prev_p else None
        if lucro_val is not None and patrimonio_atual is not None and patrimonio_anterior is not None:
            patrimonio_medio = (patrimonio_atual + patrimonio_anterior) / 2
            return _safe_div(lucro_val, patrimonio_medio)
        return None

    if metric_id == "roa":
        lucro_val = _get_ttm_value("lucro_liquido", period_id, base_periodo, obs_lookup) if periodicidade == "quarterly" else obs_lookup.get(("lucro_liquido", period_id))
        ativo_atual = obs_lookup.get(("ativo_total", period_id))
        prev_p = _get_period_id_12_months_ago(period_id, periodicidade, base_periodo)
        ativo_anterior = obs_lookup.get(("ativo_total", prev_p)) if prev_p else None
        if lucro_val is not None and ativo_atual is not None and ativo_anterior is not None:
            ativo_medio = (ativo_atual + ativo_anterior) / 2
            return _safe_div(lucro_val, ativo_medio)
        return None

    if periodicidade == "annual":
        return obs_lookup.get((metric_id, period_id))
    
    spec = METRIC_SPECS.get(metric_id)
    if not spec:
        return obs_lookup.get((metric_id, period_id))
    
    if spec.metric_type == "ratio":
        if metric_id in (
            "margem_bruta", "margem_ebitda", "margem_ebit", "margem_liquida",
            "margem_liquida_controladora", "capex_receita", "margem_caixa_livre",
        ):
            num_id = {
                "margem_bruta": "lucro_bruto",
                "margem_ebitda": "ebitda",
                "margem_ebit": "ebit",
                "margem_liquida": "lucro_liquido",
                "margem_liquida_controladora": "lucro_liquido_controladora",
                "capex_receita": "capex",
                "margem_caixa_livre": "caixa_livre",
            }[metric_id]
            num_ttm = _get_ttm_value(num_id, period_id, base_periodo, obs_lookup)
            den_ttm = _get_ttm_value("receita_liquida", period_id, base_periodo, obs_lookup)
            if metric_id == "capex_receita" and num_ttm is not None:
                num_ttm = abs(num_ttm)
            return _safe_div(num_ttm, den_ttm) if (num_ttm is not None and den_ttm is not None) else None

        if metric_id == "giro_ativo":
            receita_ttm = _get_ttm_value("receita_liquida", period_id, base_periodo, obs_lookup)
            ativo_atual = obs_lookup.get(("ativo_total", period_id))
            prev_p = _get_period_id_12_months_ago(period_id, periodicidade, base_periodo)
            ativo_anterior = obs_lookup.get(("ativo_total", prev_p)) if prev_p else None
            if receita_ttm is not None and ativo_atual is not None and ativo_anterior is not None:
                return _safe_div(receita_ttm, (ativo_atual + ativo_anterior) / 2)
            return None

        if metric_id == "conversao_lucro_caixa":
            caixa_ttm = _get_ttm_value("caixa_operacional", period_id, base_periodo, obs_lookup)
            lucro_ttm = _get_ttm_value("lucro_liquido", period_id, base_periodo, obs_lookup)
            return _safe_div(caixa_ttm, lucro_ttm) if (caixa_ttm is not None and lucro_ttm is not None) else None

        if metric_id == "alavancagem":
            divida = obs_lookup.get(("divida_liquida", period_id))
            ebitda_ttm = _get_ttm_value("ebitda", period_id, base_periodo, obs_lookup)
            return _safe_div(divida, ebitda_ttm) if (divida is not None and ebitda_ttm is not None) else None

        return obs_lookup.get((metric_id, period_id))

    is_flow = spec.period_nature == "duration" and spec.unit == "BRL"
    if is_flow:
        return _get_ttm_value(metric_id, period_id, base_periodo, obs_lookup)
    else:
        return obs_lookup.get((metric_id, period_id))


def _build_diagnostico_fundamental(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    active_periods: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> DiagnosticoFundamental:
    if not active_periods:
        return DiagnosticoFundamental(
            status="unavailable",
            scope=scope,
            limitations=["Nenhum período ativo encontrado no horizonte solicitado."],
        )
    
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)
    
    def get_val(metric: str, p: str | None) -> Decimal | None:
        if not p:
            return None
        return _get_period_value_for_basis(metric, p, periodicidade, base_periodo, obs_lookup)

    dimensoes = []
    
    change: Decimal | None = None
    trend: Literal["expanding", "contracting", "stable", "volatile", "insufficient_history"] = "stable"

    # 1. Crescimento (receita_liquida)
    curr_rev = get_val("receita_liquida", latest_p)
    prev_rev = get_val("receita_liquida", prev_p)
    if curr_rev is not None and prev_rev is not None:
        change = curr_rev - prev_rev
        trend = "expanding" if change > 0 else ("contracting" if change < 0 else "stable")
        statement = "A receita líquida expandiu em relação ao período comparável." if change > 0 else (
            "A receita líquida contraiu em relação ao período comparável." if change < 0 else
            "A receita líquida permaneceu estável."
        )
        obs = [DiagnosticoFundamentalObservation(
            metric="receita_liquida",
            current_value=curr_rev,
            comparison_value=prev_rev,
            change=change,
            change_unit="BRL",
            trend=trend,
            statement=statement,
        )]
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="crescimento",
            status="available",
            observations=obs,
        ))
    else:
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="crescimento",
            status="unavailable",
            observations=[],
        ))

    # 2. Rentabilidade (margem_liquida)
    curr_margin = get_val("margem_liquida", latest_p)
    prev_margin = get_val("margem_liquida", prev_p)
    if curr_margin is not None and prev_margin is not None:
        change = curr_margin - prev_margin
        trend = "expanding" if change > 0 else ("contracting" if change < 0 else "stable")
        statement = "A margem líquida expandiu em relação ao período anterior." if change > 0 else (
            "A margem líquida contraiu em relação ao período anterior." if change < 0 else
            "A margem líquida permaneceu estável."
        )
        obs = [DiagnosticoFundamentalObservation(
            metric="margem_liquida",
            current_value=curr_margin,
            comparison_value=prev_margin,
            change=change,
            change_unit="percentage_points",
            trend=trend,
            statement=statement,
        )]
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="rentabilidade",
            status="available",
            observations=obs,
        ))
    else:
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="rentabilidade",
            status="unavailable",
            observations=[],
        ))

    # 3. Conversão em caixa (conversao_lucro_caixa)
    curr_conv = get_val("conversao_lucro_caixa", latest_p)
    prev_conv = get_val("conversao_lucro_caixa", prev_p)
    if curr_conv is not None:
        change = curr_conv - prev_conv if prev_conv is not None else None
        trend = "expanding" if (change is not None and change > 0) else ("contracting" if (change is not None and change < 0) else "stable")
        statement = f"A conversão de lucro em caixa variou de {prev_conv} para {curr_conv}." if prev_conv is not None else f"A conversão de lucro em caixa registrou {curr_conv} no período."
        obs = [DiagnosticoFundamentalObservation(
            metric="conversao_lucro_caixa",
            current_value=curr_conv,
            comparison_value=prev_conv,
            change=change,
            change_unit="percentage_points",
            trend=trend,
            statement=statement,
        )]
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="conversao_caixa",
            status="available",
            observations=obs,
        ))
    else:
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="conversao_caixa",
            status="unavailable",
            observations=[],
        ))

    # 4. Solidez financeira (alavancagem)
    curr_alav = get_val("alavancagem", latest_p)
    prev_alav = get_val("alavancagem", prev_p)
    if curr_alav is not None:
        change = curr_alav - prev_alav if prev_alav is not None else None
        trend = "expanding" if (change is not None and change > 0) else ("contracting" if (change is not None and change < 0) else "stable")
        statement = f"A alavancagem financeira variou de {prev_alav} para {curr_alav}." if prev_alav is not None else f"A alavancagem financeira registrada no período é de {curr_alav}."
        obs = [DiagnosticoFundamentalObservation(
            metric="alavancagem",
            current_value=curr_alav,
            comparison_value=prev_alav,
            change=change,
            change_unit="ratio",
            trend=trend,
            statement=statement,
        )]
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="solidez_financeira",
            status="available",
            observations=obs,
        ))
    else:
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="solidez_financeira",
            status="unavailable",
            observations=[],
        ))

    # 5. Alocação de capital (capex)
    curr_capex = get_val("capex", latest_p)
    prev_capex = get_val("capex", prev_p)
    if curr_capex is not None:
        change = curr_capex - prev_capex if prev_capex is not None else None
        trend = "expanding" if (change is not None and curr_capex is not None and prev_capex is not None and abs(curr_capex) > abs(prev_capex)) else "contracting"
        statement = "O volume de CAPEX aumentou no período." if trend == "expanding" else "O volume de CAPEX diminuiu ou ficou estável."
        obs = [DiagnosticoFundamentalObservation(
            metric="capex",
            current_value=curr_capex,
            comparison_value=prev_capex,
            change=change,
            change_unit="BRL",
            trend=trend,
            statement=statement,
        )]
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="alocacao_capital",
            status="available",
            observations=obs,
        ))
    else:
        dimensoes.append(DiagnosticoFundamentalDimensao(
            dimension="alocacao_capital",
            status="unavailable",
            observations=[],
        ))

    # 6. Qualidade/comparabilidade do resultado
    dimensoes.append(DiagnosticoFundamentalDimensao(
        dimension="qualidade_comparabilidade",
        status="not_applicable",
        observations=[],
    ))

    limitations = []
    if any(d.status == "unavailable" for d in dimensoes):
        limitations.append("Algumas dimensões não puderam ser totalmente preenchidas por falta de pontos de dados no histórico.")

    ev_ids = []
    for metric_id in ["receita_liquida", "margem_liquida", "conversao_lucro_caixa", "alavancagem", "capex"]:
        for p in [latest_p, prev_p]:
            if p and (metric_id, p) in obs_lookup:
                ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, metric_id, p))

    return DiagnosticoFundamental(
        status="available" if all(d.status == "available" for d in dimensoes) else "partial",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=limitations,
        evidence_ids=sorted(list(set(ev_ids))),
        dimensoes=dimensoes,
    )


def _build_result_bridge(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    active_periods: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> ResultBridge | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    metrics = [
        ("receita_liquida", "Receita Líquida"),
        ("lucro_bruto", "Lucro Bruto"),
        ("ebit", "EBIT / Resultado Operacional"),
        ("ebitda", "EBITDA"),
        ("lucro_liquido", "Lucro Líquido"),
    ]

    items = []
    ev_ids = []
    for m_id, label in metrics:
        curr_val = _get_period_value_for_basis(m_id, latest_p, periodicidade, base_periodo, obs_lookup)
        prev_val = _get_period_value_for_basis(m_id, prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None
        
        if curr_val is not None:
            change = curr_val - prev_val if prev_val is not None else None
            pct = (change / prev_val) if (change is not None and prev_val is not None and prev_val != 0) else None
            items.append(ResultBridgeItem(
                metric_id=m_id,
                label=label,
                current_value=curr_val,
                comparison_value=prev_val,
                change=change,
                pct_change=pct,
                status="available",
            ))
            ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, m_id, latest_p))
            if prev_p:
                ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, m_id, prev_p))
        else:
            items.append(ResultBridgeItem(
                metric_id=m_id,
                label=label,
                status="unavailable",
            ))

    limitations = []
    if any(item.status == "unavailable" for item in items):
        limitations.append("Algumas etapas da reconciliação de resultado não foram encontradas nas demonstrações.")

    return ResultBridge(
        status="available" if all(item.status == "available" for item in items) else "partial",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=limitations,
        evidence_ids=sorted(list(set(ev_ids))),
        items=items,
    )


def _build_margin_stack(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    series_res: AnaliseSeriesResposta,
    active_periods: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> MarginStack | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    margins_to_calc: list[tuple[Literal["bruta", "ebitda", "ebit", "antes_tributos", "liquida"], str, str, str]] = [
        ("bruta", "lucro_bruto", "Margem Bruta", "lucro_bruto / receita_liquida"),
        ("ebitda", "ebitda", "Margem EBITDA", "ebitda / receita_liquida"),
        ("ebit", "ebit", "Margem EBIT/Operacional", "ebit / receita_liquida"),
        ("liquida", "lucro_liquido", "Margem Líquida", "lucro_liquido / receita_liquida"),
    ]

    items = []
    ev_ids = []
    for m_type, num_id, label, formula in margins_to_calc:
        curr_num = _get_period_value_for_basis(num_id, latest_p, periodicidade, base_periodo, obs_lookup)
        curr_den = _get_period_value_for_basis("receita_liquida", latest_p, periodicidade, base_periodo, obs_lookup)
        prev_num = _get_period_value_for_basis(num_id, prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None
        prev_den = _get_period_value_for_basis("receita_liquida", prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None

        curr_margin = (curr_num / curr_den) if (curr_num is not None and curr_den) else None
        prev_margin = (prev_num / prev_den) if (prev_num is not None and prev_den) else None

        margin_series = []
        for p in active_periods:
            num = _get_period_value_for_basis(num_id, p, periodicidade, base_periodo, obs_lookup)
            den = _get_period_value_for_basis("receita_liquida", p, periodicidade, base_periodo, obs_lookup)
            if num is not None and den:
                val = num / den
                ref_obs = None
                for obs in series_res.observacoes:
                    if obs.period_id == p and obs.metric_id == "receita_liquida":
                        ref_obs = obs
                        break
                if ref_obs:
                    margin_series.append(AnaliseSeriesObservation(
                        metric_id=f"margem_{m_type}",
                        period_id=p,
                        fiscal_year=ref_obs.fiscal_year,
                        quarter=ref_obs.quarter,
                        period_nature=ref_obs.period_nature,
                        period_basis=ref_obs.period_basis,
                        start_date=ref_obs.start_date,
                        end_date=ref_obs.end_date,
                        value=val,
                        unit="ratio",
                        scope=ref_obs.scope,
                        form="DERIVED",
                        version=ref_obs.version,
                        restated=ref_obs.restated,
                        value_source="derived_from_formula",
                        comparables=ref_obs.comparables,
                        provenance=[],
                    ))

        if curr_margin is not None:
            change = curr_margin - prev_margin if prev_margin is not None else None
            items.append(MarginStackItem(
                margin_type=m_type,
                label=label,
                current_value=curr_margin,
                comparison_value=prev_margin,
                change_pp=change,
                series=margin_series,
                status="available",
                formula=formula,
                limitations=[],
            ))
            ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, num_id, latest_p))
            ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, "receita_liquida", latest_p))
        else:
            items.append(MarginStackItem(
                margin_type=m_type,
                label=label,
                status="unavailable",
                formula=formula,
                limitations=["Numerador ou denominador ausente no período."],
            ))

    return MarginStack(
        status="available" if all(item.status == "available" for item in items) else "partial",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=[],
        evidence_ids=sorted(list(set(ev_ids))),
        margins=items,
    )


def _build_segment_panel(
    companhia: Companhia,
    active_periods: list[str],
    scope: AnaliseEscopo,
) -> SegmentPanel | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    return SegmentPanel(
        status="unavailable",
        period_id=latest_p,
        scope=scope,
        limitations=["A abertura segmentada de receitas e resultados não está estruturada atualmente no banco de dados relacional."],
        segmentos=[],
    )


def _build_comparability_items(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    restatements: list[AnaliseRestatementItem],
    active_periods: list[str],
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> ComparabilityItems | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    items = []
    ev_ids = []
    for r in restatements:
        if r.period_id == latest_p:
            for chg in r.changed_accounts:
                ev_id = _make_fundamentalista_evidence_id(companhia, "restatement", scope, as_of, base_periodo, r.period_id, str(r.current_version))
                after_val = chg.after_value
                before_val = chg.before_value
                val = None
                if after_val is not None and before_val is not None:
                    val = after_val - before_val
                items.append(ComparabilityItemDetail(
                    category="accounting_remeasurement",
                    description=f"Retificação / Reapresentação contábil na conta {chg.account_code}.",
                    value=val,
                    unit="BRL",
                    period_id=r.period_id,
                    line_affected=chg.account_code,
                    cash_effect="unknown",
                    classification="accounting_remeasurement",
                    evidence_ids=[ev_id],
                ))
                ev_ids.append(ev_id)

    return ComparabilityItems(
        status="available" if items else "not_applicable",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=["Processamento limitado a reapresentações de contas CVM mapeadas no fluxo de caixa."],
        evidence_ids=sorted(list(set(ev_ids))),
        items=items,
    )


def _build_cash_reconciliation(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    active_periods: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> CashReconciliation | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    reconciliation_steps: list[tuple[str, str, Literal["flow", "stock", "subtotal", "adjustment"]]] = [
        ("lucro_liquido", "Lucro Líquido", "flow"),
        ("depreciacao_amortizacao", "Ajuste de Depreciação e Amortização", "adjustment"),
        ("caixa_operacional", "Caixa Líquido Operacional", "subtotal"),
        ("capex", "Desembolsos de CAPEX", "flow"),
        ("caixa_livre", "Geração de Caixa Livre", "subtotal"),
        ("caixa_equivalentes", "Saldo Final de Caixa", "stock"),
    ]

    items = []
    ev_ids = []
    for m_id, label, item_type in reconciliation_steps:
        val = _get_period_value_for_basis(m_id, latest_p, periodicidade, base_periodo, obs_lookup)
        if val is not None:
            items.append(CashReconciliationItem(
                item_id=m_id,
                label=label,
                value=val,
                unit="BRL",
                item_type=item_type,
                status="available",
                evidence_ids=[_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, m_id, latest_p)],
            ))
            ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, m_id, latest_p))
        else:
            items.append(CashReconciliationItem(
                item_id=m_id,
                label=label,
                unit="BRL",
                item_type=item_type,
                status="unavailable",
                evidence_ids=[],
            ))

    return CashReconciliation(
        status="available" if all(item.status == "available" for item in items) else "partial",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=["A conciliação detalhada de variações de capital de giro não foi individualizada."],
        evidence_ids=sorted(list(set(ev_ids))),
        reconciliation_items=items,
    )


def _build_working_capital_panel(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    active_periods: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> WorkingCapitalPanel | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    items = []
    ev_ids = []

    curr_ac = _get_period_value_for_basis("ativo_circulante", latest_p, periodicidade, base_periodo, obs_lookup)
    prev_ac = _get_period_value_for_basis("ativo_circulante", prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None
    if curr_ac is not None:
        items.append(WorkingCapitalItem(
            metric_id="ativo_circulante",
            label="Ativo Circulante",
            current_balance=curr_ac,
            comparison_balance=prev_ac,
            variation=curr_ac - prev_ac if prev_ac is not None else None,
        ))
        ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, "ativo_circulante", latest_p))

    curr_pc = _get_period_value_for_basis("passivo_circulante", latest_p, periodicidade, base_periodo, obs_lookup)
    prev_pc = _get_period_value_for_basis("passivo_circulante", prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None
    if curr_pc is not None:
        items.append(WorkingCapitalItem(
            metric_id="passivo_circulante",
            label="Passivo Circulante",
            current_balance=curr_pc,
            comparison_balance=prev_pc,
            variation=curr_pc - prev_pc if prev_pc is not None else None,
        ))
        ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, "passivo_circulante", latest_p))

    net_wc = None

    return WorkingCapitalPanel(
        status="partial",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=["Contas detalhadas de estoques e fornecedores não foram individualizadas; exibindo saldos circulantes agregados. O capital de giro operacional líquido está nulo devido à ausência de contas operacionais estruturadas."],
        evidence_ids=sorted(list(set(ev_ids))),
        items=items,
        net_operating_working_capital=net_wc,
    )


def _build_debt_profile(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    active_periods: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> DebtProfile | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    curr_caixa = _get_period_value_for_basis("caixa_equivalentes", latest_p, periodicidade, base_periodo, obs_lookup)
    curr_db = _get_period_value_for_basis("divida_bruta", latest_p, periodicidade, base_periodo, obs_lookup)
    curr_dl = _get_period_value_for_basis("divida_liquida", latest_p, periodicidade, base_periodo, obs_lookup)
    curr_alav = _get_period_value_for_basis("alavancagem", latest_p, periodicidade, base_periodo, obs_lookup)

    ev_ids = []
    for m in ["caixa_equivalentes", "divida_bruta", "divida_liquida", "alavancagem"]:
        if (m, latest_p) in obs_lookup:
            ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, m, latest_p))

    return DebtProfile(
        status="partial",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=["Cronograma de vencimentos de longo prazo e passivos de arrendamentos mercantil (leasing) não individualizados contabilisticamente."],
        evidence_ids=sorted(list(set(ev_ids))),
        inadimplencia_ou_descumprimento=None,
        caixa_e_equivalentes=curr_caixa,
        divida_bruta=curr_db,
        divida_liquida=curr_dl,
        alavancagem=curr_alav,
    )


def _build_provision_panel(
    companhia: Companhia,
    active_periods: list[str],
    scope: AnaliseEscopo,
) -> ProvisionPanel | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    return ProvisionPanel(
        status="unavailable",
        period_id=latest_p,
        scope=scope,
        limitations=["Dados sobre saldo, adições e pagamentos de provisões judiciais ou ambientais não estão estruturados em formato relacional."],
        provisoes=[],
    )


def _build_capital_allocation(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    active_periods: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> CapitalAllocation | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    curr_capex = _get_period_value_for_basis("capex", latest_p, periodicidade, base_periodo, obs_lookup)
    curr_fco = _get_period_value_for_basis("caixa_operacional", latest_p, periodicidade, base_periodo, obs_lookup)

    allocations = []
    ev_ids = []
    if curr_capex is not None:
        pct = None
        if curr_fco:
            pct = abs(curr_capex) / curr_fco
        allocations.append(CapitalAllocationItem(
            allocation_id="capex",
            label="Investimentos em Ativos Imobilizados e Intangíveis (CAPEX)",
            value=curr_capex,
            unit="BRL",
            percentage_of_operating_cash=pct,
        ))
        ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, "capex", latest_p))

    return CapitalAllocation(
        status="partial" if allocations else "unavailable",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=["Distribuição detalhada de dividendos, recompras e emissões/amortizações de dívidas não individualizadas no painel de alocação."],
        evidence_ids=sorted(list(set(ev_ids))),
        allocations=allocations,
    )


def _build_accounting_judgments(
    companhia: Companhia,
    active_periods: list[str],
    scope: AnaliseEscopo,
) -> AccountingJudgments | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    return AccountingJudgments(
        status="unavailable",
        period_id=latest_p,
        scope=scope,
        limitations=["As estimativas e julgamentos contábeis contidos nas notas explicativas do emissor não estão disponíveis em formato de dados estruturados."],
        judgments=[],
    )


def _build_material_changes(
    companhia: Companhia,
    sinais: list[AnaliseSignal],
    restatements: list[AnaliseRestatementItem],
    active_periods: list[str],
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> MaterialChanges | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    changes = []
    ev_ids = []

    for r in restatements:
        if r.period_id == latest_p:
            ev_id = _make_fundamentalista_evidence_id(companhia, "restatement", scope, as_of, base_periodo, r.period_id, str(r.current_version))
            changes.append(MaterialChangeItem(
                event_date=r.restated_at,
                category="restatement",
                title=f"Reapresentação Financeira do Período {r.period_id}",
                summary=f"O emissor reapresentou as demonstrações do período {r.period_id} (versão atual {r.current_version}).",
                period_affected=r.period_id,
                evidence_ids=[ev_id],
            ))
            ev_ids.append(ev_id)

    for s in sinais:
        if s.period_id == latest_p and s.severity == "critical":
            ev_id = _make_fundamentalista_evidence_id(companhia, "signal", scope, as_of, base_periodo, s.rule_id, s.period_id)
            changes.append(MaterialChangeItem(
                event_date=None,
                category="signal",
                title=f"Alerta Crítico: {s.title}",
                summary=s.explanation,
                period_affected=s.period_id,
                evidence_ids=[ev_id],
            ))
            ev_ids.append(ev_id)

    return MaterialChanges(
        status="available" if changes else "not_applicable",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=["Linha do tempo baseada exclusivamente em reapresentações e sinais de alavancagem crítica disparados."],
        evidence_ids=sorted(list(set(ev_ids))),
        changes=changes,
    )


def _build_neutral_conclusion(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    active_periods: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> NeutralConclusion | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    observed = []
    limits = [
        "A análise baseia-se exclusivamente em demonstrações financeiras estruturadas e não considera aspectos estratégicos ou operacionais qualitativos."
    ]

    curr_rev = _get_period_value_for_basis("receita_liquida", latest_p, periodicidade, base_periodo, obs_lookup)
    prev_rev = _get_period_value_for_basis("receita_liquida", prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None
    if curr_rev is not None:
        if prev_rev is not None:
            observed.append(f"A receita líquida variou de {prev_rev} para {curr_rev} no período de comparação.")
        else:
            observed.append(f"A receita líquida registrada no período é de {curr_rev}.")

    curr_alav = _get_period_value_for_basis("alavancagem", latest_p, periodicidade, base_periodo, obs_lookup)
    prev_alav = _get_period_value_for_basis("alavancagem", prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None
    if curr_alav is not None:
        if prev_alav is not None:
            observed.append(f"A alavancagem financeira variou de {prev_alav} para {curr_alav} no período de comparação.")
        else:
            observed.append(f"A alavancagem financeira registrada no período é de {curr_alav}.")

    curr_liquidez = _get_period_value_for_basis("liquidez_corrente", latest_p, periodicidade, base_periodo, obs_lookup)
    prev_liquidez = _get_period_value_for_basis("liquidez_corrente", prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None
    if curr_liquidez is not None:
        if prev_liquidez is not None:
            observed.append(f"O índice de liquidez corrente variou de {prev_liquidez} para {curr_liquidez} no período de comparação.")
        else:
            observed.append(f"O índice de liquidez corrente registrado no período é de {curr_liquidez}.")

    ev_ids = []
    for m in ["receita_liquida", "alavancagem", "liquidez_corrente"]:
        for p in [latest_p, prev_p]:
            if p and (m, p) in obs_lookup:
                ev_ids.append(_make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, m, p))

    return NeutralConclusion(
        status="available" if observed else "partial",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=limits,
        evidence_ids=sorted(list(set(ev_ids))),
        supported_fundamentals=[],
        pressure_points=[],
        cyclical_or_comparability_factors=[],
        analysis_limits=limits,
        observed_changes=observed,
    )


def _build_next_filing_watchlist(
    companhia: Companhia,
    obs_lookup: dict[tuple[str, str], Decimal],
    active_periods: list[str],
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    scope: AnaliseEscopo,
    as_of: date | None,
) -> NextFilingWatchlist | None:
    if not active_periods:
        return None
    latest_p = active_periods[-1]
    prev_p = _get_opening_period_id(latest_p, base_periodo)

    items = []
    ev_ids = []

    curr_alav = _get_period_value_for_basis("alavancagem", latest_p, periodicidade, base_periodo, obs_lookup)
    prev_alav = _get_period_value_for_basis("alavancagem", prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None
    if curr_alav is not None and prev_alav is not None and curr_alav > prev_alav:
        ev_id = _make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, "alavancagem", latest_p)
        items.append(NextFilingWatchlistItem(
            metric="alavancagem",
            reason="A alavancagem financeira da companhia registrou variação positiva no último período.",
            last_value=curr_alav,
            recent_trend="Aumento",
            condition_to_watch="Monitoramento do EBITDA e do endividamento no próximo período.",
            evidence_ids=[ev_id],
        ))
        ev_ids.append(ev_id)

    curr_liquidez = _get_period_value_for_basis("liquidez_corrente", latest_p, periodicidade, base_periodo, obs_lookup)
    prev_liquidez = _get_period_value_for_basis("liquidez_corrente", prev_p, periodicidade, base_periodo, obs_lookup) if prev_p else None
    if curr_liquidez is not None and prev_liquidez is not None and curr_liquidez < prev_liquidez:
        ev_id = _make_fundamentalista_evidence_id(companhia, "metric", scope, as_of, base_periodo, "liquidez_corrente", latest_p)
        items.append(NextFilingWatchlistItem(
            metric="liquidez_corrente",
            reason="O índice de liquidez corrente registrou variação negativa no último período.",
            last_value=curr_liquidez,
            recent_trend="Redução",
            condition_to_watch="Acompanhamento da capacidade de pagamento de curto prazo no próximo período.",
            evidence_ids=[ev_id],
        ))
        ev_ids.append(ev_id)

    return NextFilingWatchlist(
        status="available" if items else "not_applicable",
        period_id=latest_p,
        comparison_period_id=prev_p,
        scope=scope,
        limitations=["Fatores de atenção gerados automaticamente com base na comparação temporal de liquidez e alavancagem financeira."],
        evidence_ids=sorted(list(set(ev_ids))),
        items=items,
    )


def _bucket_bounds(bucket: str, as_of: date | None) -> tuple[date, date]:
    if len(bucket) == 4:
        start = date(int(bucket), 1, 1)
        end = date(int(bucket), 12, 31)
    elif len(bucket) == 7:
        year = int(bucket[:4])
        month = int(bucket[5:7])
        next_month = date(year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1)
        start = date(year, month, 1)
        end = next_month - timedelta(days=1)
    else:
        raise ValueError("Bucket deve estar no formato YYYY ou YYYY-MM.")
    if as_of is not None and end > as_of:
        end = as_of
    return start, end


def _build_event_buckets(eventos: list[AnaliseEvento], *, as_of: date | None, granularity: Literal["year", "month"] = "year") -> list[AnaliseEventBucket]:
    grouped: dict[str, list[AnaliseEvento]] = defaultdict(list)
    for event in eventos:
        if as_of is not None and event.occurred_at > as_of:
            continue
        key = event.occurred_at.strftime("%Y-%m") if granularity == "month" else event.occurred_at.strftime("%Y")
        grouped[key].append(event)

    buckets: list[AnaliseEventBucket] = []
    for key in sorted(grouped, reverse=True):
        events = grouped[key]
        by_family: dict[str, int] = defaultdict(int)
        by_severity: dict[str, int] = defaultdict(int)
        for event in events:
            by_family[event.family] += 1
            by_severity[event.severity] += 1
        start, end = _bucket_bounds(key, as_of)
        buckets.append(
            AnaliseEventBucket(
                bucket=key,
                start_date=start,
                end_date=end,
                total=len(events),
                by_family=dict(sorted(by_family.items())),
                by_severity=dict(sorted(by_severity.items())),
                has_more=bool(events),
            )
        )
    return buckets


def _encode_cursor(offset: int) -> str:
    payload = json.dumps({"offset": offset}, separators=(",", ":")).encode("utf-8")
    return urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        offset = int(payload.get("offset", 0))
    except Exception as exc:
        raise ValueError("Cursor invalido.") from exc
    if offset < 0:
        raise ValueError("Cursor invalido.")
    return offset


def _build_evidence_dossier(
    *,
    evidence_index: dict[str, CompactEvidenceRef],
    series_res: AnaliseSeriesResposta,
    sinais: list[AnaliseSignal],
    eventos: list[AnaliseEvento],
    restatements: list[AnaliseRestatementItem],
) -> list[AnaliseEvidenceDossierItem]:
    items: list[AnaliseEvidenceDossierItem] = []
    rank = 1

    def add_item(item: AnaliseEvidenceDossierItem) -> None:
        nonlocal rank
        item.display_rank = rank
        rank += 1
        items.append(item)

    for obs in sorted(series_res.observacoes, key=lambda item: (item.end_date, item.metric_id), reverse=True)[:12]:
        evidence_id = next(
            (
                ev_id
                for ev_id, ref in evidence_index.items()
                if ref.type == "observation" and ref.period_id == obs.period_id and f"::{obs.metric_id}::" in ev_id
            ),
            None,
        )
        add_item(
            AnaliseEvidenceDossierItem(
                group="available",
                display_rank=0,
                type="observation",
                label=f"{METRIC_SPECS.get(obs.metric_id, MetricSpec(obs.metric_id, obs.metric_id, 'flow', obs.unit, 'duration')).nome} ({obs.period_id})",
                summary=f"Observação disponível para {obs.metric_id} no período {obs.period_id}, com unidade {obs.unit}.",
                period_id=obs.period_id,
                evidence_id=evidence_id,
                source_status="available",
                link_documento=obs.provenance[0].link_download if obs.provenance else None,
            )
        )

    for signal in sorted(sinais, key=lambda item: (item.period_id, item.rule_id))[:10]:
        evidence_id = next(
            (ev_id for ev_id, ref in evidence_index.items() if ref.type == "signal" and ref.period_id == signal.period_id and signal.rule_id in ev_id),
            None,
        )
        add_item(
            AnaliseEvidenceDossierItem(
                group="attention",
                display_rank=0,
                type="signal",
                label=signal.title,
                summary=f"Sinal determinístico {signal.rule_id} registrado para {signal.period_id}.",
                period_id=signal.period_id,
                evidence_id=evidence_id,
                source_status="available",
            )
        )

    for restatement in sorted(restatements, key=lambda item: (item.restated_at or date.min, item.period_id), reverse=True)[:10]:
        evidence_id = next(
            (
                ev_id
                for ev_id, ref in evidence_index.items()
                if ref.type == "restatement" and ref.period_id == restatement.period_id and str(restatement.current_version) in ev_id
            ),
            None,
        )
        add_item(
            AnaliseEvidenceDossierItem(
                group="attention",
                display_rank=0,
                type="restatement",
                label=f"Reapresentação {restatement.form} {restatement.period_id}",
                summary=f"{len(restatement.changed_accounts)} conta(s) com valor diferente entre versões consecutivas.",
                period_id=restatement.period_id,
                occurred_at=restatement.restated_at,
                evidence_id=evidence_id,
                source_status="available",
                link_documento=restatement.document_link,
            )
        )

    for event in sorted(eventos, key=lambda item: (item.occurred_at, item.event_id), reverse=True)[:10]:
        evidence_id = next((ev_id for ev_id, ref in evidence_index.items() if ref.type == "event" and event.event_id in ev_id), None)
        add_item(
            AnaliseEvidenceDossierItem(
                group="attention",
                display_rank=0,
                type="event",
                label=event.title,
                summary=f"Evento oficial da família {event.family} registrado em {event.occurred_at.isoformat()}.",
                period_id=event.period_id,
                occurred_at=event.occurred_at,
                evidence_id=evidence_id,
                source_status="available" if event.link_documento else "partial",
                link_documento=event.link_documento,
            )
        )

    for unavailable in sorted(series_res.indisponibilidades, key=lambda item: (item.period_id, item.metric_id))[:12]:
        add_item(
            AnaliseEvidenceDossierItem(
                group="limitation",
                display_rank=0,
                type="observation",
                label=f"{unavailable.metric_id} indisponível em {unavailable.period_id}",
                summary=f"{unavailable.reason_code}: {unavailable.message}",
                period_id=unavailable.period_id,
                source_status="unavailable",
            )
        )

    return sorted(items, key=lambda item: ({"available": 0, "attention": 1, "limitation": 2}[item.group], item.display_rank))


_SERIES_PROFILES: tuple[tuple[AnalisePeriodicidade, AnaliseBasePeriodo], ...] = (
    ("annual", "fy"),
    ("quarterly", "quarter"),
    ("quarterly", "ytd"),
)


def _knowledge_dates_for_materialization(
    db: Session,
    companhia: Companhia,
    *,
    invalidated_from: date | None = None,
) -> list[date]:
    documents = db.scalars(
        select(DocumentoFinanceiro)
        .where(
            DocumentoFinanceiro.cnpj_companhia == companhia.cnpj_companhia,
            DocumentoFinanceiro.tipo_formulario.in_(("DFP", "ITR")),
        )
        .order_by(DocumentoFinanceiro.data_referencia, DocumentoFinanceiro.versao)
    ).all()
    dates = {document.data_recebimento or document.data_referencia for document in documents}
    ordered = sorted(item for item in dates if item is not None)
    if invalidated_from is None:
        return ordered
    return [item for item in ordered if item >= invalidated_from]


def _knowledge_date_bounds_for_execucao(
    *,
    knowledge_dates: list[date],
    invalidated_from: date | None,
) -> tuple[str, date | None]:
    if invalidated_from is None:
        return "full", None
    if not knowledge_dates or invalidated_from <= knowledge_dates[0]:
        return "full", None
    return "incremental", invalidated_from


def _context_snapshot_payload(
    db: Session,
    companhia: Companhia,
    scope: AnaliseEscopo,
    as_of: date,
) -> dict[str, Any]:
    context = _load_context(db, companhia, scope, as_of)
    periodos = [_jsonable_payload(item) for item in context.periodos_disponiveis]
    qualidade = _jsonable_payload(context.qualidade)
    issues = [_jsonable_payload(item) for item in context.issues]
    payload = {
        "default_period_id": _default_period_id(context.periodos_disponiveis),
        "periodos_disponiveis": periodos,
        "qualidade": qualidade,
        "issues": issues,
    }
    payload["fingerprint"] = _payload_fingerprint(payload)
    return payload


def _series_snapshot_payloads(
    db: Session,
    companhia: Companhia,
    scope: AnaliseEscopo,
    as_of: date,
) -> dict[tuple[str, str, str, str], dict[str, Any]]:
    snapshots: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for periodicidade, base_periodo in _SERIES_PROFILES:
        response = _obter_series_runtime(
            db,
            companhia,
            metricas=None,
            periodicidade=periodicidade,
            base_periodo=base_periodo,
            scope=scope,
            as_of=as_of,
        )
        for observation in response.observacoes:
            key = (periodicidade, base_periodo, observation.metric_id, observation.period_id)
            payload = _jsonable_payload(observation)
            snapshots[key] = {
                "status": "available",
                "metric_id": observation.metric_id,
                "period_id": observation.period_id,
                "fiscal_year": observation.fiscal_year,
                "quarter": observation.quarter,
                "periodicidade": periodicidade,
                "base_periodo": base_periodo,
                "observation_payload": payload,
                "unavailable_payload": None,
                "fingerprint": _payload_fingerprint(payload),
                "provenance_hash": _payload_fingerprint(payload.get("provenance", [])),
            }
        for unavailable in response.indisponibilidades:
            key = (periodicidade, base_periodo, unavailable.metric_id, unavailable.period_id)
            payload = _jsonable_payload(unavailable)
            period_tokens = unavailable.period_id.replace("FY", "").replace("YTDQ", "-").replace("-Q", "-").split("-")
            snapshots[key] = {
                "status": "unavailable",
                "metric_id": unavailable.metric_id,
                "period_id": unavailable.period_id,
                "fiscal_year": int(period_tokens[0]),
                "quarter": int(period_tokens[-1]) if len(period_tokens) > 1 and period_tokens[-1].isdigit() else None,
                "periodicidade": periodicidade,
                "base_periodo": base_periodo,
                "observation_payload": None,
                "unavailable_payload": payload,
                "fingerprint": _payload_fingerprint(payload),
                "provenance_hash": None,
            }
    return snapshots


def _row_contexto_revision_payload(
    execucao: AnaliseMaterializacaoExecucao,
    companhia: Companhia,
    scope: AnaliseEscopo,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "execucao_id": execucao.id,
        "companhia_id": companhia.id,
        "codigo_cvm": companhia.codigo_cvm,
        "escopo": scope,
        "calculation_version": CALCULATION_VERSION,
        "known_from": payload["known_from"],
        "known_to": payload["known_to"],
        "default_period_id": payload["default_period_id"],
        "periodos_disponiveis": payload["periodos_disponiveis"],
        "qualidade": payload["qualidade"],
        "issues": payload["issues"],
        "fingerprint": payload["fingerprint"],
    }


def _row_fato_revision_payload(
    execucao: AnaliseMaterializacaoExecucao,
    companhia: Companhia,
    scope: AnaliseEscopo,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "execucao_id": execucao.id,
        "companhia_id": companhia.id,
        "codigo_cvm": companhia.codigo_cvm,
        "escopo": scope,
        "calculation_version": CALCULATION_VERSION,
        "periodicidade": payload["periodicidade"],
        "base_periodo": payload["base_periodo"],
        "metric_id": payload["metric_id"],
        "period_id": payload["period_id"],
        "fiscal_year": payload["fiscal_year"],
        "quarter": payload["quarter"],
        "status": payload["status"],
        "known_from": payload["known_from"],
        "known_to": payload["known_to"],
        "observation_payload": payload["observation_payload"],
        "unavailable_payload": payload["unavailable_payload"],
        "fingerprint": payload["fingerprint"],
        "provenance_hash": payload["provenance_hash"],
    }


def _invalidated_from_por_codigo_cvm(
    db: Session,
    *,
    codigos_cvm: Sequence[int],
    source_execucao_id: str | None,
) -> dict[int, date]:
    if not source_execucao_id or not codigos_cvm:
        return {}
    execucao = db.get(ExecucaoSincronizacao, uuid.UUID(source_execucao_id))
    if execucao is None or execucao.ano is None or execucao.tipo_fonte not in {"dfp", "itr"}:
        return {}
    rows = db.execute(
        select(
            DocumentoFinanceiro.codigo_cvm,
            func.min(func.coalesce(DocumentoFinanceiro.data_recebimento, DocumentoFinanceiro.data_referencia)),
        )
        .where(
            DocumentoFinanceiro.codigo_cvm.in_(sorted(set(codigos_cvm))),
            DocumentoFinanceiro.ano_origem == execucao.ano,
            DocumentoFinanceiro.tipo_formulario == execucao.tipo_fonte.upper(),
        )
        .group_by(DocumentoFinanceiro.codigo_cvm)
    ).all()
    return {
        int(codigo_cvm): invalidated_from
        for codigo_cvm, invalidated_from in rows
        if codigo_cvm is not None and invalidated_from is not None
    }


def _period_reference_for_repair(item: AnaliseCoveragePeriodoItem) -> tuple[str, date]:
    if item.periodicidade == "annual":
        return "DFP", date(item.ano, 12, 31)
    quarter = item.period_id.rsplit("Q", 1)[-1]
    quarter_num = int(quarter) if quarter.isdigit() else item.ano
    return "ITR", _quarter_end(item.ano, quarter_num)


def _repair_invalidated_from(
    db: Session,
    companhia: Companhia,
    accepted_periods: Sequence[AnaliseCoveragePeriodoItem],
) -> date | None:
    references = [_period_reference_for_repair(item) for item in accepted_periods]
    if not references:
        return None
    conditions = [
        and_(
            DocumentoFinanceiro.tipo_formulario == form,
            DocumentoFinanceiro.data_referencia == reference_date,
        )
        for form, reference_date in references
    ]
    return db.scalar(
        select(func.min(func.coalesce(DocumentoFinanceiro.data_recebimento, DocumentoFinanceiro.data_referencia))).where(
            DocumentoFinanceiro.cnpj_companhia == companhia.cnpj_companhia,
            or_(*conditions),
        )
    )


def criar_repair_materializacao_companhia(
    db: Session,
    companhia: Companhia,
    request: AnaliseMaterializacaoRepairRequest,
) -> AnaliseMaterializacaoRepairResposta:
    triggered_at = datetime.now(UTC)
    metricas = sorted(set(request.metricas))
    unknown_metrics = sorted(metric_id for metric_id in metricas if metric_id not in METRIC_SPECS)
    if not request.period_ids:
        return AnaliseMaterializacaoRepairResposta(
            status="rejected",
            campanha_id=None,
            accepted_items=[],
            rejected_items=[],
            reason_code="RAW_DATA_MISSING",
            dispatcher_enqueued=False,
            gate_status=obter_estado_gate_materializacao(db).status,
            triggered_at=triggered_at,
        )
    situacao_registro = db.scalar(
        select(Companhia.situacao_registro).where(Companhia.id == companhia.id)
    )
    if not _situacao_registro_ativa(situacao_registro):
        inactive_rejected_items = [
            AnaliseMaterializacaoRepairItem(
                period_id=period_id,
                accepted=False,
                reason_code="COMPANY_NOT_ACTIVE",
                reason_message=(
                    "O repair so pode ser criado para companhias com "
                    "situacao_registro=ATIVO."
                ),
                remediation_code=None,
                remediation_message=None,
            )
            for period_id in request.period_ids
        ]
        return AnaliseMaterializacaoRepairResposta(
            status="rejected",
            campanha_id=None,
            accepted_items=[],
            rejected_items=inactive_rejected_items,
            reason_code="COMPANY_NOT_ACTIVE",
            dispatcher_enqueued=False,
            gate_status=obter_estado_gate_materializacao(db).status,
            triggered_at=triggered_at,
        )

    coverage = obter_coverage(
        db,
        companhia,
        scope=request.escopo,
        periodicidade=None,
        base_periodo=None,
    )
    coverage_by_period = {item.period_id: item for item in coverage.periodos}
    accepted_items: list[AnaliseMaterializacaoRepairItem] = []
    rejected_items: list[AnaliseMaterializacaoRepairItem] = []
    accepted_periods: list[AnaliseCoveragePeriodoItem] = []

    active_item = _active_materializacao_item(db, companhia, request.escopo)
    if active_item is not None:
        rejected_items = [
            AnaliseMaterializacaoRepairItem(
                period_id=period_id,
                accepted=False,
                reason_code="MATERIALIZATION_RUNNING",
                reason_message=f"Ja existe materializacao ativa para codigo_cvm={companhia.codigo_cvm} escopo={request.escopo}.",
                remediation_code="WAIT_MATERIALIZATION",
                remediation_message="Aguardar a campanha ativa concluir ou reativar a campanha se ela ficar stale.",
            )
            for period_id in request.period_ids
        ]
        return AnaliseMaterializacaoRepairResposta(
            status="rejected",
            campanha_id=None,
            accepted_items=[],
            rejected_items=rejected_items,
            reason_code="MATERIALIZATION_RUNNING",
            dispatcher_enqueued=False,
            gate_status=obter_estado_gate_materializacao(db).status,
            triggered_at=triggered_at,
        )

    for period_id in request.period_ids:
        coverage_item = coverage_by_period.get(period_id)
        if coverage_item is None or not coverage_item.has_raw_data:
            rejected_items.append(
                AnaliseMaterializacaoRepairItem(
                    period_id=period_id,
                    accepted=False,
                    reason_code="RAW_DATA_MISSING",
                    reason_message=f"O periodo `{period_id}` nao possui dado bruto CVM promovido no escopo `{request.escopo}`.",
                    remediation_code="INGEST_SOURCE",
                    remediation_message=f"Ingerir a fonte CVM que contem `{period_id}` antes de solicitar repair.",
                )
            )
            continue
        if unknown_metrics:
            rejected_items.append(
                AnaliseMaterializacaoRepairItem(
                    period_id=period_id,
                    accepted=False,
                    reason_code="METRIC_MAPPING_MISSING",
                    reason_message=f"As metricas {', '.join(unknown_metrics)} nao existem no catalogo analitico.",
                    remediation_code="FIX_METRIC_MAPPING",
                    remediation_message="Registrar o mapeamento canonico das metricas antes de solicitar repair.",
                )
            )
            continue
        missing_metricas = [metric_id for metric_id in metricas if metric_id not in coverage_item.metrics_available]
        if request.mode == "missing_only" and metricas and not missing_metricas:
            rejected_items.append(
                AnaliseMaterializacaoRepairItem(
                    period_id=period_id,
                    accepted=False,
                    reason_code="NO_MISSING_METRICS",
                    reason_message=f"O periodo `{period_id}` ja possui as metricas solicitadas materializadas.",
                    remediation_code=None,
                    remediation_message=None,
                )
            )
            continue
        accepted_periods.append(coverage_item)
        accepted_items.append(
            AnaliseMaterializacaoRepairItem(
                period_id=period_id,
                accepted=True,
                reason_code="REPAIR_ACCEPTED",
                reason_message=f"O periodo `{period_id}` foi aceito para recomposicao canonica.",
                remediation_code="RUN_MATERIALIZATION",
                remediation_message=f"A campanha ira recompor a companhia a partir do primeiro documento que suporta `{period_id}`.",
            )
        )

    gate = obter_estado_gate_materializacao(db)
    if not accepted_items:
        return AnaliseMaterializacaoRepairResposta(
            status="rejected",
            campanha_id=None,
            accepted_items=[],
            rejected_items=rejected_items,
            reason_code=rejected_items[0].reason_code if rejected_items else "RAW_DATA_MISSING",
            dispatcher_enqueued=False,
            gate_status=gate.status,
            triggered_at=triggered_at,
        )

    invalidated_from = _repair_invalidated_from(db, companhia, accepted_periods)
    campanha = AnaliseMaterializacaoCampanha(
        source="manual_repair",
        status="pending",
        chunk_size=1,
        summary={
            "repair": {
                "codigo_cvm": companhia.codigo_cvm,
                "escopo": request.escopo,
                "period_ids": request.period_ids,
                "metricas": metricas,
                "mode": request.mode,
                "accepted_period_ids": [item.period_id for item in accepted_periods],
                "rejected_period_ids": [item.period_id for item in rejected_items],
                "invalidated_from": invalidated_from.isoformat() if invalidated_from is not None else None,
                "created_at": triggered_at.isoformat(),
            }
        },
    )
    db.add(campanha)
    db.flush()
    db.add(
        AnaliseMaterializacaoCampanhaItem(
            campanha_id=campanha.id,
            codigo_cvm=companhia.codigo_cvm or 0,
            companhia_id=companhia.id,
            escopo=request.escopo,
            status="pending",
            ordem=1,
            attempts=0,
            invalidated_from=invalidated_from,
            reason="MANUAL_REPAIR",
            updated_at=triggered_at,
        )
    )
    db.flush()
    _recalcular_materializacao_campanha(db, campanha)
    db.commit()
    db.refresh(campanha)

    return AnaliseMaterializacaoRepairResposta(
        status="partial" if rejected_items else "accepted",
        campanha_id=str(campanha.id),
        accepted_items=accepted_items,
        rejected_items=rejected_items,
        reason_code="WAIT_MATERIALIZATION" if gate.status == "red" else "RUN_MATERIALIZATION",
        dispatcher_enqueued=False,
        gate_status=gate.status,
        triggered_at=triggered_at,
    )


def _recalcular_materializacao_campanha(db: Session, campanha: AnaliseMaterializacaoCampanha) -> AnaliseMaterializacaoCampanha:
    counts = {
        status: count
        for status, count in db.execute(
            select(AnaliseMaterializacaoCampanhaItem.status, func.count(AnaliseMaterializacaoCampanhaItem.id))
            .where(AnaliseMaterializacaoCampanhaItem.campanha_id == campanha.id)
            .group_by(AnaliseMaterializacaoCampanhaItem.status)
        ).all()
    }
    campanha.total_items = sum(int(value) for value in counts.values())
    campanha.pending_items = int(counts.get("pending", 0))
    campanha.running_items = int(counts.get("running", 0))
    campanha.success_items = int(counts.get("success", 0))
    campanha.failed_items = int(counts.get("failed", 0))
    campanha.skipped_items = int(counts.get("skipped", 0))
    chunk_counts = {
        status: count
        for status, count in db.execute(
            select(AnaliseMaterializacaoChunkExecucao.status, func.count(AnaliseMaterializacaoChunkExecucao.id))
            .where(AnaliseMaterializacaoChunkExecucao.campanha_id == campanha.id)
            .group_by(AnaliseMaterializacaoChunkExecucao.status)
        ).all()
    }
    queued_chunks = int(chunk_counts.get("queued", 0))
    active_chunks = queued_chunks + int(chunk_counts.get("running", 0))
    stale_chunks = len(obter_chunks_stale_ativos(db, campanha_id=campanha.id))
    processed_items = campanha.success_items + campanha.failed_items + campanha.skipped_items
    progress_ratio = (processed_items / campanha.total_items) if campanha.total_items > 0 else None
    campanha.summary = {
        **(campanha.summary or {}),
        "counts": {
            "total_items": campanha.total_items,
            "pending_items": campanha.pending_items,
            "running_items": campanha.running_items,
            "success_items": campanha.success_items,
            "failed_items": campanha.failed_items,
            "skipped_items": campanha.skipped_items,
            "processed_items": processed_items,
            "progress_ratio": progress_ratio,
            "queued_chunks": queued_chunks,
            "active_chunks": active_chunks,
            "stale_chunks": stale_chunks,
        },
    }
    if campanha.total_items == 0:
        campanha.status = "success"
        if campanha.started_at is None:
            campanha.started_at = datetime.now(UTC)
        campanha.finished_at = datetime.now(UTC)
    elif active_chunks > 0:
        campanha.status = "running"
        if campanha.started_at is None:
            campanha.started_at = datetime.now(UTC)
        campanha.finished_at = None
    elif campanha.pending_items > 0:
        campanha.status = "pending"
        if campanha.started_at is not None or processed_items > 0:
            campanha.finished_at = None
    elif campanha.failed_items > 0:
        campanha.status = "partial" if (campanha.success_items + campanha.skipped_items) > 0 else "failed"
        campanha.finished_at = datetime.now(UTC)
    else:
        campanha.status = "success"
        campanha.finished_at = datetime.now(UTC)
    campanha.updated_at = datetime.now(UTC)
    db.flush()
    return campanha


def obter_controle_materializacao(db: Session) -> AnaliseMaterializacaoControle:
    controle = db.get(AnaliseMaterializacaoControle, 1)
    if controle is None:
        controle = AnaliseMaterializacaoControle(id=1, mode="auto")
        db.add(controle)
        try:
            db.commit()
        except IntegrityError:
            # Outra reserva concorrente pode ter criado o registro singleton primeiro.
            db.rollback()
            controle_existente = db.get(AnaliseMaterializacaoControle, 1)
            if controle_existente is None:
                raise
            return controle_existente
        db.refresh(controle)
    return controle


def pausar_controle_materializacao(
    db: Session,
    *,
    reason: str | None = None,
) -> AnaliseMaterializacaoControle:
    controle = obter_controle_materializacao(db)
    controle.mode = "paused"
    controle.reason = reason
    controle.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(controle)
    return controle


def retomar_controle_materializacao(db: Session) -> AnaliseMaterializacaoControle:
    from app.services.analise_matriz_projection import signal_projection_dispatch

    controle = obter_controle_materializacao(db)
    controle.mode = "auto"
    controle.reason = None
    controle.updated_at = datetime.now(UTC)
    db.commit()
    signal_projection_dispatch()
    db.refresh(controle)
    return controle


def _registrar_recovery_state_campanha(
    campanha: AnaliseMaterializacaoCampanha,
    *,
    recovery_state: str,
    reason_code: str,
    action: str,
    checked_at: datetime,
) -> None:
    campanha.summary = {
        **(campanha.summary or {}),
        "recovery_state": recovery_state,
        "last_recovery_check_at": checked_at.isoformat(),
        "last_recovery_action": action,
        "last_recovery_reason_code": reason_code,
    }
    campanha.updated_at = checked_at


def _timestamp_iso_em_summary(summary: dict[str, Any] | None, key: str) -> datetime | None:
    if not isinstance(summary, dict):
        return None
    raw_value = summary.get(key)
    if not isinstance(raw_value, str):
        return None
    try:
        return _coerce_utc_datetime(datetime.fromisoformat(raw_value))
    except ValueError:
        return None


def campanha_tem_requeue_em_transito(
    campanha: AnaliseMaterializacaoCampanha,
    *,
    now: datetime | None = None,
) -> bool:
    summary = campanha.summary if isinstance(campanha.summary, dict) else None
    if not isinstance(summary, dict):
        return False
    if summary.get("recovery_state") != "requeued":
        return False
    action = summary.get("last_recovery_action")
    if action not in {"requeued", "recovered_and_requeued", "worker_recovered_and_requeued"}:
        return False
    checked_at = _timestamp_iso_em_summary(summary, "last_recovery_check_at")
    if checked_at is None:
        return False
    reference_time = now or datetime.now(UTC)
    grace_seconds = max(
        _settings.analise_materializacao_pending_recovery_min_age_seconds,
        _settings.analise_materializacao_recovery_sweep_seconds,
    )
    return (reference_time - checked_at).total_seconds() < grace_seconds


def _persistir_summary_recuperacao_pendente_controle(
    db: Session,
    *,
    summary: dict[str, Any],
    reference_time: datetime,
) -> None:
    controle = obter_controle_materializacao(db)
    controle.summary = {
        **(controle.summary or {}),
        "pending_recovery": {
            **summary,
            "triggered_at": reference_time.isoformat(),
        },
    }
    controle.updated_at = reference_time
    db.commit()


def classificar_recuperacao_materializacao_campanha(
    db: Session,
    campanha: AnaliseMaterializacaoCampanha,
    *,
    now: datetime | None = None,
) -> MaterializacaoReativacaoClassificacao:
    reference_time = now or datetime.now(UTC)
    _recalcular_materializacao_campanha(db, campanha)
    active_chunk = obter_chunk_ativo_campanha(db, campanha.id)
    stale_chunk_count = len(obter_chunks_stale_ativos(db, campanha_id=campanha.id))
    running_execution_count = int(
        db.scalar(
            select(func.count(AnaliseMaterializacaoExecucao.id)).where(
                AnaliseMaterializacaoExecucao.campanha_id == campanha.id,
                AnaliseMaterializacaoExecucao.status == "running",
            )
        )
        or 0
    )
    created_at = _coerce_utc_datetime(campanha.created_at)
    age_seconds = max(0, int((reference_time - created_at).total_seconds())) if created_at else None
    if campanha.pending_items <= 0:
        return MaterializacaoReativacaoClassificacao(
            reason_code="NO_PENDING_ITEMS",
            recoverable=False,
            active_chunk_id=str(active_chunk.id) if active_chunk is not None else None,
            stale_chunk_count=stale_chunk_count,
            running_execution_count=running_execution_count,
            age_seconds=age_seconds,
        )
    if stale_chunk_count > 0:
        return MaterializacaoReativacaoClassificacao(
            reason_code="STALE_CHUNK",
            recoverable=True,
            active_chunk_id=str(active_chunk.id) if active_chunk is not None else None,
            stale_chunk_count=stale_chunk_count,
            running_execution_count=running_execution_count,
            age_seconds=age_seconds,
        )
    if campanha.status != "pending":
        return MaterializacaoReativacaoClassificacao(
            reason_code="NOT_PENDING",
            recoverable=False,
            active_chunk_id=str(active_chunk.id) if active_chunk is not None else None,
            stale_chunk_count=stale_chunk_count,
            running_execution_count=running_execution_count,
            age_seconds=age_seconds,
        )
    if active_chunk is not None or campanha.running_items > 0 or running_execution_count > 0:
        return MaterializacaoReativacaoClassificacao(
            reason_code="CHUNK_IN_PROGRESS",
            recoverable=False,
            active_chunk_id=str(active_chunk.id) if active_chunk is not None else None,
            stale_chunk_count=stale_chunk_count,
            running_execution_count=running_execution_count,
            age_seconds=age_seconds,
        )

    gate = obter_estado_gate_materializacao(db)
    if gate.status == "red":
        return MaterializacaoReativacaoClassificacao(
            reason_code="WAITING_FOR_GATE",
            recoverable=False,
            active_chunk_id=None,
            stale_chunk_count=stale_chunk_count,
            running_execution_count=running_execution_count,
            age_seconds=age_seconds,
        )

    running_campaigns = int(
        db.scalar(
            select(func.count(AnaliseMaterializacaoCampanha.id)).where(
                AnaliseMaterializacaoCampanha.status == "running",
                AnaliseMaterializacaoCampanha.id != campanha.id,
            )
        )
        or 0
    )
    if running_campaigns >= _settings.analise_materializacao_max_active_campaigns:
        return MaterializacaoReativacaoClassificacao(
            reason_code="WAITING_FOR_SLOT",
            recoverable=False,
            active_chunk_id=None,
            stale_chunk_count=stale_chunk_count,
            running_execution_count=running_execution_count,
            age_seconds=age_seconds,
        )

    return MaterializacaoReativacaoClassificacao(
        reason_code="PENDING_UNDISPATCHED",
        recoverable=True,
        active_chunk_id=None,
        stale_chunk_count=stale_chunk_count,
        running_execution_count=running_execution_count,
        age_seconds=age_seconds,
    )


def reativar_materializacao_campanha(
    db: Session,
    campanha_id: uuid.UUID,
) -> MaterializacaoReativacaoResultado:
    reference_time = datetime.now(UTC)
    campanha = db.get(AnaliseMaterializacaoCampanha, campanha_id)
    if campanha is None:
        return MaterializacaoReativacaoResultado(
            status="rejected",
            reason_code="CAMPAIGN_NOT_FOUND",
            affected_campaigns=(),
            requeued_campaigns=(),
            recovered_chunks=0,
            recovered_items=0,
            dispatcher_enqueued=False,
            triggered_at=reference_time,
        )

    classificacao = classificar_recuperacao_materializacao_campanha(
        db,
        campanha,
        now=reference_time,
    )

    if classificacao.reason_code == "STALE_CHUNK":
        recuperacao = recuperar_chunks_materializacao_stale(db, campanha_id=campanha.id)
        campanha = db.get(AnaliseMaterializacaoCampanha, campanha.id)
        if campanha is not None:
            _registrar_recovery_state_campanha(
                campanha,
                recovery_state="requeued",
                reason_code="STALE_CHUNK",
                action="recovered_and_requeued",
                checked_at=reference_time,
            )
            db.commit()
        return MaterializacaoReativacaoResultado(
            status="recovered",
            reason_code="STALE_CHUNK",
            affected_campaigns=recuperacao.affected_campaigns,
            requeued_campaigns=recuperacao.affected_campaigns,
            recovered_chunks=recuperacao.recovered_chunks,
            recovered_items=recuperacao.recovered_items,
            dispatcher_enqueued=bool(recuperacao.affected_campaigns),
            triggered_at=reference_time,
        )

    if classificacao.reason_code == "PENDING_UNDISPATCHED":
        campanha = db.get(AnaliseMaterializacaoCampanha, campanha.id)
        if campanha is not None:
            _registrar_recovery_state_campanha(
                campanha,
                recovery_state="requeued",
                reason_code="PENDING_UNDISPATCHED",
                action="requeued",
                checked_at=reference_time,
            )
            db.commit()
        return MaterializacaoReativacaoResultado(
            status="triggered",
            reason_code="PENDING_UNDISPATCHED",
            affected_campaigns=(str(campanha_id),),
            requeued_campaigns=(str(campanha_id),),
            recovered_chunks=0,
            recovered_items=0,
            dispatcher_enqueued=True,
            triggered_at=reference_time,
        )

    campanha = db.get(AnaliseMaterializacaoCampanha, campanha.id)
    if campanha is not None:
        _registrar_recovery_state_campanha(
            campanha,
            recovery_state="blocked" if classificacao.reason_code in {"WAITING_FOR_GATE", "WAITING_FOR_SLOT", "CHUNK_IN_PROGRESS"} else "noop",
            reason_code=classificacao.reason_code,
            action="noop",
            checked_at=reference_time,
        )
        db.commit()
    return MaterializacaoReativacaoResultado(
        status="noop",
        reason_code=classificacao.reason_code,
        affected_campaigns=(str(campanha_id),),
        requeued_campaigns=(),
        recovered_chunks=0,
        recovered_items=0,
        dispatcher_enqueued=False,
        triggered_at=reference_time,
    )


def recuperar_materializacao_pendente(
    db: Session,
    *,
    max_campaigns: int | None = None,
    max_requeues: int | None = None,
    min_age_seconds: int | None = None,
) -> MaterializacaoReativacaoSweepResultado:
    reference_time = datetime.now(UTC)
    if not _settings.analise_materializacao_pending_recovery_enabled:
        summary = {
            "status": "noop",
            "reason_code": "PENDING_RECOVERY_DISABLED",
            "affected_campaigns": [],
            "requeued_campaigns": [],
            "recovered_chunks": 0,
            "recovered_items": 0,
            "dispatcher_enqueued": False,
            "scanned_campaigns": 0,
            "recoverable_campaigns": 0,
        }
        _persistir_summary_recuperacao_pendente_controle(db, summary=summary, reference_time=reference_time)
        return MaterializacaoReativacaoSweepResultado(
            status="noop",
            reason_code="PENDING_RECOVERY_DISABLED",
            affected_campaigns=(),
            requeued_campaigns=(),
            recovered_chunks=0,
            recovered_items=0,
            dispatcher_enqueued=False,
            triggered_at=reference_time,
            scanned_campaigns=0,
            recoverable_campaigns=0,
        )

    limit = max_campaigns or _settings.analise_materializacao_pending_recovery_max_campaigns
    requeue_limit = max_requeues or _settings.analise_materializacao_pending_recovery_max_requeues
    threshold = (
        _settings.analise_materializacao_pending_recovery_min_age_seconds
        if min_age_seconds is None
        else min_age_seconds
    )
    pending_campaigns = list(
        db.scalars(
            select(AnaliseMaterializacaoCampanha)
            .where(AnaliseMaterializacaoCampanha.status == "pending")
            .order_by(AnaliseMaterializacaoCampanha.created_at.asc())
            .limit(limit)
        ).all()
    )
    affected_campaigns: list[str] = []
    requeued_campaigns: list[str] = []
    recovered_chunks = 0
    recovered_items = 0
    recoverable_campaigns = 0

    for campanha in pending_campaigns:
        if len(requeued_campaigns) >= requeue_limit:
            break
        classificacao = classificar_recuperacao_materializacao_campanha(
            db,
            campanha,
            now=reference_time,
        )
        if classificacao.reason_code == "STALE_CHUNK" or (
            classificacao.reason_code == "PENDING_UNDISPATCHED"
            and (classificacao.age_seconds or 0) >= threshold
        ):
            recoverable_campaigns += 1
        if classificacao.reason_code == "PENDING_UNDISPATCHED" and (classificacao.age_seconds or 0) < threshold:
            _registrar_recovery_state_campanha(
                campanha,
                recovery_state="pending_threshold",
                reason_code="PENDING_UNDISPATCHED",
                action="sweep_threshold_skip",
                checked_at=reference_time,
            )
            continue
        if classificacao.reason_code not in {"PENDING_UNDISPATCHED", "STALE_CHUNK"}:
            _registrar_recovery_state_campanha(
                campanha,
                recovery_state="blocked" if classificacao.reason_code in {"WAITING_FOR_GATE", "WAITING_FOR_SLOT", "CHUNK_IN_PROGRESS"} else "noop",
                reason_code=classificacao.reason_code,
                action="sweep_noop",
                checked_at=reference_time,
            )
            continue
        resultado = reativar_materializacao_campanha(
            db,
            campanha.id,
        )
        affected_campaigns.extend(resultado.affected_campaigns)
        requeued_campaigns.extend(resultado.requeued_campaigns)
        recovered_chunks += resultado.recovered_chunks
        recovered_items += resultado.recovered_items

    db.commit()
    affected_unique = tuple(sorted(set(affected_campaigns)))
    requeued_unique = tuple(sorted(set(requeued_campaigns)))
    status = "recovered" if recovered_chunks > 0 else ("triggered" if requeued_unique else "noop")
    reason_code = "STALE_CHUNK" if recovered_chunks > 0 else ("PENDING_UNDISPATCHED" if requeued_unique else "NO_PENDING_ITEMS")
    summary = {
        "status": status,
        "reason_code": reason_code,
        "affected_campaigns": list(affected_unique),
        "requeued_campaigns": list(requeued_unique),
        "recovered_chunks": recovered_chunks,
        "recovered_items": recovered_items,
        "dispatcher_enqueued": bool(requeued_unique),
        "scanned_campaigns": len(pending_campaigns),
        "recoverable_campaigns": recoverable_campaigns,
    }
    _persistir_summary_recuperacao_pendente_controle(db, summary=summary, reference_time=reference_time)
    return MaterializacaoReativacaoSweepResultado(
        status=status,
        reason_code=reason_code,
        affected_campaigns=affected_unique,
        requeued_campaigns=requeued_unique,
        recovered_chunks=recovered_chunks,
        recovered_items=recovered_items,
        dispatcher_enqueued=bool(requeued_unique),
        triggered_at=reference_time,
        scanned_campaigns=len(pending_campaigns),
        recoverable_campaigns=recoverable_campaigns,
    )


def obter_estado_gate_materializacao(db: Session) -> MaterializacaoGateState:
    controle = obter_controle_materializacao(db)
    if not _settings.analise_materializacao_gate_enabled:
        return MaterializacaoGateState(
            status="green",
            reason_code="GATE_DISABLED",
            gate_enabled=False,
            manual_control=cast(Literal["auto", "paused"], controle.mode),
            manual_reason=controle.reason,
            blocking_ingestions=0,
            pending_ingestions=0,
            next_check_at=None,
            blockers=(),
        )

    if controle.mode == "paused":
        return MaterializacaoGateState(
            status="red",
            reason_code="MANUAL_PAUSE",
            gate_enabled=True,
            manual_control="paused",
            manual_reason=controle.reason,
            blocking_ingestions=0,
            pending_ingestions=0,
            next_check_at=datetime.now(UTC) + timedelta(seconds=_settings.analise_materializacao_gate_poll_seconds),
            blockers=(),
        )

    allowed_blocking_statuses = {"agendada", "em_execucao", "aguardando_ingestao"}
    blocking_statuses = _settings.parse_csv_set(_settings.analise_materializacao_blocking_sync_statuses)
    effective_blocking_statuses = blocking_statuses.intersection(allowed_blocking_statuses) or allowed_blocking_statuses
    blocker_rows = db.execute(
        select(
            ExecucaoSincronizacao.tipo_fonte,
            ExecucaoSincronizacao.id,
            IngestionRun.id,
            ExecucaoSincronizacao.ano,
            ExecucaoSincronizacao.status,
            IngestionRun.phase,
            func.coalesce(IngestionRun.started_at, ExecucaoSincronizacao.iniciada_em),
        )
        .select_from(ExecucaoSincronizacao)
        .outerjoin(IngestionRun, IngestionRun.execucao_sincronizacao_id == ExecucaoSincronizacao.id)
        .where(ExecucaoSincronizacao.status.in_(effective_blocking_statuses))
        .order_by(func.coalesce(IngestionRun.started_at, ExecucaoSincronizacao.iniciada_em).asc())
        .limit(10)
    ).all()
    blocking_ingestions = int(
        db.scalar(
            select(func.count(ExecucaoSincronizacao.id)).where(
                ExecucaoSincronizacao.status.in_(effective_blocking_statuses)
            )
        )
        or 0
    )
    pending_ingestions = int(
        db.scalar(
            select(func.count(ExecucaoSincronizacao.id)).where(ExecucaoSincronizacao.status == "aguardando_ingestao")
        )
        or 0
    )
    blockers = tuple(
        MaterializacaoGateBlocker(
            source_type=row[0],
            execution_id=str(row[1]) if row[1] is not None else None,
            run_id=str(row[2]) if row[2] is not None else None,
            year=row[3],
            status=row[4],
            phase=row[5],
            started_at=row[6],
        )
        for row in blocker_rows
    )
    if blocking_ingestions > 0:
        return MaterializacaoGateState(
            status="red",
            reason_code="INGESTION_ACTIVE",
            gate_enabled=True,
            manual_control="auto",
            manual_reason=controle.reason,
            blocking_ingestions=blocking_ingestions,
            pending_ingestions=pending_ingestions,
            next_check_at=datetime.now(UTC) + timedelta(seconds=_settings.analise_materializacao_gate_poll_seconds),
            blockers=blockers,
        )
    return MaterializacaoGateState(
        status="green",
        reason_code="NO_BLOCKERS",
        gate_enabled=True,
        manual_control="auto",
        manual_reason=controle.reason,
        blocking_ingestions=0,
        pending_ingestions=pending_ingestions,
        next_check_at=None,
        blockers=blockers,
    )


def _lease_expires_at_from(now: datetime) -> datetime:
    return now + timedelta(seconds=_settings.analise_materializacao_chunk_lease_seconds)


def _stale_cutoff(now: datetime | None = None) -> datetime:
    reference = now or datetime.now(UTC)
    return reference - timedelta(seconds=_settings.analise_materializacao_stale_grace_seconds)


def limite_chunks_ativos_global() -> int:
    configured_limit = _settings.analise_materializacao_max_active_chunks
    if configured_limit > 0:
        return configured_limit
    return max(
        1,
        _settings.analise_materializacao_worker_replicas
        * _settings.analise_materializacao_worker_concurrency,
    )


def _coerce_utc_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def listar_chunks_campanha(
    db: Session,
    campanha_id: uuid.UUID,
    *,
    statuses: set[str] | None = None,
) -> list[AnaliseMaterializacaoChunkExecucao]:
    stmt = (
        select(AnaliseMaterializacaoChunkExecucao)
        .where(AnaliseMaterializacaoChunkExecucao.campanha_id == campanha_id)
        .order_by(AnaliseMaterializacaoChunkExecucao.created_at.desc())
    )
    if statuses:
        stmt = stmt.where(AnaliseMaterializacaoChunkExecucao.status.in_(statuses))
    return list(db.scalars(stmt).all())


def obter_chunk_ativo_campanha(
    db: Session,
    campanha_id: uuid.UUID,
) -> AnaliseMaterializacaoChunkExecucao | None:
    now = datetime.now(UTC)
    return db.scalar(
        select(AnaliseMaterializacaoChunkExecucao)
        .where(
            AnaliseMaterializacaoChunkExecucao.campanha_id == campanha_id,
            AnaliseMaterializacaoChunkExecucao.status.in_(_MATERIALIZACAO_ACTIVE_CHUNK_STATUSES),
            or_(
                AnaliseMaterializacaoChunkExecucao.lease_expires_at.is_(None),
                AnaliseMaterializacaoChunkExecucao.lease_expires_at >= now,
            ),
        )
        .order_by(AnaliseMaterializacaoChunkExecucao.created_at.desc())
        .limit(1)
    )


def listar_chunks_ativos_campanha(
    db: Session,
    campanha_id: uuid.UUID,
    *,
    limit: int | None = None,
) -> list[AnaliseMaterializacaoChunkExecucao]:
    now = datetime.now(UTC)
    queued_timeout_cutoff = now - timedelta(seconds=_settings.analise_materializacao_queued_chunk_timeout_seconds)
    stmt = (
        select(AnaliseMaterializacaoChunkExecucao)
        .where(
            AnaliseMaterializacaoChunkExecucao.campanha_id == campanha_id,
            AnaliseMaterializacaoChunkExecucao.status.in_(("queued", "running")),
            or_(
                and_(
                    AnaliseMaterializacaoChunkExecucao.status == "queued",
                    AnaliseMaterializacaoChunkExecucao.created_at >= queued_timeout_cutoff,
                ),
                and_(
                    AnaliseMaterializacaoChunkExecucao.status == "running",
                    or_(
                        AnaliseMaterializacaoChunkExecucao.lease_expires_at.is_(None),
                        AnaliseMaterializacaoChunkExecucao.lease_expires_at >= _stale_cutoff(now),
                    ),
                ),
            ),
        )
        .order_by(AnaliseMaterializacaoChunkExecucao.created_at.asc())
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(db.scalars(stmt).all())


def contar_chunks_ativos_campanha(db: Session, campanha_id: uuid.UUID) -> int:
    return len(listar_chunks_ativos_campanha(db, campanha_id))


def contar_chunks_ativos_global(db: Session) -> int:
    now = datetime.now(UTC)
    queued_timeout_cutoff = now - timedelta(seconds=_settings.analise_materializacao_queued_chunk_timeout_seconds)
    return int(
        db.scalar(
            select(func.count(AnaliseMaterializacaoChunkExecucao.id)).where(
                AnaliseMaterializacaoChunkExecucao.status.in_(("queued", "running")),
                or_(
                    and_(
                        AnaliseMaterializacaoChunkExecucao.status == "queued",
                        AnaliseMaterializacaoChunkExecucao.created_at >= queued_timeout_cutoff,
                    ),
                    and_(
                        AnaliseMaterializacaoChunkExecucao.status == "running",
                        or_(
                            AnaliseMaterializacaoChunkExecucao.lease_expires_at.is_(None),
                            AnaliseMaterializacaoChunkExecucao.lease_expires_at >= _stale_cutoff(now),
                        ),
                    ),
                ),
            )
        )
        or 0
    )


def contar_chunks_stale_campanha(db: Session, campanha_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count(AnaliseMaterializacaoChunkExecucao.id)).where(
                AnaliseMaterializacaoChunkExecucao.campanha_id == campanha_id,
                AnaliseMaterializacaoChunkExecucao.status == "stale",
            )
        )
        or 0
    )



def obter_chunks_stale_ativos(
    db: Session,
    *,
    campanha_id: uuid.UUID | None = None,
    chunk_execucao_id: uuid.UUID | None = None,
    limit: int | None = None,
) -> list[AnaliseMaterializacaoChunkExecucao]:
    now = datetime.now(UTC)
    queued_timeout_cutoff = now - timedelta(seconds=_settings.analise_materializacao_queued_chunk_timeout_seconds)
    stmt = select(AnaliseMaterializacaoChunkExecucao).where(
        or_(
            and_(
                AnaliseMaterializacaoChunkExecucao.status == "queued",
                AnaliseMaterializacaoChunkExecucao.created_at < queued_timeout_cutoff,
            ),
            and_(
                AnaliseMaterializacaoChunkExecucao.status == "running",
                AnaliseMaterializacaoChunkExecucao.lease_expires_at.is_not(None),
                AnaliseMaterializacaoChunkExecucao.lease_expires_at < _stale_cutoff(now),
            ),
        )
    )
    if campanha_id is not None:
        stmt = stmt.where(AnaliseMaterializacaoChunkExecucao.campanha_id == campanha_id)
    if chunk_execucao_id is not None:
        stmt = stmt.where(AnaliseMaterializacaoChunkExecucao.id == chunk_execucao_id)
    stmt = stmt.order_by(AnaliseMaterializacaoChunkExecucao.lease_expires_at.asc())
    if limit is not None:
        stmt = stmt.limit(limit)
    stmt = stmt.with_for_update(skip_locked=True)
    return list(db.scalars(stmt).all())


def criar_materializacao_campanha(
    db: Session,
    *,
    codigos_cvm: Sequence[int],
    source: str,
    source_execucao_id: str | None = None,
    chunk_size: int | None = None,
    incluir_canceladas: bool = False,
) -> AnaliseMaterializacaoCampanha:
    campanha = AnaliseMaterializacaoCampanha(
        source=source,
        source_execucao_id=uuid.UUID(source_execucao_id) if source_execucao_id else None,
        status="pending",
        chunk_size=chunk_size or _settings.analise_materializacao_chunk_size,
        summary={},
    )
    db.add(campanha)
    db.flush()

    codigos_solicitados = sorted(set(codigos_cvm))
    companhias = {
        item.codigo_cvm: item
        for item in db.scalars(
            select(Companhia)
            .where(Companhia.codigo_cvm.in_(codigos_solicitados))
            .execution_options(populate_existing=True)
        ).all()
        if item.codigo_cvm is not None
    }
    codigos_elegiveis = {
        codigo_cvm
        for codigo_cvm in codigos_solicitados
        if codigo_cvm in companhias and _companhia_tem_registro_ativo(companhias[codigo_cvm])
    }
    codigos_excluidos = set(codigos_solicitados) - codigos_elegiveis
    excluidas_por_situacao: dict[str, int] = defaultdict(int)
    for codigo_cvm in codigos_excluidos:
        companhia = companhias.get(codigo_cvm)
        situacao = (
            (companhia.situacao_registro or "").strip().upper() or "SEM_SITUACAO"
            if companhia is not None
            else "SEM_CADASTRO"
        )
        excluidas_por_situacao[situacao] += 1
    invalidated_from_por_codigo = _invalidated_from_por_codigo_cvm(
        db,
        codigos_cvm=sorted(codigos_elegiveis),
        source_execucao_id=source_execucao_id,
    )
    campanha.summary = {
        **(campanha.summary or {}),
        "selection": {
            "requested_codigo_cvm_count": len(codigos_solicitados),
            "eligible_codigo_cvm_count": len(codigos_elegiveis),
            "excluded_non_active_codigo_cvm_count": len(codigos_excluidos),
            "excluded_non_active_by_situacao_registro": dict(sorted(excluidas_por_situacao.items())),
            "selection_policy": "situacao_registro=ATIVO",
            "legacy_incluir_canceladas_ignored": incluir_canceladas,
        },
    }
    itens: list[AnaliseMaterializacaoCampanhaItem] = []
    ordem = 0
    for codigo_cvm in sorted(codigos_elegiveis):
        companhia = companhias.get(codigo_cvm)
        for escopo in ("consolidated", "individual"):
            ordem += 1
            active_item = db.scalar(
                select(AnaliseMaterializacaoCampanhaItem.id)
                .join(
                    AnaliseMaterializacaoCampanha,
                    AnaliseMaterializacaoCampanha.id == AnaliseMaterializacaoCampanhaItem.campanha_id,
                )
                .where(
                    AnaliseMaterializacaoCampanhaItem.codigo_cvm == codigo_cvm,
                    AnaliseMaterializacaoCampanhaItem.escopo == escopo,
                    AnaliseMaterializacaoCampanhaItem.status.in_(_MATERIALIZACAO_ACTIVE_ITEM_STATUSES),
                    AnaliseMaterializacaoCampanha.status.in_(_MATERIALIZACAO_ACTIVE_CAMPAIGN_STATUSES),
                )
                .limit(1)
            )
            if active_item is not None:
                itens.append(
                    AnaliseMaterializacaoCampanhaItem(
                        campanha_id=campanha.id,
                        codigo_cvm=codigo_cvm,
                        companhia_id=companhia.id if companhia is not None else None,
                        escopo=escopo,
                        status="skipped",
                        ordem=ordem,
                        attempts=0,
                        invalidated_from=invalidated_from_por_codigo.get(codigo_cvm),
                        reason="ALREADY_COVERED_BY_ACTIVE_CAMPAIGN",
                        last_error=f"Ja existe trabalho ativo para codigo_cvm={codigo_cvm} escopo={escopo}.",
                        finished_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                )
                continue
            itens.append(
                AnaliseMaterializacaoCampanhaItem(
                    campanha_id=campanha.id,
                    codigo_cvm=codigo_cvm,
                    companhia_id=companhia.id if companhia is not None else None,
                    escopo=escopo,
                    status="pending",
                    ordem=ordem,
                    attempts=0,
                    invalidated_from=invalidated_from_por_codigo.get(codigo_cvm),
                    updated_at=datetime.now(UTC),
                )
            )
    db.add_all(itens)
    db.flush()
    _recalcular_materializacao_campanha(db, campanha)
    db.commit()
    db.refresh(campanha)
    return campanha


def claim_materializacao_campanha_chunk(
    db: Session,
    campanha_id: uuid.UUID,
    *,
    chunk_size: int,
) -> tuple[AnaliseMaterializacaoChunkExecucao, list[AnaliseMaterializacaoCampanhaItem]] | None:
    claimed = claim_materializacao_campanha_chunks(
        db,
        campanha_id,
        chunk_size=chunk_size,
        max_chunks=1,
    )
    if not claimed:
        return None
    return claimed[0]


def claim_materializacao_campanha_chunks(
    db: Session,
    campanha_id: uuid.UUID,
    *,
    chunk_size: int,
    max_chunks: int,
) -> list[tuple[AnaliseMaterializacaoChunkExecucao, list[AnaliseMaterializacaoCampanhaItem]]]:
    if max_chunks <= 0:
        return []
    now = datetime.now(UTC)
    # Todas as campanhas reservam sob a mesma linha de controle para serializar o limite global.
    obter_controle_materializacao(db)
    controle = db.scalar(
        select(AnaliseMaterializacaoControle)
        .where(AnaliseMaterializacaoControle.id == 1)
        .with_for_update()
    )
    if controle is None:
        return []
    campanha = db.scalar(
        select(AnaliseMaterializacaoCampanha)
        .where(AnaliseMaterializacaoCampanha.id == campanha_id)
        .with_for_update()
    )
    if campanha is None:
        return []
    active_campaigns = int(
        db.scalar(
            select(func.count(AnaliseMaterializacaoCampanha.id)).where(
                AnaliseMaterializacaoCampanha.status == "running",
                AnaliseMaterializacaoCampanha.id != campanha_id,
            )
        )
        or 0
    )
    if campanha.status != "running" and active_campaigns >= _settings.analise_materializacao_max_active_campaigns:
        return []
    global_capacity = limite_chunks_ativos_global()
    global_active_chunks = contar_chunks_ativos_global(db)
    campaign_active_chunks = contar_chunks_ativos_campanha(db, campanha_id)
    available_chunk_slots = min(
        max(0, global_capacity - global_active_chunks),
        max(0, max_chunks - campaign_active_chunks),
    )
    if available_chunk_slots <= 0:
        return []
    claimed_chunks: list[tuple[AnaliseMaterializacaoChunkExecucao, list[AnaliseMaterializacaoCampanhaItem]]] = []
    for _ in range(available_chunk_slots):
        item_ids = list(
            db.scalars(
                select(AnaliseMaterializacaoCampanhaItem.id)
                .where(
                    AnaliseMaterializacaoCampanhaItem.campanha_id == campanha_id,
                    AnaliseMaterializacaoCampanhaItem.status == "pending",
                )
                .order_by(AnaliseMaterializacaoCampanhaItem.ordem.asc(), AnaliseMaterializacaoCampanhaItem.created_at.asc())
                .limit(chunk_size)
                .with_for_update(skip_locked=True)
            ).all()
        )
        if not item_ids:
            break
        items = list(
            db.scalars(
                select(AnaliseMaterializacaoCampanhaItem)
                .where(AnaliseMaterializacaoCampanhaItem.id.in_(item_ids))
                .order_by(AnaliseMaterializacaoCampanhaItem.ordem.asc(), AnaliseMaterializacaoCampanhaItem.created_at.asc())
            ).all()
        )
        chunk = AnaliseMaterializacaoChunkExecucao(
            campanha_id=campanha_id,
            status="queued",
            lease_expires_at=_lease_expires_at_from(now),
            heartbeat_at=now,
            item_count=len(items),
            processed_items=0,
            success_items=0,
            failed_items=0,
            summary={},
            updated_at=now,
        )
        db.add(chunk)
        db.flush()
        for item in items:
            item.status = "running"
            item.enqueued_at = now
            item.chunk_execucao_id = chunk.id
            item.reason = None
            item.updated_at = now
        db.flush()
        claimed_chunks.append((chunk, items))

    if not claimed_chunks:
        return []
    campanha.started_at = campanha.started_at or now
    campanha.updated_at = now
    campanha.status = "running"
    db.flush()
    _recalcular_materializacao_campanha(db, campanha)
    db.flush()
    db.commit()
    for chunk, _items in claimed_chunks:
        db.refresh(chunk)
    return claimed_chunks


def renovar_chunk_execucao_lease(
    db: Session,
    chunk: AnaliseMaterializacaoChunkExecucao,
    *,
    lease_owner: str | None = None,
) -> bool:
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "heartbeat_at": now,
        "lease_expires_at": _lease_expires_at_from(now),
        "updated_at": now,
    }
    if lease_owner is not None:
        values["lease_owner"] = lease_owner
    conditions = [
        AnaliseMaterializacaoChunkExecucao.id == chunk.id,
        AnaliseMaterializacaoChunkExecucao.status == "running",
    ]
    if lease_owner is not None:
        conditions.append(AnaliseMaterializacaoChunkExecucao.lease_owner == lease_owner)
    result = cast(
        CursorResult[Any],
        db.execute(update(AnaliseMaterializacaoChunkExecucao).where(*conditions).values(**values)),
    )
    if result.rowcount != 1:
        db.rollback()
        db.refresh(chunk)
        return False
    chunk.heartbeat_at = now
    chunk.lease_expires_at = _lease_expires_at_from(now)
    chunk.updated_at = now
    if lease_owner is not None:
        chunk.lease_owner = lease_owner
    db.flush()
    return True


def iniciar_chunk_execucao(
    db: Session,
    chunk: AnaliseMaterializacaoChunkExecucao,
    *,
    lease_owner: str | None,
) -> bool:
    now = datetime.now(UTC)
    result = cast(
        CursorResult[Any],
        db.execute(
            update(AnaliseMaterializacaoChunkExecucao)
            .where(
                AnaliseMaterializacaoChunkExecucao.id == chunk.id,
                AnaliseMaterializacaoChunkExecucao.status == "queued",
            )
            .values(
                status="running",
                started_at=now,
                heartbeat_at=now,
                lease_expires_at=_lease_expires_at_from(now),
                lease_owner=lease_owner,
                updated_at=now,
            )
        ),
    )
    if result.rowcount != 1:
        db.rollback()
        return False
    db.commit()
    db.refresh(chunk)
    return True


def registrar_progresso_chunk_execucao(
    db: Session,
    chunk: AnaliseMaterializacaoChunkExecucao,
    *,
    lease_owner: str | None,
    processed_items: int,
    success_items: int,
    failed_items: int,
    skipped_items: int = 0,
) -> bool:
    chunk.processed_items = processed_items
    chunk.success_items = success_items
    chunk.failed_items = failed_items
    chunk.summary = {
        **(chunk.summary or {}),
        "processed_items": processed_items,
        "success_items": success_items,
        "failed_items": failed_items,
        "skipped_items": skipped_items,
    }
    if not renovar_chunk_execucao_lease(db, chunk, lease_owner=lease_owner):
        return False
    db.commit()
    db.refresh(chunk)
    return True


def finalizar_chunk_execucao(
    db: Session,
    chunk: AnaliseMaterializacaoChunkExecucao,
    *,
    status: Literal["success", "failed", "stale", "cancelled"],
    processed_items: int,
    success_items: int,
    failed_items: int,
    skipped_items: int = 0,
    summary: dict[str, Any] | None = None,
) -> AnaliseMaterializacaoChunkExecucao:
    finished_at = datetime.now(UTC)
    allowed_statuses = ("stale",) if status == "stale" else ("queued", "running") if status == "cancelled" else ("running",)
    claimed = cast(
        CursorResult[Any],
        db.execute(
            update(AnaliseMaterializacaoChunkExecucao)
            .where(
                AnaliseMaterializacaoChunkExecucao.id == chunk.id,
                AnaliseMaterializacaoChunkExecucao.status.in_(allowed_statuses),
            )
            .values(status=status)
        ),
    )
    if claimed.rowcount != 1:
        db.rollback()
        db.refresh(chunk)
        return chunk
    chunk.status = status
    chunk.processed_items = processed_items
    chunk.success_items = success_items
    chunk.failed_items = failed_items
    chunk.finished_at = finished_at
    chunk.updated_at = finished_at
    chunk.heartbeat_at = finished_at
    chunk.lease_expires_at = finished_at
    chunk.summary = {
        **(chunk.summary or {}),
        **(summary or {}),
        "processed_items": processed_items,
        "success_items": success_items,
        "failed_items": failed_items,
        "skipped_items": skipped_items,
    }
    db.commit()
    db.refresh(chunk)
    return chunk


def reverter_itens_materializacao_para_pending(
    db: Session,
    item_ids: Sequence[uuid.UUID],
    *,
    reason: str,
) -> list[AnaliseMaterializacaoCampanhaItem]:
    if not item_ids:
        return []
    items = list(
        db.scalars(
            select(AnaliseMaterializacaoCampanhaItem)
            .where(AnaliseMaterializacaoCampanhaItem.id.in_(list(item_ids)))
            .order_by(AnaliseMaterializacaoCampanhaItem.ordem.asc(), AnaliseMaterializacaoCampanhaItem.created_at.asc())
        ).all()
    )
    now = datetime.now(UTC)
    campanhas_afetadas: set[uuid.UUID] = set()
    for item in items:
        item.status = "pending"
        item.reason = reason
        item.last_error = None
        item.updated_at = now
        item.enqueued_at = None
        item.started_at = None
        item.finished_at = None
        item.chunk_execucao_id = None
        campanhas_afetadas.add(item.campanha_id)
    for campanha_id in campanhas_afetadas:
        campanha = db.get(AnaliseMaterializacaoCampanha, campanha_id)
        if campanha is not None:
            campanha.summary = {
                **(campanha.summary or {}),
                "wait_reason": reason,
                "wait_retry_scheduled_in_seconds": _settings.analise_materializacao_gate_poll_seconds,
            }
            _recalcular_materializacao_campanha(db, campanha)
    db.commit()
    return items


def recuperar_chunks_materializacao_stale(
    db: Session,
    *,
    campanha_id: uuid.UUID | None = None,
    chunk_execucao_id: uuid.UUID | None = None,
) -> MaterializacaoRecuperacaoResultado:
    chunks = obter_chunks_stale_ativos(
        db,
        campanha_id=campanha_id,
        chunk_execucao_id=chunk_execucao_id,
    )

    recovered_items = 0
    affected_campaigns: set[str] = set()
    chunk_ids: list[str] = []
    now = datetime.now(UTC)

    for chunk in chunks:
        observed_status = chunk.status
        conditions = [
            AnaliseMaterializacaoChunkExecucao.id == chunk.id,
            AnaliseMaterializacaoChunkExecucao.status == observed_status,
        ]
        if observed_status == "queued":
            conditions.append(AnaliseMaterializacaoChunkExecucao.created_at == chunk.created_at)
        elif chunk.lease_expires_at is None:
            continue
        else:
            conditions.append(AnaliseMaterializacaoChunkExecucao.lease_expires_at == chunk.lease_expires_at)
        claimed_stale = cast(
            CursorResult[Any],
            db.execute(
                update(AnaliseMaterializacaoChunkExecucao)
                .where(*conditions)
                .values(status="stale", updated_at=now)
            ),
        )
        if claimed_stale.rowcount != 1:
            db.rollback()
            continue
        chunk.status = "stale"
        chunk.updated_at = now
        chunk_ids.append(str(chunk.id))
        affected_campaigns.add(str(chunk.campanha_id))
        items = list(
            db.scalars(
                select(AnaliseMaterializacaoCampanhaItem)
                .where(AnaliseMaterializacaoCampanhaItem.chunk_execucao_id == chunk.id)
                .order_by(AnaliseMaterializacaoCampanhaItem.ordem.asc(), AnaliseMaterializacaoCampanhaItem.created_at.asc())
            ).all()
        )
        running_items = [item for item in items if item.status == "running"]
        running_item_ids = [item.id for item in running_items]
        if running_item_ids:
            recovered_items += len(
                reverter_itens_materializacao_para_pending(
                    db,
                    running_item_ids,
                    reason="STALE_CHUNK_RECOVERED",
                )
            )
            running_execucoes = list(
                db.scalars(
                    select(AnaliseMaterializacaoExecucao).where(
                        AnaliseMaterializacaoExecucao.campanha_item_id.in_(running_item_ids),
                        AnaliseMaterializacaoExecucao.status == "running",
                    )
                ).all()
            )
            for execucao in running_execucoes:
                execucao.status = "failed"
                execucao.coverage_complete = False
                execucao.finished_at = now
                execucao.updated_at = now
                execucao.summary = {
                    **(execucao.summary or {}),
                    "error": "stale_chunk_recovered",
                }
            db.commit()
        finalizar_chunk_execucao(
            db,
            chunk,
            status="stale",
            processed_items=chunk.processed_items,
            success_items=chunk.success_items,
            failed_items=chunk.failed_items,
            summary={
                "reason": "STALE_CHUNK_RECOVERED",
                "reason_code": "QUEUE_WAIT_EXPIRED" if observed_status == "queued" else "HEARTBEAT_EXPIRED",
            },
        )
        campanha = db.get(AnaliseMaterializacaoCampanha, chunk.campanha_id)
        if campanha is not None:
            campanha.summary = {
                **(campanha.summary or {}),
                "wait_reason": "STALE_CHUNK_RECOVERED",
                "wait_retry_scheduled_in_seconds": _settings.analise_materializacao_recovery_sweep_seconds,
            }
            _recalcular_materializacao_campanha(db, campanha)
            db.commit()

    # 2. Check for campaigns stuck in running status but having no active chunks
    if chunk_execucao_id is None:
        stmt_camps = select(AnaliseMaterializacaoCampanha).where(
            AnaliseMaterializacaoCampanha.status == "running"
        )
        if campanha_id is not None:
            stmt_camps = stmt_camps.where(AnaliseMaterializacaoCampanha.id == campanha_id)
        
        running_camps = list(db.scalars(stmt_camps).all())
        for camp in running_camps:
            stmt_active_chunks = select(AnaliseMaterializacaoChunkExecucao).where(
                AnaliseMaterializacaoChunkExecucao.campanha_id == camp.id,
                AnaliseMaterializacaoChunkExecucao.status.in_(["running", "queued"])
            )
            active_chunk_count = db.scalar(select(func.count()).select_from(stmt_active_chunks.subquery())) or 0
            
            if active_chunk_count == 0:
                affected_campaigns.add(str(camp.id))
                
                # Check for running items that are stuck (no active chunks)
                stmt_running_items = select(AnaliseMaterializacaoCampanhaItem).where(
                    AnaliseMaterializacaoCampanhaItem.campanha_id == camp.id,
                    AnaliseMaterializacaoCampanhaItem.status == "running"
                )
                stuck_items = list(db.scalars(stmt_running_items).all())
                
                if stuck_items:
                    stuck_item_ids = [item.id for item in stuck_items]
                    recovered_items += len(
                        reverter_itens_materializacao_para_pending(
                            db,
                            stuck_item_ids,
                            reason="STUCK_ITEM_RECOVERED",
                        )
                    )
                    running_execucoes = list(
                        db.scalars(
                            select(AnaliseMaterializacaoExecucao).where(
                                AnaliseMaterializacaoExecucao.campanha_item_id.in_(stuck_item_ids),
                                AnaliseMaterializacaoExecucao.status == "running",
                            )
                        ).all()
                    )
                    for execucao in running_execucoes:
                        execucao.status = "failed"
                        execucao.coverage_complete = False
                        execucao.finished_at = now
                        execucao.updated_at = now
                        execucao.summary = {
                            **(execucao.summary or {}),
                            "error": "stuck_item_recovered",
                        }
                    db.commit()
                
                camp.summary = {
                    **(camp.summary or {}),
                    "wait_reason": "STUCK_CAMPAIGN_RECOVERED",
                    "wait_retry_scheduled_in_seconds": _settings.analise_materializacao_recovery_sweep_seconds,
                }
                _recalcular_materializacao_campanha(db, camp)
                db.commit()

    return MaterializacaoRecuperacaoResultado(
        recovered_chunks=len(chunk_ids),
        recovered_items=recovered_items,
        affected_campaigns=tuple(sorted(affected_campaigns)),
        chunk_ids=tuple(chunk_ids),
    )


def registrar_resultado_materializacao_campanha_item(
    db: Session,
    item: AnaliseMaterializacaoCampanhaItem,
    *,
    status: Literal["success", "failed", "skipped"],
    materializacao_execucao_id: uuid.UUID | None = None,
    last_error: str | None = None,
    reason: str | None = None,
) -> AnaliseMaterializacaoCampanhaItem:
    item.status = status
    item.materializacao_execucao_id = materializacao_execucao_id
    item.last_error = last_error
    item.reason = reason
    item.finished_at = datetime.now(UTC)
    item.updated_at = item.finished_at
    campanha = db.get(AnaliseMaterializacaoCampanha, item.campanha_id)
    if campanha is not None:
        _recalcular_materializacao_campanha(db, campanha)
    db.commit()
    db.refresh(item)
    return item


def materializar_analise_companhia(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    source: str = "manual",
    invalidated_from: date | None = None,
    incluir_canceladas: bool = False,
    campanha_id: uuid.UUID | None = None,
    campanha_item_id: uuid.UUID | None = None,
    chunk_execucao_id: uuid.UUID | None = None,
    queue_name: str | None = None,
    task_id: str | None = None,
    position_in_chunk: int | None = None,
) -> AnaliseMaterializacaoExecucao:
    from app.services.analise_matriz_projection import commit_matrix_generation

    last_commit_time = 0.0

    def atualizar_execucao_progresso(
        *,
        processed_knowledge_dates: int,
        total_knowledge_dates: int,
        current_known_from: date | None,
        context_revisions: int,
        fact_revisions: int,
        force_commit: bool = False,
    ) -> None:
        nonlocal last_commit_time
        now_ts = time.monotonic()
        should_commit = (
            force_commit
            or processed_knowledge_dates == 0
            or processed_knowledge_dates == total_knowledge_dates
            or (now_ts - last_commit_time) >= 3.0
            or (processed_knowledge_dates % 10 == 0)
        )
        if not should_commit:
            return

        progress_ratio = (processed_knowledge_dates / total_knowledge_dates) if total_knowledge_dates > 0 else None
        execucao.summary = {
            **(execucao.summary or {}),
            "progress": {
                "total_knowledge_dates": total_knowledge_dates,
                "processed_knowledge_dates": processed_knowledge_dates,
                "current_known_from": current_known_from.isoformat() if current_known_from is not None else None,
                "progress_ratio": progress_ratio,
                "context_revisions": context_revisions,
                "fact_revisions": fact_revisions,
            },
        }
        execucao.updated_at = datetime.now(UTC)
        db.commit()
        last_commit_time = now_ts

    situacao_registro = db.scalar(
        select(Companhia.situacao_registro).where(Companhia.id == companhia.id)
    )
    # `incluir_canceladas` remains accepted for compatibility, but it cannot bypass eligibility.
    if not _situacao_registro_ativa(situacao_registro):
        started_at = datetime.now(UTC)
        execucao = AnaliseMaterializacaoExecucao(
            companhia_id=companhia.id,
            codigo_cvm=companhia.codigo_cvm,
            escopo=scope,
            calculation_version=CALCULATION_VERSION,
            status="success",
            coverage_complete=False,
            source=source,
            materialization_mode="full",
            invalidated_from=None,
            campanha_id=campanha_id,
            campanha_item_id=campanha_item_id,
            chunk_execucao_id=chunk_execucao_id,
            queue_name=queue_name,
            task_id=task_id,
            position_in_chunk=position_in_chunk,
            summary={
                "mode": "full",
                "invalidated_from": None,
                "knowledge_dates": 0,
                "window_total_knowledge_dates": 0,
                "window_processed_knowledge_dates": 0,
                "context_revisions": 0,
                "fact_revisions": 0,
                "inserted_context_revisions": 0,
                "inserted_fact_revisions": 0,
                "closed_context_revisions": 0,
                "closed_fact_revisions": 0,
                "deleted_future_context_revisions": 0,
                "deleted_future_fact_revisions": 0,
                "skipped_reason": "COMPANY_NOT_ACTIVE",
                "company_status": situacao_registro,
                "selection_policy": "situacao_registro=ATIVO",
                "progress": {
                    "total_knowledge_dates": 0,
                    "processed_knowledge_dates": 0,
                    "current_known_from": None,
                    "progress_ratio": None,
                    "context_revisions": 0,
                    "fact_revisions": 0,
                },
            },
            started_at=started_at,
            finished_at=started_at,
            updated_at=started_at,
        )
        db.add(execucao)
        db.commit()
        db.refresh(execucao)
        return execucao

    all_knowledge_dates = _knowledge_dates_for_materialization(db, companhia)
    materialization_mode, effective_invalidated_from = _knowledge_date_bounds_for_execucao(
        knowledge_dates=all_knowledge_dates,
        invalidated_from=invalidated_from,
    )
    latest_execucao = _latest_successful_materialization(db, companhia, scope)
    if latest_execucao is None:
        materialization_mode = "full"
        effective_invalidated_from = None

    execution_knowledge_dates = (
        all_knowledge_dates
        if materialization_mode == "full"
        else [item for item in all_knowledge_dates if item >= cast(date, effective_invalidated_from)]
    )

    started_at = datetime.now(UTC)
    execucao = AnaliseMaterializacaoExecucao(
        companhia_id=companhia.id,
        codigo_cvm=companhia.codigo_cvm,
        escopo=scope,
        calculation_version=CALCULATION_VERSION,
        status="running",
        coverage_complete=False,
        source=source,
        materialization_mode=materialization_mode,
        invalidated_from=effective_invalidated_from,
        campanha_id=campanha_id,
        campanha_item_id=campanha_item_id,
        chunk_execucao_id=chunk_execucao_id,
        queue_name=queue_name,
        task_id=task_id,
        position_in_chunk=position_in_chunk,
        summary={},
        started_at=started_at,
        updated_at=started_at,
    )
    db.add(execucao)
    db.flush()
    execution_id = execucao.id

    try:
        if not all_knowledge_dates or not execution_knowledge_dates:
            execucao.status = "success"
            execucao.coverage_complete = latest_execucao.coverage_complete if latest_execucao else False
            execucao.finished_at = datetime.now(UTC)
            execucao.updated_at = execucao.finished_at
            execucao.summary = {
                "mode": materialization_mode,
                "invalidated_from": effective_invalidated_from.isoformat() if effective_invalidated_from is not None else None,
                "skipped_reason": "NO_KNOWLEDGE_DATES" if not all_knowledge_dates else "NO_NEW_KNOWLEDGE_DATES",
                "knowledge_dates": 0,
                "window_total_knowledge_dates": 0,
                "window_processed_knowledge_dates": 0,
                "context_revisions": 0,
                "fact_revisions": 0,
                "inserted_context_revisions": 0,
                "inserted_fact_revisions": 0,
                "closed_context_revisions": 0,
                "closed_fact_revisions": 0,
                "deleted_future_context_revisions": 0,
                "deleted_future_fact_revisions": 0,
                "progress": {
                    "total_knowledge_dates": 0,
                    "processed_knowledge_dates": 0,
                    "current_known_from": None,
                    "progress_ratio": None,
                    "context_revisions": 0,
                    "fact_revisions": 0,
                },
            }
            commit_matrix_generation(db, execucao)
            db.refresh(execucao)
            return execucao

        context_revisions_payloads: list[dict[str, Any]] = []
        current_context: dict[str, Any] | None = None
        current_context_start: date | None = None

        fact_revisions_payloads: list[dict[str, Any]] = []
        active_facts: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        active_fact_starts: dict[tuple[str, str, str, str], date] = {}

        total_knowledge_dates = len(execution_knowledge_dates)
        atualizar_execucao_progresso(
            processed_knowledge_dates=0,
            total_knowledge_dates=total_knowledge_dates,
            current_known_from=None,
            context_revisions=0,
            fact_revisions=0,
            force_commit=True,
        )

        previous_snapshot: dict[tuple[str, str, str, str], dict[str, Any]] | None = None
        for index, known_from in enumerate(execution_knowledge_dates, start=1):
            context_payload = _context_snapshot_payload(db, companhia, scope, known_from)
            context_changed = False
            if current_context is None:
                current_context = context_payload
                current_context_start = known_from
                context_changed = True
            elif current_context["fingerprint"] != context_payload["fingerprint"]:
                context_revisions_payloads.append(
                    {
                        **current_context,
                        "known_from": current_context_start,
                        "known_to": known_from,
                    }
                )
                current_context = context_payload
                current_context_start = known_from
                context_changed = True

            if not context_changed and previous_snapshot is not None:
                current_snapshot = previous_snapshot
            else:
                current_snapshot = _series_snapshot_payloads(db, companhia, scope, known_from)
                previous_snapshot = current_snapshot

            snapshot_keys = set(current_snapshot)

            for key in list(active_facts):
                if key not in snapshot_keys:
                    fact_revisions_payloads.append(
                        {
                            **active_facts[key],
                            "known_from": active_fact_starts[key],
                            "known_to": known_from,
                        }
                    )
                    del active_facts[key]
                    del active_fact_starts[key]

            for key, payload in current_snapshot.items():
                if key not in active_facts:
                    active_facts[key] = payload
                    active_fact_starts[key] = known_from
                    continue
                if active_facts[key]["fingerprint"] != payload["fingerprint"]:
                    fact_revisions_payloads.append(
                        {
                            **active_facts[key],
                            "known_from": active_fact_starts[key],
                            "known_to": known_from,
                        }
                    )
                    active_facts[key] = payload
                    active_fact_starts[key] = known_from

            atualizar_execucao_progresso(
                processed_knowledge_dates=index,
                total_knowledge_dates=total_knowledge_dates,
                current_known_from=known_from,
                context_revisions=len(context_revisions_payloads),
                fact_revisions=len(fact_revisions_payloads),
            )

        if total_knowledge_dates > 0:
            atualizar_execucao_progresso(
                processed_knowledge_dates=total_knowledge_dates,
                total_knowledge_dates=total_knowledge_dates,
                current_known_from=execution_knowledge_dates[-1],
                context_revisions=len(context_revisions_payloads),
                fact_revisions=len(fact_revisions_payloads),
                force_commit=True,
            )

        if current_context is not None and current_context_start is not None:
            context_revisions_payloads.append(
                {
                    **current_context,
                    "known_from": current_context_start,
                    "known_to": None,
                }
            )

        for key, payload in active_facts.items():
            fact_revisions_payloads.append(
                {
                    **payload,
                    "known_from": active_fact_starts[key],
                    "known_to": None,
                }
            )

        closed_context_revisions = 0
        closed_fact_revisions = 0
        deleted_future_context_revisions = 0
        deleted_future_fact_revisions = 0

        if materialization_mode == "full":
            deleted_future_context_revisions = int(
                db.scalar(
                    select(func.count(AnaliseContextoRevision.id)).where(
                        AnaliseContextoRevision.codigo_cvm == companhia.codigo_cvm,
                        AnaliseContextoRevision.escopo == scope,
                        AnaliseContextoRevision.calculation_version == CALCULATION_VERSION,
                    )
                )
                or 0
            )
            deleted_future_fact_revisions = int(
                db.scalar(
                    select(func.count(AnaliseFatoRevision.id)).where(
                        AnaliseFatoRevision.codigo_cvm == companhia.codigo_cvm,
                        AnaliseFatoRevision.escopo == scope,
                        AnaliseFatoRevision.calculation_version == CALCULATION_VERSION,
                    )
                )
                or 0
            )
            db.execute(
                delete(AnaliseContextoRevision).where(
                    AnaliseContextoRevision.codigo_cvm == companhia.codigo_cvm,
                    AnaliseContextoRevision.escopo == scope,
                    AnaliseContextoRevision.calculation_version == CALCULATION_VERSION,
                )
            )
            db.execute(
                delete(AnaliseFatoRevision).where(
                    AnaliseFatoRevision.codigo_cvm == companhia.codigo_cvm,
                    AnaliseFatoRevision.escopo == scope,
                    AnaliseFatoRevision.calculation_version == CALCULATION_VERSION,
                )
            )
        else:
            assert effective_invalidated_from is not None
            context_rows_to_close = list(
                db.scalars(
                    select(AnaliseContextoRevision).where(
                        AnaliseContextoRevision.codigo_cvm == companhia.codigo_cvm,
                        AnaliseContextoRevision.escopo == scope,
                        AnaliseContextoRevision.calculation_version == CALCULATION_VERSION,
                        AnaliseContextoRevision.known_from < effective_invalidated_from,
                        or_(
                            AnaliseContextoRevision.known_to.is_(None),
                            AnaliseContextoRevision.known_to > effective_invalidated_from,
                        ),
                    )
                ).all()
            )
            for context_row in context_rows_to_close:
                context_row.known_to = effective_invalidated_from
                closed_context_revisions += 1

            fact_rows_to_close = list(
                db.scalars(
                    select(AnaliseFatoRevision).where(
                        AnaliseFatoRevision.codigo_cvm == companhia.codigo_cvm,
                        AnaliseFatoRevision.escopo == scope,
                        AnaliseFatoRevision.calculation_version == CALCULATION_VERSION,
                        AnaliseFatoRevision.known_from < effective_invalidated_from,
                        or_(
                            AnaliseFatoRevision.known_to.is_(None),
                            AnaliseFatoRevision.known_to > effective_invalidated_from,
                        ),
                    )
                ).all()
            )
            for fact_row in fact_rows_to_close:
                fact_row.known_to = effective_invalidated_from
                closed_fact_revisions += 1

            deleted_future_context_revisions = int(
                db.scalar(
                    select(func.count(AnaliseContextoRevision.id)).where(
                        AnaliseContextoRevision.codigo_cvm == companhia.codigo_cvm,
                        AnaliseContextoRevision.escopo == scope,
                        AnaliseContextoRevision.calculation_version == CALCULATION_VERSION,
                        AnaliseContextoRevision.known_from >= effective_invalidated_from,
                    )
                )
                or 0
            )
            deleted_future_fact_revisions = int(
                db.scalar(
                    select(func.count(AnaliseFatoRevision.id)).where(
                        AnaliseFatoRevision.codigo_cvm == companhia.codigo_cvm,
                        AnaliseFatoRevision.escopo == scope,
                        AnaliseFatoRevision.calculation_version == CALCULATION_VERSION,
                        AnaliseFatoRevision.known_from >= effective_invalidated_from,
                    )
                )
                or 0
            )
            db.execute(
                delete(AnaliseContextoRevision).where(
                    AnaliseContextoRevision.codigo_cvm == companhia.codigo_cvm,
                    AnaliseContextoRevision.escopo == scope,
                    AnaliseContextoRevision.calculation_version == CALCULATION_VERSION,
                    AnaliseContextoRevision.known_from >= effective_invalidated_from,
                )
            )
            db.execute(
                delete(AnaliseFatoRevision).where(
                    AnaliseFatoRevision.codigo_cvm == companhia.codigo_cvm,
                    AnaliseFatoRevision.escopo == scope,
                    AnaliseFatoRevision.calculation_version == CALCULATION_VERSION,
                    AnaliseFatoRevision.known_from >= effective_invalidated_from,
                )
            )

        if context_revisions_payloads:
            db.execute(
                insert(AnaliseContextoRevision),
                [_row_contexto_revision_payload(execucao, companhia, scope, payload) for payload in context_revisions_payloads],
            )
        if fact_revisions_payloads:
            db.execute(
                insert(AnaliseFatoRevision),
                [_row_fato_revision_payload(execucao, companhia, scope, payload) for payload in fact_revisions_payloads],
            )

        execucao.status = "success"
        execucao.coverage_complete = True
        execucao.finished_at = datetime.now(UTC)
        execucao.updated_at = execucao.finished_at
        execucao.summary = {
            "mode": materialization_mode,
            "invalidated_from": effective_invalidated_from.isoformat() if effective_invalidated_from is not None else None,
            "knowledge_dates": len(all_knowledge_dates),
            "window_total_knowledge_dates": len(execution_knowledge_dates),
            "window_processed_knowledge_dates": len(execution_knowledge_dates),
            "context_revisions": len(context_revisions_payloads),
            "fact_revisions": len(fact_revisions_payloads),
            "inserted_context_revisions": len(context_revisions_payloads),
            "inserted_fact_revisions": len(fact_revisions_payloads),
            "closed_context_revisions": closed_context_revisions,
            "closed_fact_revisions": closed_fact_revisions,
            "deleted_future_context_revisions": deleted_future_context_revisions,
            "deleted_future_fact_revisions": deleted_future_fact_revisions,
            "progress": {
                "total_knowledge_dates": len(execution_knowledge_dates),
                "processed_knowledge_dates": len(execution_knowledge_dates),
                "current_known_from": execution_knowledge_dates[-1].isoformat() if execution_knowledge_dates else None,
                "progress_ratio": 1.0 if execution_knowledge_dates else None,
                "context_revisions": len(context_revisions_payloads),
                "fact_revisions": len(fact_revisions_payloads),
            },
        }
        commit_matrix_generation(db, execucao)
        db.refresh(execucao)
        snapshot_status = "disabled"
        snapshot_source: str | None = None
        if _settings.analise_fundamentalista_prewarm_enabled:
            summary_facts = (execucao.summary or {}).get("fact_revisions", 0)
            if summary_facts == 0:
                snapshot_status = "skipped_no_facts"
            else:
                try:
                    snapshot_result = prewarm_fundamentalista_snapshot(db, companhia, execucao)
                    snapshot_status = "success" if snapshot_result is not None else "disabled"
                    snapshot_source = snapshot_result.source if snapshot_result is not None else None
                except Exception as exc:
                    db.rollback()
                    snapshot_status = "failed"
                    logger.exception(
                        "Falha no prewarm fundamentalista codigo_cvm=%s execution_id=%s",
                        companhia.codigo_cvm,
                        execucao.id,
                    )
                    execucao.summary = {
                        **(execucao.summary or {}),
                        "fundamentalista_snapshot_error": type(exc).__name__,
                    }
        execucao.summary = {
            **(execucao.summary or {}),
            "fundamentalista_snapshot_status": snapshot_status,
            "fundamentalista_snapshot_source": snapshot_source,
        }
        db.commit()
        db.refresh(execucao)
        return execucao
    except Exception:
        db.rollback()
        persisted_execution = db.get(AnaliseMaterializacaoExecucao, execution_id)
        if persisted_execution is not None and persisted_execution.status == "running":
            persisted_execution.status = "failed"
            persisted_execution.coverage_complete = False
            persisted_execution.finished_at = datetime.now(UTC)
            persisted_execution.updated_at = persisted_execution.finished_at
            persisted_execution.summary = {
                **(persisted_execution.summary or {}),
                "error": "materialization_failed",
            }
            db.commit()
        raise


def _compile_fundamentalista(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    periodicidade: AnalisePeriodicidade = "annual",
    base_periodo: AnaliseBasePeriodo = "fy",
    horizonte_anos: int = 5,
    as_of: date | None = None,
    include: str | None = None,
) -> AnaliseFundamentalistaResposta:
    def make_ev_id(ev_type: str, *parts: str) -> str:
        return _make_fundamentalista_evidence_id(companhia, ev_type, scope, as_of, base_periodo, *parts)

    RESULT_METRICS = [
        "receita_liquida", "lucro_bruto", "ebit", "ebitda", "lucro_liquido",
        "lucro_liquido_controladora", "lucro_liquido_nao_controladores",
        "margem_liquida", "margem_bruta", "margem_ebit", "margem_ebitda",
        "margem_liquida_controladora", "roe", "roa", "giro_ativo",
        *_LPA_METRICS,
    ]
    CASH_METRICS = [
        "caixa_operacional",
        "capex",
        "caixa_livre",
        "caixa_equivalentes",
        "divida_bruta",
        "divida_liquida",
        "alavancagem",
        "liquidez_corrente",
        "conversao_lucro_caixa",
        "ativo_circulante",
        "passivo_circulante",
        "ativo_total",
        "patrimonio_liquido",
        "vpa",
        "capex_receita",
        "margem_caixa_livre",
    ]
    DERIVED_METRICS = ["roe", "roa"]
    ALL_METRICS = list(dict.fromkeys(RESULT_METRICS + CASH_METRICS + DERIVED_METRICS))

    manifest_res = obter_manifesto(db, companhia, scope=scope, as_of=as_of)
    context = _load_context(db, companhia, scope=scope, as_of=as_of)
    coverage_res = obter_coverage(
        db,
        companhia,
        scope=scope,
        as_of=as_of,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        horizonte_anos=horizonte_anos,
    )
    series_res = obter_series(
        db,
        companhia,
        metricas=ALL_METRICS,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
        horizonte_anos=horizonte_anos + 2,
    )
    comparacoes_res = obter_comparacoes(
        db,
        companhia,
        metricas=ALL_METRICS,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
        horizonte_anos=horizonte_anos + 2,
        series=series_res,
    )
    qualidade_res = obter_qualidade(db, companhia, periodicidade=periodicidade, scope=scope, as_of=as_of)
    eventos_res = obter_eventos(db, companhia, as_of=as_of)
    restatements_res = obter_restatements(db, companhia, scope=scope, as_of=as_of)

    obs_lookup = {(obs.metric_id, obs.period_id): obs.value for obs in series_res.observacoes if obs.value is not None}
    annual_series_res = series_res if periodicidade == "annual" else None
    quarterly_signal_series = series_res if periodicidade == "quarterly" and base_periodo == "quarter" else None
    if periodicidade == "quarterly":
        try:
            annual_series_res = obter_series(
                db,
                companhia,
                metricas=ALL_METRICS,
                periodicidade="annual",
                base_periodo="fy",
                scope=scope,
                as_of=as_of,
                horizonte_anos=horizonte_anos + 3,
            )
            for obs in annual_series_res.observacoes:
                if obs.value is not None:
                    obs_lookup[(obs.metric_id, obs.period_id)] = obs.value
        except Exception:
            pass

    sinais_res = obter_sinais(
        db,
        companhia,
        scope=scope,
        as_of=as_of,
        annual_series=annual_series_res,
        quarterly_series=quarterly_signal_series,
        restatements_res=restatements_res,
    )

    # Recalculate observations
    for obs in series_res.observacoes:
        recalc_val = _get_period_value_for_basis(obs.metric_id, obs.period_id, periodicidade, base_periodo, obs_lookup)
        if recalc_val is not None:
            obs.value = recalc_val

    # Recalculate comparisons
    for comp in comparacoes_res.comparacoes:
        curr_val = _get_period_value_for_basis(comp.metric_id, comp.period_id, periodicidade, base_periodo, obs_lookup)
        prev_val = _get_period_value_for_basis(comp.metric_id, comp.comparable_period_id, periodicidade, base_periodo, obs_lookup) if comp.comparable_period_id else None
        
        comp.current_value = curr_val
        comp.comparable_value = prev_val
        
        if curr_val is not None and prev_val is not None:
            spec = METRIC_SPECS.get(comp.metric_id)
            is_ratio = spec.metric_type == "ratio" if spec else False
            
            comp.absolute_change = curr_val - prev_val
            if is_ratio:
                comp.percentage_point_change = curr_val - prev_val
                comp.relative_change = None
            else:
                if prev_val != 0:
                    comp.relative_change = (curr_val - prev_val) / prev_val
                else:
                    comp.relative_change = None
                comp.percentage_point_change = None
        else:
            comp.absolute_change = None
            comp.relative_change = None
            comp.percentage_point_change = None
    governanca_res = obter_governanca(db, companhia, scope=scope, as_of=as_of, horizonte_anos=horizonte_anos)
    pessoas_res = None
    try:
        pessoas_res = obter_pessoas(db, companhia, scope=scope, as_of=as_of, horizonte_anos=horizonte_anos)
    except Exception:
        pass

    active_periods = [
        _period_id_for(periodicidade, base_periodo, year, quarter)
        for year, quarter in _candidate_periods(context, periodicidade, base_periodo, horizonte_anos)
    ]


    retrato_metric_ids = [m_id for m_id, spec in METRIC_SPECS.items() if spec.period_nature == "instant"]
    ponto_partida = AnaliseStagePontoPartida(
        identidade_companhia=manifest_res.companhia,
        recorte_efetivo=AnaliseRecorteEfetivo(
            escopo=scope,
            periodicidade=periodicidade,
            base_periodo=base_periodo,
            base_efetiva="ttm" if periodicidade == "quarterly" else base_periodo,
            horizonte_anos=horizonte_anos,
            as_of=as_of,
            calculation_version=CALCULATION_VERSION,
            resolution_mode=series_res.resolution.mode,
        ),
        periodos_disponiveis=manifest_res.periodos_disponiveis,
        cobertura=coverage_res.periodos,
        qualidade=qualidade_res.qualidade,
        auditor=companhia.auditor,
        cnpj_auditor=companhia.cnpj_auditor,
        setor=companhia.setor_atividade,
        controle=companhia.controle_acionario,
        situacao_registro=companhia.situacao_registro,
        metricas_retrato_disponiveis=retrato_metric_ids,
    )

    res_obs = [obs for obs in series_res.observacoes if obs.metric_id in RESULT_METRICS and obs.period_id in active_periods]
    res_comps = [comp for comp in comparacoes_res.comparacoes if comp.metric_id in RESULT_METRICS and comp.period_id in active_periods]
    res_evidence_ids = []
    for obs in res_obs:
        res_evidence_ids.append(make_ev_id("metric", obs.metric_id, obs.period_id))
    for comp in res_comps:
        for ev in comp.evidence:
            if ev.metric_id and ev.period_id:
                res_evidence_ids.append(make_ev_id("metric", ev.metric_id, ev.period_id))
    res_evidence_ids = sorted(list(set(res_evidence_ids)))

    resultado_eficiencia = AnaliseStageResultadoEficiencia(
        series=res_obs,
        indisponibilidades=[
            item for item in series_res.indisponibilidades
            if item.metric_id in _LPA_METRICS and item.period_id in active_periods
        ],
        comparacoes=res_comps,
        evidence_ids=res_evidence_ids,
    )

    cash_obs = [obs for obs in series_res.observacoes if obs.metric_id in CASH_METRICS and obs.period_id in active_periods]
    cash_comps = [comp for comp in comparacoes_res.comparacoes if comp.metric_id in CASH_METRICS and comp.period_id in active_periods]
    cash_rules = {"ALAVANCAGEM_CRITICA", "DEBITO_CRESCENTE", "LIQUIDEZ_ALERTA", "CAIXA_OPERACIONAL_NEGATIVO"}
    cash_sinais = [sig for sig in sinais_res.sinais if sig.rule_id in cash_rules or any(ev.metric_id in CASH_METRICS for ev in sig.evidence)]
    
    cash_restatements = []
    cash_accounts: set[str] = set()
    for m in CASH_METRICS:
        cash_accounts.update(METRIC_SPECS[m].candidate_accounts)
    for item in restatements_res.restatements:
        if any(acc.account_code in cash_accounts for acc in item.changed_accounts):
            cash_restatements.append(item)

    cash_evidence_ids = []
    for obs in cash_obs:
        cash_evidence_ids.append(make_ev_id("metric", obs.metric_id, obs.period_id))
    for comp in cash_comps:
        for ev in comp.evidence:
            if ev.metric_id and ev.period_id:
                cash_evidence_ids.append(make_ev_id("metric", ev.metric_id, ev.period_id))
    for sig in cash_sinais:
        cash_evidence_ids.append(make_ev_id("signal", sig.rule_id, sig.period_id))
        for ev in sig.evidence:
            if ev.metric_id and ev.period_id:
                cash_evidence_ids.append(make_ev_id("metric", ev.metric_id, ev.period_id))
    for r in cash_restatements:
        cash_evidence_ids.append(make_ev_id("restatement", r.period_id, str(r.current_version)))
    cash_evidence_ids = sorted(list(set(cash_evidence_ids)))

    caixa_solidez = AnaliseStageCaixaSolidez(
        series=cash_obs,
        indisponibilidades=[
            item for item in series_res.indisponibilidades
            if item.metric_id == "vpa" and item.period_id in active_periods
        ],
        comparacoes=cash_comps,
        sinais=cash_sinais,
        reapresentacoes=cash_restatements,
        evidence_ids=cash_evidence_ids,
        ponte_caixa=_build_ponte_caixa(
            companhia,
            scope=scope,
            as_of=as_of,
            base_periodo=base_periodo,
            cash_obs=cash_obs,
        ),
        painel_posicao_financeira=_build_painel_posicao_financeira(cash_obs),
    )

    gov_sinais = [sig for sig in sinais_res.sinais if sig not in cash_sinais]
    gov_restatements = [r for r in restatements_res.restatements if r not in cash_restatements]
    ipe_eventos = [evt for evt in eventos_res.eventos if evt.family == "IPE"]

    vlmo_exists = False
    try:
        vlmo_count = db.scalar(
            select(func.count(VlmoConsolidado.id)).where(VlmoConsolidado.cnpj_companhia == companhia.cnpj_companhia)
        ) or 0
        vlmo_exists = vlmo_count > 0
    except Exception:
        pass

    limites = []
    for issue in qualidade_res.qualidade.issues:
        if issue.severity in ("warning", "critical"):
            limites.append(f"[{issue.severity.upper()}] {issue.message} (Períodos: {', '.join(issue.affected_period_ids)})")

    gov_evidence_ids = []
    for gov_obs in governanca_res.observacoes:
        gov_evidence_ids.append(make_ev_id("metric", gov_obs.metric_id, gov_obs.period_id))
    if pessoas_res:
        for p_obs in pessoas_res.observacoes:
            gov_evidence_ids.append(make_ev_id("metric", p_obs.metric_id, p_obs.period_id))
    for sig in gov_sinais:
        gov_evidence_ids.append(make_ev_id("signal", sig.rule_id, sig.period_id))
        for ev in sig.evidence:
            if ev.metric_id and ev.period_id:
                gov_evidence_ids.append(make_ev_id("metric", ev.metric_id, ev.period_id))
    for r in gov_restatements:
        gov_evidence_ids.append(make_ev_id("restatement", r.period_id, str(r.current_version)))
    for evt in ipe_eventos:
        gov_evidence_ids.append(make_ev_id("event", evt.event_id))
    gov_evidence_ids = sorted(list(set(gov_evidence_ids)))

    governanca_conclusao = AnaliseStageGovernancaConclusao(
        governanca=governanca_res.observacoes,
        pessoas=pessoas_res.observacoes if pessoas_res else None,
        eventos_ipe=ipe_eventos,
        vlmo_disponivel=vlmo_exists,
        estrutura_controle=companhia.controle_acionario,
        sinais=gov_sinais,
        problemas_qualidade=qualidade_res.qualidade.issues,
        reapresentacoes=gov_restatements,
        limites_analiticos=limites,
        evidence_ids=gov_evidence_ids,
    )

    etapas = AnaliseFundamentalistaEtapas(
        ponto_partida=ponto_partida,
        resultado_eficiencia=resultado_eficiencia,
        caixa_solidez=caixa_solidez,
        governanca_conclusao=governanca_conclusao,
    )



    diagnostico_fundamental = _build_diagnostico_fundamental(
        companhia,
        obs_lookup=obs_lookup,
        active_periods=active_periods,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    result_bridge = _build_result_bridge(
        companhia,
        obs_lookup=obs_lookup,
        active_periods=active_periods,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    margin_stack = _build_margin_stack(
        companhia,
        obs_lookup=obs_lookup,
        series_res=series_res,
        active_periods=active_periods,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    segment_panel = _build_segment_panel(
        companhia,
        active_periods=active_periods,
        scope=scope,
    )
    comparability_items = _build_comparability_items(
        companhia,
        obs_lookup=obs_lookup,
        restatements=restatements_res.restatements,
        active_periods=active_periods,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    cash_reconciliation = _build_cash_reconciliation(
        companhia,
        obs_lookup=obs_lookup,
        active_periods=active_periods,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    working_capital_panel = _build_working_capital_panel(
        companhia,
        obs_lookup=obs_lookup,
        active_periods=active_periods,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    debt_profile = _build_debt_profile(
        companhia,
        obs_lookup=obs_lookup,
        active_periods=active_periods,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    provision_panel = _build_provision_panel(
        companhia,
        active_periods=active_periods,
        scope=scope,
    )
    capital_allocation = _build_capital_allocation(
        companhia,
        obs_lookup=obs_lookup,
        active_periods=active_periods,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    accounting_judgments = _build_accounting_judgments(
        companhia,
        active_periods=active_periods,
        scope=scope,
    )
    material_changes = _build_material_changes(
        companhia,
        sinais=sinais_res.sinais,
        restatements=restatements_res.restatements,
        active_periods=active_periods,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    neutral_conclusion = _build_neutral_conclusion(
        companhia,
        obs_lookup=obs_lookup,
        active_periods=active_periods,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )
    next_filing_watchlist = _build_next_filing_watchlist(
        companhia,
        obs_lookup=obs_lookup,
        active_periods=active_periods,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        scope=scope,
        as_of=as_of,
    )

    new_blocks_ev_ids = []
    for block in [
        diagnostico_fundamental,
        result_bridge,
        margin_stack,
        segment_panel,
        comparability_items,
        cash_reconciliation,
        working_capital_panel,
        debt_profile,
        provision_panel,
        capital_allocation,
        accounting_judgments,
        material_changes,
        neutral_conclusion,
        next_filing_watchlist,
    ]:
        if block and hasattr(block, "evidence_ids") and block.evidence_ids:
            new_blocks_ev_ids.extend(block.evidence_ids)

    execution_id_part = series_res.resolution.materialization_execution_id or "runtime"
    report_id = f"rep_{companhia.codigo_cvm}_{scope}_{periodicidade}_{base_periodo}_{horizonte_anos}_{as_of.isoformat() if as_of else 'latest'}_{CALCULATION_VERSION}_{execution_id_part}"

    all_gathered_ids = sorted(list(set(res_evidence_ids + cash_evidence_ids + gov_evidence_ids + new_blocks_ev_ids)))
    evidence_index = {}

    for ev_id in all_gathered_ids:
        parts = ev_id.split("::")
        if len(parts) >= 8:
            ev_type = parts[2]
            if ev_type == "metric":
                metric_id = parts[6]
                period_id = parts[7]
                evidence_index[ev_id] = CompactEvidenceRef(
                    id=ev_id,
                    type="observation",
                    label=f"Valor de {METRIC_SPECS.get(metric_id, MetricSpec(metric_id, metric_id, 'flow', 'BRL', 'duration')).nome} no período {period_id}",
                    period_id=period_id,
                )
            elif ev_type == "signal":
                rule_id = parts[6]
                period_id = parts[7]
                title = rule_id
                for sig in sinais_res.sinais:
                    if sig.rule_id == rule_id and sig.period_id == period_id:
                        title = sig.title
                        break
                evidence_index[ev_id] = CompactEvidenceRef(
                    id=ev_id,
                    type="signal",
                    label=f"Sinal: {title}",
                    period_id=period_id,
                )
            elif ev_type == "restatement":
                period_id = parts[6]
                version = parts[7]
                evidence_index[ev_id] = CompactEvidenceRef(
                    id=ev_id,
                    type="restatement",
                    label=f"Reapresentação do período {period_id} (Versão {version})",
                    period_id=period_id,
                )
        elif len(parts) >= 7:
            ev_type = parts[2]
            if ev_type == "event":
                event_id = parts[6]
                title = "Evento"
                period_id = None
                for evt in eventos_res.eventos:
                    if evt.event_id == event_id:
                        title = evt.title
                        period_id = evt.period_id
                        break
                evidence_index[ev_id] = CompactEvidenceRef(
                    id=ev_id,
                    type="event",
                    label=f"Evento: {title}",
                    period_id=period_id,
                )

    evidence_graph = None
    if include == "evidence_graph":
        nodes = []
        edges = []
        node_ids = set()

        def add_node(
            nid: str,
            ntype: Literal["observation", "signal", "event", "document", "restatement"],
            nlabel: str,
            nperiod: str | None = None,
            nsev: str | None = None,
            nevid: str | None = None,
        ) -> None:
            if nid not in node_ids:
                nodes.append(AnaliseEvidenceGraphNode(id=nid, type=ntype, label=nlabel, period_id=nperiod, severity=nsev, evidence_id=nevid))
                node_ids.add(nid)

        for ev_id, ref in evidence_index.items():
            add_node(ev_id, ref.type, ref.label, ref.period_id, None, ev_id)

        for obs in series_res.observacoes:
            obs_ev_id = make_ev_id("metric", obs.metric_id, obs.period_id)
            for prov in obs.provenance:
                doc_id = str(prov.document_id) if prov.document_id else "unknown"
                doc_node_id = make_ev_id("document", doc_id)
                doc_label = f"Formulário {prov.form} v{prov.version or 1}"
                add_node(doc_node_id, "document", doc_label, obs.period_id, None, None)
                edges.append(AnaliseEvidenceGraphEdge(
                    id=f"edge_{obs_ev_id}_reported_{doc_node_id}",
                    source=obs_ev_id,
                    target=doc_node_id,
                    relation="reportada_em",
                ))

            spec = METRIC_SPECS.get(obs.metric_id)
            if spec and spec.formula:
                for dep_id in METRIC_SPECS:
                    if dep_id in spec.formula and dep_id != obs.metric_id:
                        dep_ev_id = make_ev_id("metric", dep_id, obs.period_id)
                        if dep_ev_id in evidence_index:
                            edges.append(AnaliseEvidenceGraphEdge(
                                id=f"edge_{obs_ev_id}_derived_{dep_ev_id}",
                                source=obs_ev_id,
                                target=dep_ev_id,
                                relation="derivada_de",
                            ))

        for comp in comparacoes_res.comparacoes:
            if comp.status == "available" and comp.comparable_period_id:
                source_ev_id = make_ev_id("metric", comp.metric_id, comp.period_id)
                target_ev_id = make_ev_id("metric", comp.metric_id, comp.comparable_period_id)
                if source_ev_id in evidence_index and target_ev_id in evidence_index:
                    edges.append(AnaliseEvidenceGraphEdge(
                        id=f"edge_{source_ev_id}_compare_{target_ev_id}",
                        source=source_ev_id,
                        target=target_ev_id,
                        relation="comparada_com",
                    ))

        for sig in sinais_res.sinais:
            sig_ev_id = make_ev_id("signal", sig.rule_id, sig.period_id)
            if sig_ev_id in evidence_index:
                for ev in sig.evidence:
                    if ev.metric_id and ev.period_id:
                        obs_ev_id = make_ev_id("metric", ev.metric_id, ev.period_id)
                        if obs_ev_id in evidence_index:
                            edges.append(AnaliseEvidenceGraphEdge(
                                id=f"edge_{sig_ev_id}_trigger_{obs_ev_id}",
                                source=sig_ev_id,
                                target=obs_ev_id,
                                relation="acionou_sinal",
                            ))

        for rest in restatements_res.restatements:
            rest_ev_id = make_ev_id("restatement", rest.period_id, str(rest.current_version))
            if rest_ev_id in evidence_index:
                for changed in rest.changed_accounts:
                    for m_id, spec in METRIC_SPECS.items():
                        if changed.account_code in spec.candidate_accounts:
                            obs_ev_id = make_ev_id("metric", m_id, rest.period_id)
                            if obs_ev_id in evidence_index:
                                edges.append(AnaliseEvidenceGraphEdge(
                                    id=f"edge_{obs_ev_id}_restated_{rest_ev_id}",
                                    source=obs_ev_id,
                                    target=rest_ev_id,
                                    relation="reapresentada_por",
                                ))

        evidence_graph = AnaliseEvidenceGraph(nodes=nodes, edges=edges)

    event_buckets = _build_event_buckets(eventos_res.eventos, as_of=as_of)
    evidence_dossier = _build_evidence_dossier(
        evidence_index=evidence_index,
        series_res=series_res,
        sinais=sinais_res.sinais,
        eventos=eventos_res.eventos,
        restatements=restatements_res.restatements,
    )

    return AnaliseFundamentalistaResposta(
        report_id=report_id,
        report_version=FUNDAMENTALISTA_REPORT_VERSION,
        companhia=manifest_res.companhia,
        contexto=manifest_res.contexto_padrao,
        qualidade=qualidade_res.qualidade,
        resolution=series_res.resolution,
        metodologia={
            "motor_versao": CALCULATION_VERSION,
            "etapas_definicao": {
                "ponto_partida": "Identidade e qualidade cadastral/cobertura",
                "resultado_eficiencia": "Receitas, lucros e margens operacionais",
                "caixa_solidez": "Fluxo de caixa, endividamento, liquidez e alavancagem",
                "governanca_conclusao": "CGVN, IPE, VLMO, e integridade dos relatórios",
            },
        },
        etapas=etapas,
        evidence_index=evidence_index,
        evidence_graph=evidence_graph,
        event_buckets=event_buckets,
        evidence_dossier=evidence_dossier,
        diagnostico_fundamental=diagnostico_fundamental,
        result_bridge=result_bridge,
        margin_stack=margin_stack,
        segment_panel=segment_panel,
        comparability_items=comparability_items,
        cash_reconciliation=cash_reconciliation,
        working_capital_panel=working_capital_panel,
        debt_profile=debt_profile,
        provision_panel=provision_panel,
        capital_allocation=capital_allocation,
        accounting_judgments=accounting_judgments,
        material_changes=material_changes,
        neutral_conclusion=neutral_conclusion,
        next_filing_watchlist=next_filing_watchlist,
    )


def _fundamentalista_snapshot_context(
    *,
    scope: AnaliseEscopo,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    horizonte_anos: int,
    as_of: date | None,
    include: str | None,
) -> dict[str, Any]:
    return {
        "escopo": scope,
        "periodicidade": periodicidade,
        "base_periodo": base_periodo,
        "horizonte_anos": horizonte_anos,
        "as_of_key": as_of.isoformat() if as_of is not None else "latest",
        "include_key": "evidence_graph" if include == "evidence_graph" else "none",
        "calculation_version": CALCULATION_VERSION,
        "report_version": FUNDAMENTALISTA_REPORT_VERSION,
    }


def obter_fundamentalista_generation(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo,
) -> str:
    execution = _latest_successful_materialization(db, companhia, scope)
    return str(execution.id) if execution is not None else "runtime"


def _load_fundamentalista_snapshot(
    db: Session,
    companhia: Companhia,
    *,
    execution: AnaliseMaterializacaoExecucao,
    scope: AnaliseEscopo,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    horizonte_anos: int,
    as_of: date | None,
    include: str | None,
) -> AnaliseFundamentalistaSnapshot | None:
    context = _fundamentalista_snapshot_context(
        scope=scope,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        horizonte_anos=horizonte_anos,
        as_of=as_of,
        include=include,
    )
    return db.scalar(
        select(AnaliseFundamentalistaSnapshot)
        .where(
            AnaliseFundamentalistaSnapshot.codigo_cvm == companhia.codigo_cvm,
            AnaliseFundamentalistaSnapshot.escopo == context["escopo"],
            AnaliseFundamentalistaSnapshot.periodicidade == context["periodicidade"],
            AnaliseFundamentalistaSnapshot.base_periodo == context["base_periodo"],
            AnaliseFundamentalistaSnapshot.horizonte_anos == context["horizonte_anos"],
            AnaliseFundamentalistaSnapshot.as_of_key == context["as_of_key"],
            AnaliseFundamentalistaSnapshot.include_key == context["include_key"],
            AnaliseFundamentalistaSnapshot.calculation_version == context["calculation_version"],
            AnaliseFundamentalistaSnapshot.report_version == context["report_version"],
            AnaliseFundamentalistaSnapshot.source_execution_id == execution.id,
        )
        .limit(1)
    )


def _save_fundamentalista_snapshot(
    db: Session,
    companhia: Companhia,
    *,
    execution: AnaliseMaterializacaoExecucao,
    response: AnaliseFundamentalistaResposta,
    fingerprint: str,
    scope: AnaliseEscopo,
    periodicidade: AnalisePeriodicidade,
    base_periodo: AnaliseBasePeriodo,
    horizonte_anos: int,
    as_of: date | None,
    include: str | None,
) -> None:
    context = _fundamentalista_snapshot_context(
        scope=scope,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        horizonte_anos=horizonte_anos,
        as_of=as_of,
        include=include,
    )
    now = datetime.now(UTC)
    values = {
        "id": uuid.uuid4(),
        "companhia_id": companhia.id,
        "codigo_cvm": companhia.codigo_cvm,
        **context,
        "source_execution_id": execution.id,
        "payload": _jsonable_payload(response),
        "fingerprint": fingerprint,
        "materialized_at": response.resolution.materialized_at or now,
        "created_at": now,
        "updated_at": now,
    }
    key_columns = [
        AnaliseFundamentalistaSnapshot.codigo_cvm,
        AnaliseFundamentalistaSnapshot.escopo,
        AnaliseFundamentalistaSnapshot.periodicidade,
        AnaliseFundamentalistaSnapshot.base_periodo,
        AnaliseFundamentalistaSnapshot.horizonte_anos,
        AnaliseFundamentalistaSnapshot.as_of_key,
        AnaliseFundamentalistaSnapshot.include_key,
        AnaliseFundamentalistaSnapshot.calculation_version,
        AnaliseFundamentalistaSnapshot.report_version,
    ]
    update_values = {
        "companhia_id": companhia.id,
        "source_execution_id": execution.id,
        "payload": values["payload"],
        "fingerprint": fingerprint,
        "materialized_at": values["materialized_at"],
        "updated_at": now,
    }
    dialect_name = db.get_bind().dialect.name
    if dialect_name == "postgresql":
        postgresql_statement = postgresql_insert(AnaliseFundamentalistaSnapshot).values(**values)
        db.execute(postgresql_statement.on_conflict_do_update(index_elements=key_columns, set_=update_values))
    elif dialect_name == "sqlite":
        sqlite_statement = sqlite_insert(AnaliseFundamentalistaSnapshot).values(**values)
        db.execute(sqlite_statement.on_conflict_do_update(index_elements=key_columns, set_=update_values))
    else:  # pragma: no cover - dialetos de produção e teste possuem upsert nativo
        existing = _load_fundamentalista_snapshot(
            db,
            companhia,
            execution=execution,
            scope=scope,
            periodicidade=periodicidade,
            base_periodo=base_periodo,
            horizonte_anos=horizonte_anos,
            as_of=as_of,
            include=include,
        )
        if existing is None:
            db.add(AnaliseFundamentalistaSnapshot(**values))
        else:
            for field, value in update_values.items():
                setattr(existing, field, value)
    db.commit()


def obter_fundamentalista_com_metadata(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    periodicidade: AnalisePeriodicidade = "annual",
    base_periodo: AnaliseBasePeriodo = "fy",
    horizonte_anos: int = 5,
    as_of: date | None = None,
    include: str | None = None,
) -> FundamentalistaServiceResult:
    execution = _latest_successful_materialization(db, companhia, scope)
    generation = str(execution.id) if execution is not None else "runtime"
    if _settings.analise_fundamentalista_snapshot_enabled and execution is not None:
        snapshot = _load_fundamentalista_snapshot(
            db,
            companhia,
            execution=execution,
            scope=scope,
            periodicidade=periodicidade,
            base_periodo=base_periodo,
            horizonte_anos=horizonte_anos,
            as_of=as_of,
            include=include,
        )
        if snapshot is not None:
            try:
                response = AnaliseFundamentalistaResposta.model_validate(snapshot.payload)
            except Exception:
                logger.warning(
                    "Snapshot fundamentalista invalido; recompilando codigo_cvm=%s execution_id=%s",
                    companhia.codigo_cvm,
                    execution.id,
                )
            else:
                return FundamentalistaServiceResult(
                    response=response,
                    source="db_snapshot",
                    generation=generation,
                    fingerprint=snapshot.fingerprint,
                )

    response = _compile_fundamentalista(
        db,
        companhia,
        scope=scope,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        horizonte_anos=horizonte_anos,
        as_of=as_of,
        include=include,
    )
    fingerprint = _payload_fingerprint(response)
    source: Literal["compiled_canonical", "compiled_runtime"] = (
        "compiled_canonical" if response.resolution.mode == "canonical" else "compiled_runtime"
    )
    if (
        _settings.analise_fundamentalista_snapshot_enabled
        and execution is not None
        and response.resolution.mode == "canonical"
        and response.resolution.materialization_execution_id == str(execution.id)
    ):
        _save_fundamentalista_snapshot(
            db,
            companhia,
            execution=execution,
            response=response,
            fingerprint=fingerprint,
            scope=scope,
            periodicidade=periodicidade,
            base_periodo=base_periodo,
            horizonte_anos=horizonte_anos,
            as_of=as_of,
            include=include,
        )
    return FundamentalistaServiceResult(
        response=response,
        source=source,
        generation=generation,
        fingerprint=fingerprint,
    )


def obter_fundamentalista(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    periodicidade: AnalisePeriodicidade = "annual",
    base_periodo: AnaliseBasePeriodo = "fy",
    horizonte_anos: int = 5,
    as_of: date | None = None,
    include: str | None = None,
) -> AnaliseFundamentalistaResposta:
    return obter_fundamentalista_com_metadata(
        db,
        companhia,
        scope=scope,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        horizonte_anos=horizonte_anos,
        as_of=as_of,
        include=include,
    ).response


def prewarm_fundamentalista_snapshot(
    db: Session,
    companhia: Companhia,
    execution: AnaliseMaterializacaoExecucao,
) -> FundamentalistaServiceResult | None:
    if not _settings.analise_fundamentalista_prewarm_enabled:
        return None
    summary_facts = (execution.summary or {}).get("fact_revisions", 0)
    if summary_facts == 0:
        return None
    clear_analysis_session_cache(db)
    result = obter_fundamentalista_com_metadata(
        db,
        companhia,
        scope=cast(AnaliseEscopo, execution.escopo),
        periodicidade="annual",
        base_periodo="fy",
        horizonte_anos=5,
        as_of=None,
        include=None,
    )
    if result.response.resolution.materialization_execution_id != str(execution.id):
        raise RuntimeError("Snapshot fundamentalista nao foi produzido pela execucao canonica atual.")
    return result


def obter_fundamentalista_eventos(
    db: Session,
    companhia: Companhia,
    *,
    scope: AnaliseEscopo = "consolidated",
    periodicidade: AnalisePeriodicidade = "annual",
    base_periodo: AnaliseBasePeriodo = "fy",
    horizonte_anos: int = 5,
    as_of: date | None = None,
    bucket: str | None = None,
    familias: list[str] | None = None,
    severidades: list[str] | None = None,
    cursor: str | None = None,
    limit: int = 25,
) -> AnaliseFundamentalistaEventosResposta:
    offset = _decode_cursor(cursor)
    safe_limit = min(max(limit, 1), 100)
    eventos_res = obter_eventos(db, companhia, as_of=as_of)

    max_date = as_of or date.today()
    min_year = max_date.year - horizonte_anos + 1
    filtered = [
        event
        for event in eventos_res.eventos
        if event.occurred_at <= max_date and event.occurred_at.year >= min_year
    ]
    if bucket:
        start, end = _bucket_bounds(bucket, as_of)
        filtered = [event for event in filtered if start <= event.occurred_at <= end]
    if familias:
        family_set = set(familias)
        filtered = [event for event in filtered if event.family in family_set]
    if severidades:
        severity_set = set(severidades)
        filtered = [event for event in filtered if event.severity in severity_set]

    filtered.sort(key=lambda item: (item.occurred_at, item.event_id), reverse=True)
    page = filtered[offset:offset + safe_limit]
    next_cursor = _encode_cursor(offset + safe_limit) if offset + safe_limit < len(filtered) else None
    return AnaliseFundamentalistaEventosResposta(
        companhia=_companhia_resumo(companhia),
        calculation_version=CALCULATION_VERSION,
        escopo=scope,
        periodicidade=periodicidade,
        base_periodo=base_periodo,
        horizonte_anos=horizonte_anos,
        as_of=as_of,
        bucket=bucket,
        items=page,
        next_cursor=next_cursor,
    )


def obter_evidencia_trilha(
    db: Session,
    companhia: Companhia,
    evidence_id: str,
    *,
    depth: int = 1,
    limit: int = 12,
    types: list[Literal["observation", "signal", "event", "document", "restatement"]] | None = None,
) -> AnaliseEvidenceTrailResponse:
    if depth != 1:
        raise ValueError("A trilha focal suporta apenas depth=1 neste contrato.")
    capped_limit = min(max(limit, 1), 12)
    detail = obter_evidencia_detalhe(db, companhia, evidence_id)
    root_type = detail.type
    root_node = AnaliseEvidenceGraphNode(
        id=evidence_id,
        type=root_type,
        label=detail.label,
        period_id=detail.period_id,
        severity=None,
        evidence_id=evidence_id,
    )
    if types and root_type not in types:
        return AnaliseEvidenceTrailResponse(root_evidence_id=evidence_id, nodes=[], edges=[], truncated=False)

    allowed_types = set(types or ["observation", "signal", "event", "document", "restatement"])
    nodes: list[AnaliseEvidenceGraphNode] = [root_node]
    edges: list[AnaliseEvidenceGraphEdge] = []
    seen = {evidence_id}
    truncated = False

    relation_to_edge = {
        "derivada_de": "derivada_de",
        "comparada_com": "comparada_com",
        "reportada_em": "reportada_em",
        "acionou_sinal": "acionou_sinal",
        "reapresentada_por": "reapresentada_por",
        "relacionada_a_evento": "relacionada_a_evento",
    }
    for relationship in detail.relationships:
        if len(nodes) >= capped_limit:
            truncated = True
            break
        relation = relation_to_edge.get(relationship.relation_type)
        if relation is None:
            continue
        target_id = relationship.target_id
        target_type: Literal["observation", "signal", "event", "document", "restatement"] = "document" if target_id.startswith(("http://", "https://", "formula_", "conta_")) else "observation"
        if target_type not in allowed_types:
            continue
        if target_id not in seen:
            nodes.append(
                AnaliseEvidenceGraphNode(
                    id=target_id,
                    type=target_type,
                    label=relationship.note,
                    period_id=detail.period_id,
                    severity=None,
                    evidence_id=target_id if target_id.startswith("ev::") else None,
                )
            )
            seen.add(target_id)
        edges.append(
            AnaliseEvidenceGraphEdge(
                id=f"edge_{evidence_id}_{relationship.relation_type}_{target_id}",
                source=evidence_id,
                target=target_id,
                relation=cast(
                    Literal["derivada_de", "comparada_com", "reportada_em", "acionou_sinal", "reapresentada_por", "relacionada_a_evento"],
                    relation,
                ),
            )
        )

    return AnaliseEvidenceTrailResponse(
        root_evidence_id=evidence_id,
        nodes=nodes,
        edges=edges,
        truncated=truncated,
    )


def obter_evidencia_detalhe(
    db: Session,
    companhia: Companhia,
    evidence_id: str,
) -> AnaliseFundamentalistaEvidenciaDetalhe:
    parts = evidence_id.split("::")
    if len(parts) < 4 or parts[0] != "ev":
        raise ValueError("Formato de evidence_id invalido.")
    
    try:
        cvm_code = int(parts[1])
    except ValueError as e:
        raise ValueError("Codigo CVM no evidence_id invalido.") from e
        
    if cvm_code != companhia.codigo_cvm:
        raise PermissionError("A evidencia solicitada nao pertence a companhia indicada.")

    # Context resolution parameters
    scope_param: AnaliseEscopo = "consolidated"
    as_of_param = None
    base_periodo_param: AnaliseBasePeriodo = "fy"
    
    if len(parts) >= 7 and parts[3] in ("consolidated", "individual"):
        scope_param = cast(AnaliseEscopo, parts[3])
        as_of_str = parts[4]
        if as_of_str != "none":
            as_of_param = date.fromisoformat(as_of_str)
        base_periodo_param = cast(AnaliseBasePeriodo, parts[5])
        ev_type = parts[2]
        id_part_start = 6
    else:
        ev_type = parts[2]
        id_part_start = 3

    as_of_str_val = as_of_param.isoformat() if as_of_param else "none"
    def make_ev_id_with_context(type_name: str, *sub_parts: str) -> str:
        detail_part = "::".join(sub_parts)
        return f"ev::{companhia.codigo_cvm}::{type_name}::{scope_param}::{as_of_str_val}::{base_periodo_param}::{detail_part}"

    if ev_type == "metric":
        metric_id = parts[id_part_start]
        period_id = parts[id_part_start + 1]
        
        if "YTDQ" in period_id:
            periodicidade: AnalisePeriodicidade = "quarterly"
            base_periodo: AnaliseBasePeriodo = "ytd"
        elif "-Q" in period_id:
            periodicidade = "quarterly"
            base_periodo = "quarter"
        else:
            periodicidade = "annual"
            base_periodo = "fy"

        series_res = obter_series(
            db,
            companhia,
            metricas=[metric_id],
            periodicidade=periodicidade,
            base_periodo=base_periodo,
            scope=scope_param,
            as_of=as_of_param,
        )
        matched_obs = None
        for obs in series_res.observacoes:
            if obs.period_id == period_id:
                matched_obs = obs
                break
                
        if matched_obs is None:
            raise KeyError(f"Observacao {metric_id} para o periodo {period_id} nao encontrada.")

        spec = METRIC_SPECS.get(metric_id)
        metric_item = None
        if spec:
            metric_item = AnaliseMetricaCatalogoItem(
                id=spec.metric_id,
                nome=spec.nome,
                type=spec.metric_type,
                unit=spec.unit,
                formula=spec.formula,
                direction=spec.direction,
                contas_cvm_candidatas=list(spec.candidate_accounts),
                estrategia_resolucao=spec.strategy,
                disponibilidades=list(spec.bases),
                period_nature=spec.period_nature,
                vertical_denominator_metric_id=spec.vertical_denominator_metric_id,
                limitations=list(spec.limitations),
                calculation_version=CALCULATION_VERSION,
            )

        doc_details = None
        if matched_obs.provenance:
            prov = matched_obs.provenance[0]
            doc_details = AnaliseEvidenceDocumentDetails(
                form=prov.form,
                document_id=prov.document_id,
                version=prov.version,
                filed_at=prov.filed_at,
                link_download=prov.link_download,
            )

        relationships = []
        if spec and spec.formula:
            relationships.append(AnaliseEvidenceRelationship(
                target_id=f"formula_{spec.formula}",
                relation_type="derivada_de",
                note=f"Calculado com base na formula: {spec.formula}"
            ))

        return AnaliseFundamentalistaEvidenciaDetalhe(
            evidence_id=evidence_id,
            type="observation",
            label=f"Métrica {metric_id} no período {period_id}",
            period_id=period_id,
            metric=metric_item,
            observation=matched_obs,
            document=doc_details,
            relationships=relationships,
        )

    elif ev_type == "signal":
        rule_id = parts[id_part_start]
        period_id = parts[id_part_start + 1]

        sinais_res = obter_sinais(db, companhia, scope=scope_param, as_of=as_of_param)
        matched_sig = None
        for sig in sinais_res.sinais:
            if sig.rule_id == rule_id and sig.period_id == period_id:
                matched_sig = sig
                break

        if matched_sig is None:
            raise KeyError("Sinal nao encontrado.")

        relationships = []
        for ev in matched_sig.evidence:
            if ev.metric_id and ev.period_id:
                relationships.append(AnaliseEvidenceRelationship(
                    target_id=make_ev_id_with_context("metric", ev.metric_id, ev.period_id),
                    relation_type="acionou_sinal",
                    note=f"Métrica de suporte: {ev.metric_id}"
                ))

        return AnaliseFundamentalistaEvidenciaDetalhe(
            evidence_id=evidence_id,
            type="signal",
            label=f"Sinal: {matched_sig.title}",
            period_id=period_id,
            relationships=relationships,
        )

    elif ev_type == "event":
        event_id = parts[id_part_start]
        eventos_res = obter_eventos(db, companhia, as_of=as_of_param)
        matched_evt = None
        for evt in eventos_res.eventos:
            if evt.event_id == event_id:
                matched_evt = evt
                break

        if matched_evt is None:
            raise KeyError("Evento nao encontrado.")

        relationships = []
        if matched_evt.link_documento:
            relationships.append(AnaliseEvidenceRelationship(
                target_id=matched_evt.link_documento,
                relation_type="relacionada_a_evento",
                note="Link externo do documento do evento"
            ))

        doc_details = None
        if matched_evt.link_documento:
            doc_details = AnaliseEvidenceDocumentDetails(
                form="DFP" if "dfp" in matched_evt.link_documento.lower() else "ITR",
                document_id=None,
                version=None,
                filed_at=matched_evt.occurred_at,
                link_download=matched_evt.link_documento,
            )

        return AnaliseFundamentalistaEvidenciaDetalhe(
            evidence_id=evidence_id,
            type="event",
            label=f"Evento: {matched_evt.title}",
            period_id=matched_evt.period_id,
            relationships=relationships,
            document=doc_details,
        )

    elif ev_type == "restatement":
        period_id = parts[id_part_start]
        version = int(parts[id_part_start + 1]) if len(parts) > (id_part_start + 1) and parts[id_part_start + 1].isdigit() else None

        restatements_res = obter_restatements(db, companhia, scope=scope_param, as_of=as_of_param)
        matched_rest = None
        for r in restatements_res.restatements:
            if r.period_id == period_id and (version is None or r.current_version == version):
                matched_rest = r
                break

        if matched_rest is None:
            raise KeyError("Reapresentação nao encontrada.")

        relationships = []
        for changed in matched_rest.changed_accounts:
            relationships.append(AnaliseEvidenceRelationship(
                target_id=f"conta_{changed.account_code}",
                relation_type="reapresentada_por",
                note=f"Conta alterada: {changed.account_code}. Anterior: {changed.before_value}, Atual: {changed.after_value}"
            ))

        doc_details = None
        if matched_rest.document_link:
            doc_details = AnaliseEvidenceDocumentDetails(
                form=matched_rest.form,
                document_id=None,
                version=matched_rest.current_version,
                filed_at=matched_rest.restated_at,
                link_download=matched_rest.document_link,
            )

        return AnaliseFundamentalistaEvidenciaDetalhe(
            evidence_id=evidence_id,
            type="restatement",
            label=f"Reapresentação do período {period_id}",
            period_id=period_id,
            relationships=relationships,
            document=doc_details,
        )

    else:
        raise ValueError("Tipo de evidencia nao suportado ou desconhecido.")
