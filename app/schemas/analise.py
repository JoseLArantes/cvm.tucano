from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.comum import CanonicalDecimal, Paginacao

METRICAS_POR_ACAO_DESCRICAO = (
    "**Métricas por ação (BRL/ação).** Use `lpa_basico_<classe>`, `lpa_diluido_<classe>` ou `vpa`. "
    "As classes são `on`, `pn`, `pna`, `pnb`, `pnc`, `pnd` e `pne`, identificadas pelo rótulo da conta filha "
    "de 3.99.01 ou 3.99.02 na DRE. O LPA usa o valor publicado sem o multiplicador de escala da DRE "
    "(`value_source=reported`). A base `fy` lê o DFP corrente. As bases `quarter` e `ytd` selecionam datas distintas "
    "no ITR. O LPA do trimestre depende de declaração explícita, inclusive em Q4. "
    "O VPA é uma posição de fechamento (`value_source=derived_from_formula`). Divide o PL atribuível à controladora "
    "pelas ações integralizadas menos as de tesouraria. No consolidado, usa 2.03 menos 2.03.09. No individual, usa 2.03. "
    "O balanço e a composição de capital pertencem ao mesmo emissor, formulário, data e versão. "
    "Nas comparações, a variação absoluta mantém BRL/ação e a relativa usa `ratio`.\n\n"
    "O corte `as_of` seleciona a versão elegível pela data de recebimento, usando a data de referência "
    "quando esse metadado está ausente. A proveniência expõe a conta ou a composição de capital, documento, "
    "versão e, quando disponíveis, rótulo, arquivo e linha. "
    "Faltas são descritas em `indisponibilidades`: `MISSING_REPORTED_LPA`, `CONFLICTING_REPORTED_LPA`, "
    "`MISSING_SOURCE_FACT`, `MISSING_FORMULA_COMPONENT`, `AMBIGUOUS_BALANCE`, "
    "`INCOMPATIBLE_CURRENCY` ou `INVALID_SHARES_OUTSTANDING`.\n\n"
    "Exemplos de observações da Petrobras: `lpa_basico_on` em FY2025 tem `value: \"8.54\"`; "
    "em 2026-Q2 tem `value: \"4.07\"`; em 2026-YTDQ2 tem `value: \"6.6\"`. "
    "O `vpa` de FY2025 é aproximadamente `32.26`. Se faltar composição de capital da versão selecionada, "
    "a indisponibilidade de `vpa` usa `reason_code: MISSING_FORMULA_COMPONENT` e `missing: [composicao_capital]`."
)

CalculationVersion = Literal["2026.2", "2026.3", "2026.4"]
AnalisePeriodicidade = Literal["annual", "quarterly"]
AnaliseBasePeriodo = Literal["fy", "quarter", "ytd"]
AnaliseEscopo = Literal["consolidated", "individual"]
AnaliseNaturezaPeriodo = Literal["instant", "duration"]
AnaliseMetricType = Literal["stock", "flow", "ratio", "count"]
AnaliseUnit = Literal["BRL", "BRL/ação", "ratio", "percentage_point", "count", "shares", "index"]
AnaliseForm = Literal["DFP", "ITR", "DERIVED"]
AnaliseValueSource = Literal["reported", "derived_from_ytd_delta", "derived_from_dfp_minus_ytd", "derived_from_formula"]
AnaliseStatus = Literal["available", "unavailable"]
AnaliseSeverity = Literal["info", "warning", "critical"]
AnaliseCashBridgeRole = Literal["opening", "operating_cash", "capex", "adjustment", "free_cash"]
AnaliseEvidenceDossierGroup = Literal["available", "attention", "limitation"]
AnaliseEvidenceSourceStatus = Literal["available", "unavailable", "partial"]
AnaliseCoverage = Literal["complete", "partial", "missing"]
AnaliseComparisonKind = Literal["YoY", "QoQ", "CAGR", "VERTICAL", "BASE100"]
AnaliseResolutionMode = Literal["canonical", "runtime_fallback"]
AnaliseMaterializacaoStatus = Literal["running", "success", "failed"]
AnaliseMaterializacaoCampanhaStatus = Literal["pending", "running", "success", "failed", "partial"]
AnaliseComparisonUnit = Literal["BRL", "ratio", "percentage_point", "count", "shares", "index"]
AnaliseMaterializacaoGateStatus = Literal["green", "red"]
AnaliseMaterializacaoControlMode = Literal["auto", "paused"]
AnaliseMaterializacaoChunkStatus = Literal["queued", "running", "success", "failed", "stale", "cancelled"]
AnaliseMaterializacaoMode = Literal["full", "incremental"]
AnaliseDiagnosticoLayer = Literal[
    "raw",
    "canonical_context",
    "canonical_fact",
    "metric_calculation",
    "materialization",
    "scope",
    "filter",
]
AnaliseDiagnosticoReasonCode = Literal[
    "RAW_DATA_MISSING",
    "CANONICAL_CONTEXT_MISSING",
    "CANONICAL_FACTS_MISSING",
    "MATERIALIZATION_MISSING",
    "MATERIALIZATION_PENDING",
    "MATERIALIZATION_RUNNING",
    "MATERIALIZATION_FAILED",
    "SCOPE_MISMATCH",
    "PERIODICITY_MISMATCH",
    "BASE_PERIOD_MISMATCH",
    "METRIC_MAPPING_MISSING",
    "METRIC_INPUT_ACCOUNT_MISSING",
    "METRIC_CALCULATION_UNAVAILABLE",
    "INSUFFICIENT_SERIES_POINTS",
]
AnaliseDiagnosticoRemediationCode = Literal[
    "INGEST_SOURCE",
    "RUN_MATERIALIZATION",
    "WAIT_MATERIALIZATION",
    "REBUILD_CANONICAL_CONTEXT",
    "FIX_METRIC_MAPPING",
    "CHANGE_SCOPE",
    "CHANGE_PERIODICITY",
    "CHANGE_BASE_PERIOD",
    "SELECT_DIFFERENT_METRIC",
]
AnaliseMaterializacaoRepairMode = Literal["missing_only"]
AnaliseMaterializacaoAnoStatusCode = Literal[
    "missing",
    "pending",
    "queued",
    "running",
    "success",
    "failed",
    "stale",
    "skipped",
    "partial",
    "unknown",
]
AnaliseMaterializacaoRecoveryStatus = Literal["triggered", "recovered", "noop", "rejected"]
AnaliseMaterializacaoOperationalState = Literal[
    "active",
    "queued",
    "waiting_for_gate",
    "completion_pending",
    "stalled_recoverable",
    "stalled_unrecoverable",
    "terminal_success",
    "terminal_failed",
    "unknown",
]
AnaliseMaterializacaoReconcileDecision = Literal["auto", "mark_success", "mark_failed"]
AnaliseMaterializacaoRecoveryReasonCode = Literal[
    "PENDING_UNDISPATCHED",
    "STALE_CHUNK",
    "WAITING_FOR_GATE",
    "WAITING_FOR_SLOT",
    "CHUNK_IN_PROGRESS",
    "NO_PENDING_ITEMS",
    "CAMPAIGN_NOT_FOUND",
    "NOT_PENDING",
    "PENDING_RECOVERY_DISABLED",
]


class AnaliseLinkSet(BaseModel):
    series: str = Field(description="URL relativa para a serie analitica normalizada da companhia.")
    comparacoes: str = Field(description="URL relativa para as comparacoes analiticas prontas.")
    qualidade: str = Field(description="URL relativa para os diagnósticos de qualidade analitica.")
    sinais: str = Field(description="URL relativa para os sinais determinísticos.")
    eventos: str = Field(description="URL relativa para a timeline de eventos.")
    restatements: str = Field(description="URL relativa para o histórico de reapresentações.")
    governanca: str | None = Field(default=None, description="URL relativa para o bloco temporal de governança.")
    pessoas: str | None = Field(default=None, description="URL relativa para o bloco temporal de pessoas.")
    brief: str | None = Field(default=None, description="URL relativa para o brief analítico da companhia.")


class AnaliseCompanhiaResumo(BaseModel):
    codigo_cvm: int = Field(description="Código CVM da companhia.", examples=[9512])
    cnpj_companhia: str = Field(description="CNPJ normalizado da companhia.", examples=["33000167000101"])
    denominacao_social: str = Field(description="Denominação social da companhia.")
    situacao_registro: str | None = Field(default=None, description="Situação cadastral atual do registro da companhia.")


class AnaliseContextoPadrao(BaseModel):
    periodo_id: str = Field(description="Período padrão sugerido para consumo analítico.", examples=["FY2025"])
    periodicidade: AnalisePeriodicidade = Field(description="Periodicidade padrão do contexto.")
    escopo: AnaliseEscopo = Field(description="Escopo padrão do contexto.")


class AnaliseIssue(BaseModel):
    code: str = Field(description="Código estável da regra ou problema detectado.", examples=["MISSING_COMPARABLE_PERIOD"])
    severity: AnaliseSeverity = Field(description="Severidade do problema.")
    message: str = Field(description="Descrição objetiva do problema detectado.")
    affected_period_ids: list[str] = Field(
        default_factory=list,
        description="Lista de períodos afetados pela regra."
    )


class AnalisePeriodoDisponivel(BaseModel):
    period_id: str = Field(description="Identificador canônico do período.", examples=["FY2025", "2025-Q3", "2025-YTDQ3"])
    fiscal_year: int = Field(description="Ano fiscal do período.", examples=[2025])
    quarter: int | None = Field(default=None, description="Trimestre fiscal quando aplicável.", examples=[3])
    periodicidade: AnalisePeriodicidade = Field(description="Periodicidade da observação.")
    base_periodo: AnaliseBasePeriodo = Field(description="Base temporal usada para a observação.")
    period_nature: AnaliseNaturezaPeriodo = Field(description="Se a observação é posição em data (`instant`) ou duração (`duration`).")
    start_date: date | None = Field(default=None, description="Data inicial do período em ISO 8601.")
    end_date: date = Field(description="Data final do período em ISO 8601.")
    form: AnaliseForm = Field(description="Formulário principal que suporta esse período.")
    scope: AnaliseEscopo = Field(description="Escopo do período.")
    restated: bool = Field(description="Indica se o período usa documento reapresentado.")


class AnaliseQualidadeResumo(BaseModel):
    completude: AnaliseCoverage = Field(description="Cobertura dos períodos e componentes esperados.")
    comparabilidade: AnaliseCoverage = Field(description="Capacidade de comparar a série com períodos equivalentes.")
    consistencia: AnaliseCoverage = Field(description="Consistência entre períodos, versões e componentes calculados.")
    restatements: int = Field(description="Quantidade de documentos reapresentados considerados no contexto.")
    issues: list[AnaliseIssue] = Field(default_factory=list, description="Lista auditável de problemas e alertas detectados.")
    checked_at: datetime = Field(description="Momento da avaliação de qualidade em ISO 8601.")
    ruleset_version: CalculationVersion = Field(description="Versão do conjunto de regras de qualidade.")


class AnaliseResolutionMetadata(BaseModel):
    mode: AnaliseResolutionMode = Field(description="Origem efetiva da resposta: camada canônica persistida ou resolvedor em tempo de execução.")
    materialization_execution_id: str | None = Field(
        default=None,
        description="Identificador da execução de materialização que produziu a resposta canônica, quando aplicável.",
    )
    materialized_at: datetime | None = Field(
        default=None,
        description="Momento em que a materialização canônica usada pela resposta foi concluída.",
    )
    as_of: date | None = Field(
        default=None,
        description="Data de corte informacional efetivamente considerada na resposta.",
    )


class AnaliseMetricaDisponibilidade(BaseModel):
    metric_id: str = Field(description="Identificador estável da métrica.")
    period_ids: list[str] = Field(default_factory=list, description="Períodos em que a métrica está disponível no contexto consultado.")


class AnaliseManifestoResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    contexto_padrao: AnaliseContextoPadrao
    periodos_disponiveis: list[AnalisePeriodoDisponivel] = Field(description="Lista dos períodos analíticos disponíveis no contexto padrão.")
    periodos_disponiveis_por_metrica: list[AnaliseMetricaDisponibilidade] = Field(
        default_factory=list,
        description="Resumo compacto de disponibilidade por métrica no contexto padrão, para a UI decidir se um gráfico pode existir sem chamar `/series`.",
    )
    qualidade: AnaliseQualidadeResumo = Field(description="Resumo objetivo da qualidade analítica atual.")
    calculation_version: CalculationVersion = Field(description="Versão do motor analítico.")
    resolution: AnaliseResolutionMetadata = Field(description="Metadados da estratégia de resolução usada na resposta.")
    links: AnaliseLinkSet


class AnaliseMaterializacaoProgress(BaseModel):
    total_knowledge_dates: int | None = Field(default=None, description="Quantidade total de datas de conhecimento previstas para a execução.")
    processed_knowledge_dates: int | None = Field(default=None, description="Quantidade de datas de conhecimento já processadas.")
    current_known_from: date | None = Field(default=None, description="Data de conhecimento atualmente em processamento, quando aplicável.")
    progress_ratio: float | None = Field(default=None, description="Progresso estimado entre 0 e 1.")
    context_revisions: int | None = Field(default=None, description="Quantidade parcial de revisões de contexto acumuladas.")
    fact_revisions: int | None = Field(default=None, description="Quantidade parcial de revisões de fatos acumuladas.")


class AnaliseMaterializacaoLiveness(BaseModel):
    last_activity_at: datetime | None = Field(default=None, description="Última atividade persistida da execução, item ou chunk correlato.")
    age_seconds: int | None = Field(default=None, description="Idade da última atividade em segundos.")
    has_active_task: bool = Field(description="Indica task Celery correlata observada como ativa, reservada ou agendada.")
    task_inspection_available: bool = Field(description="Indica se a inspeção Celery estava disponível para comprovar liveness.")
    has_active_chunk: bool = Field(description="Indica chunk correlato em estado ativo com lease válido.")
    has_active_lease: bool = Field(description="Indica lease de chunk ainda válido.")
    is_stalled: bool = Field(description="Indica ausência de atividade além do threshold operacional.")
    stalled_threshold_seconds: int = Field(description="Threshold de inatividade usado na classificação.")


class AnaliseMaterializacaoCompletion(BaseModel):
    technical_progress_complete: bool = Field(description="Indica progresso técnico integral comprovado.")
    total_knowledge_dates: int | None = Field(default=None, description="Total técnico esperado.")
    processed_knowledge_dates: int | None = Field(default=None, description="Total técnico processado.")
    finalization_pending: bool = Field(description="Indica que falta apenas persistir a conclusão terminal.")
    reason_code: str = Field(description="Código estável da evidência de conclusão.")


class AnaliseMaterializacaoRecovery(BaseModel):
    eligible: bool = Field(description="Indica existência de estratégia de recuperação executável.")
    strategy: str | None = Field(default=None, description="Estratégia de recuperação suportada.")
    reason_code: str = Field(description="Código estável da elegibilidade ou ausência de fonte de recuperação.")


class AnaliseMaterializacaoAllowedAction(BaseModel):
    code: str = Field(description="Código estável da ação autorizada.")
    operation: Literal["POST"] = Field(description="Método HTTP da operação.")
    path: str = Field(description="Rota autoritativa da operação.")
    requires_confirmation: bool = Field(description="Indica necessidade de confirmação explícita.")
    reason_code: str = Field(description="Motivo estável para disponibilizar a ação.")


class AnaliseMaterializacaoExecucaoResumo(BaseModel):
    id: str = Field(description="Identificador da execução de materialização.")
    codigo_cvm: int = Field(description="Código CVM da companhia.")
    escopo: AnaliseEscopo = Field(description="Escopo societário materializado.")
    calculation_version: CalculationVersion = Field(description="Versão do motor analítico usada na execução.")
    status: AnaliseMaterializacaoStatus = Field(description="Estado atual ou final da materialização.")
    coverage_complete: bool = Field(description="Indica se a cobertura canônica foi completada com sucesso.")
    source: str = Field(description="Origem do disparo da materialização.")
    materialization_mode: AnaliseMaterializacaoMode = Field(description="Indica se a execução recompôs toda a história ou apenas uma janela incremental.")
    invalidated_from: date | None = Field(default=None, description="Primeira data de conhecimento recomposta na execução incremental, quando aplicável.")
    started_at: datetime | None = Field(default=None, description="Momento de início da execução.")
    finished_at: datetime | None = Field(default=None, description="Momento de conclusão da execução.")
    updated_at: datetime | None = Field(default=None, description="Último heartbeat ou atualização persistida pela execução.")
    elapsed_seconds: int | None = Field(default=None, description="Tempo decorrido da execução em segundos.")
    estimated_remaining_seconds: int | None = Field(default=None, description="Tempo restante estimado em segundos, quando o progresso parcial permite cálculo.")
    estimated_finish_at: datetime | None = Field(default=None, description="Estimativa de conclusão baseada no progresso atual, quando disponível.")
    campanha_id: str | None = Field(default=None, description="Identificador da campanha de materialização associada, quando houver.")
    campanha_item_id: str | None = Field(default=None, description="Identificador do item da campanha associado a esta execução, quando houver.")
    chunk_execucao_id: str | None = Field(default=None, description="Identificador do chunk de materialização associado, quando houver.")
    queue_name: str | None = Field(default=None, description="Nome da fila Celery usada para executar a materialização.")
    position_in_chunk: int | None = Field(default=None, description="Posição do item dentro do chunk processado, quando aplicável.")
    window_total_knowledge_dates: int | None = Field(default=None, description="Quantidade total de datas de conhecimento no recorte efetivamente processado pela execução.")
    window_processed_knowledge_dates: int | None = Field(default=None, description="Quantidade já processada no recorte efetivo da execução.")
    inserted_context_revisions: int | None = Field(default=None, description="Quantidade de revisões de contexto inseridas por esta execução.")
    inserted_fact_revisions: int | None = Field(default=None, description="Quantidade de revisões de fatos inseridas por esta execução.")
    closed_context_revisions: int | None = Field(default=None, description="Quantidade de revisões de contexto antigas encerradas por esta execução.")
    closed_fact_revisions: int | None = Field(default=None, description="Quantidade de revisões de fatos antigas encerradas por esta execução.")
    deleted_future_context_revisions: int | None = Field(default=None, description="Quantidade de revisões futuras de contexto removidas por substituição.")
    deleted_future_fact_revisions: int | None = Field(default=None, description="Quantidade de revisões futuras de fatos removidas por substituição.")
    progress: AnaliseMaterializacaoProgress = Field(description="Resumo estruturado do progresso da execução.")
    operational_state: AnaliseMaterializacaoOperationalState = Field(description="Classificação operacional derivada de estado, liveness, progresso e recuperação.")
    reason_code: str = Field(description="Motivo estável da classificação operacional.")
    liveness: AnaliseMaterializacaoLiveness = Field(description="Evidências de atividade da execução.")
    completion: AnaliseMaterializacaoCompletion = Field(description="Evidências de conclusão técnica e finalização.")
    recovery: AnaliseMaterializacaoRecovery = Field(description="Elegibilidade e estratégia de recuperação.")
    allowed_actions: list[AnaliseMaterializacaoAllowedAction] = Field(default_factory=list, description="Operações atualmente autorizadas pelo backend.")
    has_action_required: bool = Field(description="Indica se existe ao menos uma ação operacional autorizada.")


class AnaliseMaterializacaoExecucaoDetalhe(AnaliseMaterializacaoExecucaoResumo):
    summary: dict[str, object] = Field(description="Resumo bruto persistido pela execução, preservado para auditoria operacional.")


class AnaliseMaterializacaoExecucoesResumo(BaseModel):
    total: int = Field(description="Total de execuções encontradas para os filtros aplicados.")
    running: int = Field(description="Quantidade de execuções em andamento.")
    success: int = Field(description="Quantidade de execuções concluídas com sucesso.")
    failed: int = Field(description="Quantidade de execuções com falha.")
    status_counts: dict[str, int] = Field(default_factory=dict, description="Contagens por status persistido para os filtros aplicados.")
    operational_counts: dict[str, int] = Field(default_factory=dict, description="Contagens por estado operacional derivado para os filtros aplicados.")


class AnaliseMaterializacaoExecucoesListaResposta(BaseModel):
    dados: list[AnaliseMaterializacaoExecucaoResumo] = Field(description="Lista paginada de execuções de materialização.")
    paginacao: Paginacao = Field(description="Metadados de paginação da listagem.")
    resumo: AnaliseMaterializacaoExecucoesResumo = Field(description="Resumo agregado para os mesmos filtros da listagem.")


class AnaliseMaterializacaoAnoStatus(BaseModel):
    ano: int = Field(description="Ano fiscal coberto ou aguardado pela materialização.", examples=[2025])
    period_id: str | None = Field(default=None, description="Período canônico principal associado ao status do ano, quando aplicável.")
    status: AnaliseMaterializacaoAnoStatusCode | str = Field(description="Estado derivado para o ano fiscal.")
    escopo: AnaliseEscopo = Field(description="Escopo societário avaliado.")
    has_context_revision: bool | None = Field(default=None, description="Indica se existe revisão de contexto canônica cobrindo o período.")
    has_fact_revision: bool | None = Field(default=None, description="Indica se existe ao menos uma revisão de fato canônica para o período.")
    metrics_count: int | None = Field(default=None, description="Quantidade de métricas canônicas disponíveis para o período.")
    unavailable_count: int | None = Field(default=None, description="Quantidade de indisponibilidades canônicas registradas para o período.")
    coverage_complete: bool | None = Field(default=None, description="Indica se a execução associada declarou cobertura canônica completa.")
    materialized_at: datetime | None = Field(default=None, description="Momento de conclusão da materialização associada ao ano.")
    started_at: datetime | None = Field(default=None, description="Momento de início da execução ou item associado.")
    finished_at: datetime | None = Field(default=None, description="Momento de fim da execução ou item associado.")
    updated_at: datetime | None = Field(default=None, description="Última atualização operacional associada ao ano.")
    execution_id: str | None = Field(default=None, description="Identificador da execução de materialização associada.")
    materialization_execution_id: str | None = Field(default=None, description="Alias de `execution_id` para consumidores que usam nomenclatura explícita.")
    calculation_version: CalculationVersion | str | None = Field(default=None, description="Versão do motor analítico usada.")
    source: str | None = Field(default=None, description="Origem do disparo da materialização.")
    materialization_mode: AnaliseMaterializacaoMode | str | None = Field(default=None, description="Modo de materialização associado.")
    message: str | None = Field(default=None, description="Mensagem operacional, como erro de item ou indicação de fila.")


class AnaliseMaterializacaoPeriodoStatus(BaseModel):
    period_id: str = Field(description="Período canônico avaliado.")
    ano: int = Field(description="Ano fiscal do período.")
    periodicidade: AnalisePeriodicidade = Field(description="Periodicidade do período.")
    base_periodo: AnaliseBasePeriodo = Field(description="Base temporal do período.")
    escopo: AnaliseEscopo = Field(description="Escopo societário.")
    has_context_revision: bool = Field(description="Indica se a revisão de contexto canônica lista o período.")
    has_fact_revision: bool = Field(description="Indica se existe ao menos uma revisão de fato para o período.")
    metrics_count: int = Field(description="Quantidade de métricas disponíveis no período.")
    unavailable_count: int = Field(description="Quantidade de indisponibilidades registradas no período.")
    coverage_complete: bool | None = Field(default=None, description="Cobertura da última execução relevante.")


class AnaliseMaterializacaoCompanhiaStatusResposta(BaseModel):
    codigo_cvm: int = Field(description="Código CVM consultado.")
    escopo: AnaliseEscopo = Field(description="Escopo societário consultado.")
    status: AnaliseMaterializacaoAnoStatusCode | str = Field(description="Estado operacional consolidado para a companhia e escopo.")
    coverage_complete: bool | None = Field(default=None, description="Cobertura da execução mais relevante para a companhia e escopo.")
    latest_execution: AnaliseMaterializacaoExecucaoResumo | None = Field(default=None, description="Última execução conhecida para a companhia e escopo.")
    active_item: AnaliseMaterializacaoCampanhaItemPreview | None = Field(default=None, description="Item ativo ou pendente mais relevante quando ainda não há execução corrente.")
    anos: list[AnaliseMaterializacaoAnoStatus] = Field(default_factory=list, description="Status derivado por ano fiscal.")
    periodos_detalhe: list[AnaliseMaterializacaoPeriodoStatus] = Field(default_factory=list, description="Detalhe por período canônico conhecido para explicar lacunas de materialização.")
    dados: list[AnaliseMaterializacaoAnoStatus] = Field(default_factory=list, description="Alias de `anos` para consumidores genéricos.")
    periodos: list[AnaliseMaterializacaoAnoStatus] = Field(default_factory=list, description="Alias de `anos` para consumidores orientados a períodos.")
    materializacoes: list[AnaliseMaterializacaoAnoStatus] = Field(default_factory=list, description="Alias de `anos` para consumidores legados da API.")
    status_por_ano: dict[str, AnaliseMaterializacaoAnoStatus] = Field(default_factory=dict, description="Mapa de ano fiscal para status derivado.")
    generated_at: datetime = Field(description="Momento em que o snapshot foi produzido.")
    updated_at: datetime | None = Field(default=None, description="Última atualização conhecida entre execução, item e revisão canônica.")


class AnaliseMaterializacaoRepairRequest(BaseModel):
    escopo: AnaliseEscopo = Field(default="consolidated", description="Escopo societário a reparar.")
    period_ids: list[str] = Field(description="Períodos canônicos solicitados para reparo, como `FY2023` ou `2023-Q3`.")
    metricas: list[str] = Field(default_factory=list, description="Métricas usadas para validar e explicar o reparo; a recomposição real é por companhia/escopo/janela.")
    mode: AnaliseMaterializacaoRepairMode = Field(default="missing_only", description="Modo operacional do reparo. No primeiro corte, apenas lacunas são aceitas.")


class AnaliseMaterializacaoRepairItem(BaseModel):
    period_id: str = Field(description="Período avaliado para reparo.")
    accepted: bool = Field(description="Indica se o período entrou na campanha de reparo.")
    reason_code: AnaliseDiagnosticoReasonCode | str = Field(description="Código estável da aceitação ou rejeição.")
    reason_message: str = Field(description="Mensagem objetiva da decisão.")
    remediation_code: AnaliseDiagnosticoRemediationCode | None = Field(default=None, description="Ação recomendada quando o item foi rejeitado ou exige espera.")
    remediation_message: str | None = Field(default=None, description="Mensagem operacional recomendada.")


class AnaliseMaterializacaoRepairResposta(BaseModel):
    status: Literal["accepted", "partial", "rejected"] = Field(description="Resultado consolidado da solicitação de repair.")
    campanha_id: str | None = Field(default=None, description="Campanha criada para executar o reparo, quando houver itens aceitos.")
    accepted_items: list[AnaliseMaterializacaoRepairItem] = Field(default_factory=list, description="Períodos aceitos para reparo.")
    rejected_items: list[AnaliseMaterializacaoRepairItem] = Field(default_factory=list, description="Períodos rejeitados com motivo acionável.")
    reason_code: AnaliseDiagnosticoReasonCode | str = Field(description="Motivo consolidado da resposta.")
    dispatcher_enqueued: bool = Field(description="Indica se o orquestrador de materialização foi enfileirado.")
    gate_status: AnaliseMaterializacaoGateStatus = Field(description="Status do gate de materialização no momento da solicitação.")
    triggered_at: datetime = Field(description="Momento da avaliação e criação do repair.")


class AnaliseCoveragePeriodoItem(BaseModel):
    period_id: str = Field(description="Período canônico avaliado.")
    ano: int = Field(description="Ano fiscal.")
    periodicidade: AnalisePeriodicidade = Field(description="Periodicidade do período.")
    base_periodo: AnaliseBasePeriodo = Field(description="Base temporal do período.")
    escopo: AnaliseEscopo = Field(description="Escopo societário.")
    form: AnaliseForm = Field(description="Formulário ou origem principal do período.")
    has_raw_data: bool = Field(description="Indica se há linhas brutas/promovidas suficientes para listar o período.")
    has_canonical_context: bool = Field(description="Indica se a camada canônica possui contexto para o período.")
    has_canonical_facts: bool = Field(default=False, description="Indica se existe ao menos uma revisão de fato canônica, disponível ou indisponível, para o período.")
    has_materialized_metrics: bool = Field(default=False, description="Indica se a materialização produziu métricas disponíveis para o período.")
    has_series: bool = Field(description="Indica se há ao menos uma métrica canônica disponível para o período.")
    metrics_count: int = Field(default=0, description="Quantidade de métricas canônicas disponíveis para o período.")
    unavailable_count: int = Field(default=0, description="Quantidade de métricas canônicas avaliadas como indisponíveis para o período.")
    metrics_available: list[str] = Field(default_factory=list, description="Métricas disponíveis na camada canônica para o período.")
    metrics_unavailable: list[str] = Field(default_factory=list, description="Métricas avaliadas e indisponíveis na camada canônica para o período.")
    latest_execution_id: str | None = Field(default=None, description="Última execução de materialização bem-sucedida considerada.")
    materialized_at: datetime | None = Field(default=None, description="Momento em que a materialização considerada terminou.")


class AnaliseCoverageResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    escopo: AnaliseEscopo
    as_of: date | None = Field(default=None, description="Data de corte informacional considerada.")
    resolution: AnaliseResolutionMetadata = Field(description="Metadados da camada canônica usada para a cobertura.")
    periodos: list[AnaliseCoveragePeriodoItem] = Field(description="Matriz autoritativa de cobertura por período.")


class AnaliseSeriesDiagnosticoMetricReason(BaseModel):
    metric_id: str = Field(description="Métrica rejeitada ou indisponível.")
    reason_code: AnaliseDiagnosticoReasonCode = Field(description="Código estável da causa principal.")
    reason_message: str = Field(description="Mensagem objetiva da causa.")
    layer: AnaliseDiagnosticoLayer = Field(description="Camada do pipeline onde a lacuna foi encontrada.")
    remediation_code: AnaliseDiagnosticoRemediationCode = Field(description="Código estável da ação recomendada.")
    remediation_message: str = Field(description="Ação operacional ou de dados recomendada.")


class AnaliseSeriesDiagnosticoPeriodo(BaseModel):
    period_id: str = Field(description="Período avaliado.")
    ano: int = Field(description="Ano fiscal.")
    quarter: int | None = Field(default=None, description="Trimestre fiscal quando aplicável.")
    returned_metrics: list[str] = Field(default_factory=list, description="Métricas retornadas em `/series` para o período.")
    rejected_metrics: list[str] = Field(default_factory=list, description="Métricas solicitadas que não foram retornadas.")
    unavailable_reasons: list[AnaliseSeriesUnavailable] = Field(default_factory=list, description="Motivos objetivos de indisponibilidade por métrica.")
    missing_accounts: list[str] = Field(default_factory=list, description="Contas CVM candidatas ausentes para as métricas rejeitadas.")
    missing_forms: list[AnaliseForm] = Field(default_factory=list, description="Formulários esperados e ausentes para o período.")
    scope_mismatch: bool = Field(description="Indica se existe dado bruto no outro escopo, mas não no escopo solicitado.")
    materialization_mismatch: bool = Field(description="Indica se há dado bruto candidato, mas falta contexto ou fato canônico para o período no escopo solicitado.")
    has_raw_data: bool = Field(default=False, description="Indica se há dado bruto promovido para o período no escopo solicitado.")
    has_canonical_context: bool = Field(default=False, description="Indica se a revisão de contexto canônico lista o período.")
    has_canonical_facts: bool = Field(default=False, description="Indica se há fatos canônicos disponíveis ou indisponíveis para o período.")
    has_materialized_metrics: bool = Field(default=False, description="Indica se há métricas materializadas disponíveis para o período.")
    materialization_status: str | None = Field(default=None, description="Status operacional de materialização mais relevante para o período.")
    materialization_execution_id: str | None = Field(default=None, description="Execução de materialização mais relevante para o período.")
    latest_execution_id: str | None = Field(default=None, description="Alias operacional da última execução relevante.")
    metrics_count: int = Field(default=0, description="Quantidade de métricas canônicas disponíveis para o período.")
    unavailable_count: int = Field(default=0, description="Quantidade de métricas canônicas indisponíveis para o período.")
    metric_reasons: list[AnaliseSeriesDiagnosticoMetricReason] = Field(default_factory=list, description="Motivos acionáveis por métrica rejeitada.")


class AnaliseSeriesDiagnosticoResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    periodicidade: AnalisePeriodicidade
    base_periodo: AnaliseBasePeriodo
    escopo: AnaliseEscopo
    horizonte_anos: int | None = Field(default=None, description="Horizonte anual efetivamente aplicado, quando aplicável.")
    resolution: AnaliseResolutionMetadata = Field(description="Metadados da estratégia de resolução usada por `/series`.")
    requested_metrics: list[str] = Field(description="Métricas solicitadas e reconhecidas pelo backend.")
    candidate_periods: list[str] = Field(description="Períodos candidatos identificados nos dados brutos para os filtros.")
    returned_periods: list[str] = Field(description="Períodos que retornaram ao menos uma observação.")
    rejected_periods: list[AnaliseSeriesDiagnosticoPeriodo] = Field(description="Períodos com lacunas explicáveis por métrica, forma, escopo ou materialização.")
    unavailable_reasons: list[AnaliseSeriesUnavailable] = Field(description="Lista consolidada de indisponibilidades produzidas pelo resolvedor.")
    issues: list[AnaliseIssue] = Field(default_factory=list, description="Problemas contextuais detectados durante a resolução.")


class AnaliseMaterializacaoFilaSnapshot(BaseModel):
    workers_reporting: int = Field(description="Quantidade de workers Celery que responderam ao inspect.")
    materialization_active_tasks: int = Field(description="Quantidade de tasks de materialização ativas nos workers.")
    materialization_reserved_tasks: int = Field(description="Quantidade de tasks de materialização reservadas nos workers.")
    materialization_scheduled_tasks: int = Field(description="Quantidade de tasks de materialização agendadas nos workers.")
    materialization_orchestrator_active_tasks: int = Field(description="Quantidade de tasks orquestradoras de campanhas ativas.")
    materialization_chunk_active_tasks: int = Field(description="Quantidade de tasks de chunk ativas.")
    materialization_queue_depth: int | None = Field(default=None, description="Profundidade observada da fila de chunks e materializações individuais, quando disponível.")
    materialization_control_queue_depth: int | None = Field(default=None, description="Profundidade observada da fila exclusiva de orquestração e varreduras de controle, quando disponível.")


class AnaliseMaterializacaoCampanhaResumo(BaseModel):
    campanha_id: str = Field(description="Identificador da campanha.")
    source: str = Field(description="Origem do disparo da campanha.")
    status: AnaliseMaterializacaoCampanhaStatus = Field(description="Estado atual ou final da campanha.")
    chunk_size: int = Field(description="Tamanho configurado de chunk por campanha.")
    total_items: int = Field(description="Quantidade total de itens na campanha.")
    processed_items: int = Field(description="Quantidade de itens já concluídos, incluindo skipped.")
    pending_items: int = Field(description="Quantidade de itens pendentes.")
    running_items: int = Field(description="Quantidade de itens em processamento.")
    failed_items: int = Field(description="Quantidade de itens com falha.")
    skipped_items: int = Field(description="Quantidade de itens deduplicados/skipped.")
    progress_ratio: float | None = Field(default=None, description="Progresso estimado entre 0 e 1.")
    started_at: datetime | None = Field(default=None, description="Momento de início da campanha.")
    updated_at: datetime | None = Field(default=None, description="Último heartbeat da campanha.")
    estimated_remaining_seconds: int | None = Field(default=None, description="Tempo restante estimado para concluir a campanha, quando disponível.")
    active_chunks: int = Field(default=0, description="Quantidade de chunks ativos atualmente associados à campanha.")
    active_chunk_id: str | None = Field(default=None, description="Chunk ativo atualmente associado à campanha, quando houver.")
    active_chunk_lease_expires_at: datetime | None = Field(default=None, description="Momento de expiração do lease do chunk ativo, quando houver.")
    active_chunk_ids_preview: list[str] = Field(default_factory=list, description="Preview dos identificadores dos chunks ativos atuais da campanha.")
    stale_chunks: int = Field(default=0, description="Quantidade de chunks stale associados à campanha.")
    wait_reason: str | None = Field(default=None, description="Motivo atual de espera, quando a campanha não está progredindo.")
    recovery_state: str | None = Field(default=None, description="Classificação operacional de recuperabilidade atualmente conhecida para a campanha.")
    last_recovery_check_at: datetime | None = Field(default=None, description="Último momento em que a campanha foi classificada pelo fluxo de recuperação.")
    last_recovery_action: str | None = Field(default=None, description="Última ação operacional executada pelo fluxo de recuperação para a campanha.")
    last_recovery_reason_code: str | None = Field(default=None, description="Último reason code produzido pelo fluxo de recuperação para a campanha.")
    operational_state: str = Field(description="Classificação operacional atual da campanha.")
    reason_code: str = Field(description="Motivo estável da classificação da campanha.")
    recovery: AnaliseMaterializacaoRecovery = Field(description="Elegibilidade atual de recuperação da campanha.")
    allowed_actions: list[AnaliseMaterializacaoAllowedAction] = Field(default_factory=list, description="Ações autorizadas para a campanha.")


class AnaliseMaterializacaoCampanhaItemPreview(BaseModel):
    item_id: str = Field(description="Identificador do item de campanha.")
    codigo_cvm: int = Field(description="Código CVM da companhia.")
    escopo: AnaliseEscopo = Field(description="Escopo societário do item.")
    campanha_id: str = Field(description="Identificador da campanha de origem.")
    materialization_mode: AnaliseMaterializacaoMode = Field(description="Modo de materialização planejado para o item.")
    invalidated_from: date | None = Field(default=None, description="Primeira data de conhecimento recomposta para o item, quando aplicável.")
    chunk_execucao_id: str | None = Field(default=None, description="Identificador do chunk associado ao item, quando houver.")
    status: str = Field(description="Estado atual do item.")
    started_at: datetime | None = Field(default=None, description="Momento em que o item começou a processar.")


class AnaliseMaterializacaoChunkExecucaoResumo(BaseModel):
    chunk_execucao_id: str = Field(description="Identificador do chunk.")
    campanha_id: str = Field(description="Campanha associada ao chunk.")
    status: AnaliseMaterializacaoChunkStatus = Field(description="Estado atual ou final do chunk.")
    lease_owner: str | None = Field(default=None, description="Identidade do task/worker que possuiu o lease, quando houver.")
    lease_expires_at: datetime | None = Field(default=None, description="Momento atual de expiração do lease.")
    heartbeat_at: datetime | None = Field(default=None, description="Último heartbeat persistido do chunk.")
    item_count: int = Field(description="Quantidade de itens no chunk.")
    processed_items: int = Field(description="Quantidade de itens já processados no chunk.")
    success_items: int = Field(description="Quantidade de itens concluídos com sucesso no chunk.")
    failed_items: int = Field(description="Quantidade de itens concluídos com falha no chunk.")
    started_at: datetime | None = Field(default=None, description="Momento de início efetivo do chunk.")
    finished_at: datetime | None = Field(default=None, description="Momento de término do chunk.")
    updated_at: datetime | None = Field(default=None, description="Última atualização persistida do chunk.")


class AnaliseMaterializacaoChunkExecucaoPreview(AnaliseMaterializacaoChunkExecucaoResumo):
    pass


class AnaliseMaterializacaoRecuperacaoResposta(BaseModel):
    recovered_chunks: int = Field(description="Quantidade de chunks recuperados na operação.")
    recovered_items: int = Field(description="Quantidade de itens devolvidos para pending.")
    affected_campaigns: list[str] = Field(default_factory=list, description="Campanhas afetadas pela recuperação.")
    chunk_ids: list[str] = Field(default_factory=list, description="Chunks efetivamente recuperados.")


class AnaliseMaterializacaoReativacaoResposta(BaseModel):
    status: AnaliseMaterializacaoRecoveryStatus = Field(description="Resultado da tentativa de reativação.")
    reason_code: AnaliseMaterializacaoRecoveryReasonCode = Field(description="Classificação objetiva do estado encontrado para a campanha ou sweep.")
    affected_campaigns: list[str] = Field(default_factory=list, description="Campanhas avaliadas ou afetadas pela operação.")
    requeued_campaigns: list[str] = Field(default_factory=list, description="Campanhas efetivamente reenfileiradas para orquestração.")
    recovered_chunks: int = Field(default=0, description="Quantidade de chunks stale recuperados na operação.")
    recovered_items: int = Field(default=0, description="Quantidade de itens devolvidos para pending na operação.")
    dispatcher_enqueued: bool = Field(description="Indica se houve reenfileiramento efetivo de orquestração.")
    triggered_at: datetime = Field(description="Momento em que a operação foi acionada.")


class AnaliseMaterializacaoReativacaoSweepResposta(AnaliseMaterializacaoReativacaoResposta):
    scanned_campaigns: int = Field(default=0, description="Quantidade de campanhas pendentes inspecionadas no sweep.")
    recoverable_campaigns: int = Field(default=0, description="Quantidade de campanhas classificadas como recuperáveis dentro do sweep.")


class AnaliseMaterializacaoIngestionBlocker(BaseModel):
    source_type: str = Field(description="Fonte de ingestão associada ao bloqueio atual do gate.")
    execution_id: str | None = Field(default=None, description="Identificador da execução de sincronização associada, quando houver.")
    run_id: str | None = Field(default=None, description="Identificador da run de ingestão associada, quando houver.")
    year: int | None = Field(default=None, description="Ano da execução quando aplicável.")
    status: str = Field(description="Status operacional da execução bloqueadora.")
    phase: str | None = Field(default=None, description="Fase da run de ingestão, quando houver.")
    started_at: datetime | None = Field(default=None, description="Momento em que o trabalho bloqueador começou.")


class AnaliseMaterializacaoGateSnapshot(BaseModel):
    status: AnaliseMaterializacaoGateStatus = Field(description="Estado atual do gate de admissão da materialização.")
    reason_code: str = Field(description="Código objetivo para o motivo do estado atual.")
    gate_enabled: bool = Field(description="Indica se a política de gate automático está habilitada.")
    manual_control: AnaliseMaterializacaoControlMode = Field(description="Modo manual configurado para o gate.")
    manual_reason: str | None = Field(default=None, description="Motivo informado para pausa manual, quando houver.")
    blocking_ingestions: int = Field(description="Quantidade de execuções/runs que bloqueiam a materialização neste momento.")
    pending_ingestions: int = Field(description="Quantidade de execuções aguardando ingestão, reportadas para contexto operacional.")
    next_check_at: datetime | None = Field(default=None, description="Próxima checagem recomendada do gate, quando ele está vermelho.")
    blockers: list[AnaliseMaterializacaoIngestionBlocker] = Field(
        default_factory=list,
        description="Preview das execuções ou runs que mantêm o gate fechado.",
    )


class AnaliseMaterializacaoControleResposta(BaseModel):
    gate: AnaliseMaterializacaoGateSnapshot = Field(description="Snapshot consolidado do estado do gate.")
    updated_at: datetime | None = Field(default=None, description="Momento da última alteração manual persistida.")


class AnaliseMaterializacaoMonitoramentoResposta(BaseModel):
    as_of: datetime = Field(description="Momento do snapshot de monitoramento.")
    fila: AnaliseMaterializacaoFilaSnapshot = Field(description="Estado observado da fila/worker para tasks de materialização.")
    gate: AnaliseMaterializacaoGateSnapshot = Field(description="Estado consolidado do gate de admissão da materialização.")
    running_executions: int = Field(description="Quantidade de execuções em andamento no banco.")
    running_full_executions: int = Field(description="Quantidade de execuções full em andamento.")
    running_incremental_executions: int = Field(description="Quantidade de execuções incrementais em andamento.")
    lowest_running_invalidated_from: date | None = Field(default=None, description="Menor cutoff incremental observado entre as execuções em andamento.")
    pending_campaigns: int = Field(description="Quantidade de campanhas pendentes.")
    running_campaigns: int = Field(description="Quantidade de campanhas em andamento.")
    waiting_for_gate_campaigns: int = Field(description="Quantidade de campanhas pendentes especificamente por bloqueio do gate.")
    recovering_campaigns: int = Field(description="Quantidade de campanhas aguardando recuperação de chunk stale.")
    recoverable_pending_campaigns: int = Field(description="Quantidade de campanhas pendentes que podem ser reativadas pelo fluxo de self-healing.")
    undispatched_stuck_campaigns: int = Field(description="Quantidade de campanhas pendentes classificadas como presas por ausência de despacho inicial.")
    oldest_undispatched_campaign_created_at: datetime | None = Field(default=None, description="Momento de criação da campanha presa mais antiga ainda sem despacho.")
    oldest_undispatched_campaign_elapsed_seconds: int | None = Field(default=None, description="Tempo decorrido da campanha presa mais antiga ainda sem despacho.")
    recoverable_campaign_ids: list[str] = Field(default_factory=list, description="Preview dos identificadores de campanhas recuperáveis no momento do snapshot.")
    last_pending_recovery_sweep_at: datetime | None = Field(default=None, description="Momento da última varredura automática de recuperação de campanhas pendentes.")
    last_pending_recovery_sweep_summary: dict[str, object] = Field(default_factory=dict, description="Resumo bruto persistido da última varredura automática de recuperação.")
    pending_items: int = Field(description="Quantidade de itens pendentes em campanhas.")
    running_items: int = Field(description="Quantidade de itens em andamento em campanhas.")
    success_items: int = Field(description="Quantidade de itens concluídos com sucesso em campanhas.")
    failed_items: int = Field(description="Quantidade de itens com falha em campanhas.")
    skipped_items: int = Field(description="Quantidade de itens marcados como skipped em campanhas.")
    queued_chunks: int = Field(description="Quantidade de chunks em fila/lease aguardando execução.")
    running_chunks: int = Field(description="Quantidade de chunks efetivamente em execução.")
    stale_chunks: int = Field(description="Quantidade de chunks stale que ainda possuem itens nao terminais associados e exigem atencao operacional.")
    stale_item_count: int = Field(description="Quantidade de itens nao terminais ainda vinculados a chunks stale que permanecem acionaveis no snapshot.")
    oldest_running_started_at: datetime | None = Field(default=None, description="Início da execução mais antiga ainda em andamento.")
    longest_running_elapsed_seconds: int | None = Field(default=None, description="Tempo decorrido da execução mais antiga ainda em andamento.")
    stalled_threshold_seconds: int = Field(description="Janela usada para considerar uma execução potencialmente sem heartbeat.")
    stalled_execution_ids: list[str] = Field(default_factory=list, description="Execuções em andamento cujo `updated_at` ficou mais antigo que o threshold configurado.")
    stalled_incremental_execution_ids: list[str] = Field(default_factory=list, description="Subset das execuções stalled que estavam em modo incremental.")
    pending_recovery_active_tasks: int = Field(description="Quantidade de tasks ativas específicas da recuperação de campanhas pendentes.")
    running_execution_previews: list[AnaliseMaterializacaoExecucaoResumo] = Field(default_factory=list, description="Preview das execuções atualmente em andamento.")
    campaigns: list[AnaliseMaterializacaoCampanhaResumo] = Field(default_factory=list, description="Resumo das campanhas mais relevantes no momento do snapshot.")
    stale_chunk_preview: list[AnaliseMaterializacaoChunkExecucaoPreview] = Field(default_factory=list, description="Preview dos chunks stale ainda acionaveis, excluindo stale historico de campanhas ja concluídas.")
    running_items_preview: list[AnaliseMaterializacaoCampanhaItemPreview] = Field(default_factory=list, description="Preview dos itens atualmente em processamento.")
    pending_items_preview: list[AnaliseMaterializacaoCampanhaItemPreview] = Field(default_factory=list, description="Preview dos próximos itens pendentes.")
    operational_counts: dict[str, int] = Field(default_factory=dict, description="Contagens de execuções por estado operacional.")
    completion_pending_execution_ids: list[str] = Field(default_factory=list, description="Execuções aguardando apenas finalização terminal.")
    stalled_unrecoverable_execution_ids: list[str] = Field(default_factory=list, description="Execuções paradas sem estratégia automática de recuperação.")
    action_required_execution_ids: list[str] = Field(default_factory=list, description="Execuções que expõem ao menos uma ação operacional autorizada.")


class AnaliseMaterializacaoReconcileRequest(BaseModel):
    decision: AnaliseMaterializacaoReconcileDecision = Field(
        default="auto",
        description="Decisão solicitada: automática, sucesso comprovado ou falha explícita.",
    )
    reason: str = Field(
        min_length=10,
        max_length=1000,
        description="Justificativa auditável da reconciliação.",
        examples=["Execução sem task ou chunk ativo, com progresso técnico concluído."],
    )


class AnaliseMaterializacaoReconcileResponse(BaseModel):
    execution_id: str = Field(description="Execução reconciliada.")
    previous_status: str = Field(description="Status anterior à reconciliação.")
    status: str = Field(description="Status terminal resultante.")
    operational_state: AnaliseMaterializacaoOperationalState = Field(description="Estado operacional após a reconciliação.")
    reconciled_at: datetime = Field(description="Momento persistido da reconciliação.")
    reconciled_by: str = Field(description="Ator autenticado responsável.")
    reason_code: str = Field(description="Código estável do resultado.")
    reason: str = Field(description="Justificativa auditada.")
    evidence: dict[str, object] = Field(description="Evidências usadas na decisão.")
    allowed_actions: list[AnaliseMaterializacaoAllowedAction] = Field(default_factory=list, description="Ações autorizadas após a reconciliação.")


class AnaliseMetricaCatalogoItem(BaseModel):
    id: str = Field(description="Identificador estável da métrica.", examples=["margem_liquida"])
    nome: str = Field(description="Nome profissional da métrica.")
    type: AnaliseMetricType = Field(description="Natureza econômica da métrica.")
    unit: AnaliseUnit = Field(description="Unidade oficial do valor retornado.")
    formula: str | None = Field(default=None, description="Fórmula declarada quando a métrica é derivada.")
    direction: Literal["higher_is_better", "lower_is_better", "contextual"] = Field(
        description="Direção interpretativa padrão da métrica."
    )
    contas_cvm_candidatas: list[str] = Field(
        default_factory=list,
        description="Códigos de conta CVM candidatos para resolução da métrica."
    )
    estrategia_resolucao: str = Field(description="Estratégia textual de resolução adotada pelo backend.")
    disponibilidades: list[AnaliseBasePeriodo] = Field(
        description="Bases temporais suportadas por esta métrica."
    )
    period_nature: AnaliseNaturezaPeriodo = Field(description="Natureza temporal esperada da métrica.")
    vertical_denominator_metric_id: str | None = Field(
        default=None,
        description="Métrica denominadora para análise vertical, quando aplicável."
    )
    limitations: list[str] = Field(default_factory=list, description="Limitações metodológicas conhecidas.")
    calculation_version: CalculationVersion = Field(description="Versão do catálogo/motor de cálculo.")


class AnaliseMetricasCatalogoResposta(BaseModel):
    calculation_version: CalculationVersion
    metricas: list[AnaliseMetricaCatalogoItem]


class AnaliseComparables(BaseModel):
    yoy_period_id: str | None = Field(default=None, description="Período comparável para YoY.")
    qoq_period_id: str | None = Field(default=None, description="Período comparável para QoQ.")


class AnaliseProvenienciaItem(BaseModel):
    source: str = Field(default="CVM", description="Fonte primária do dado.")
    dataset: str = Field(description="Dataset de origem no backend.")
    form: AnaliseForm = Field(description="Formulário de origem usado na observação.")
    document_id: int | None = Field(default=None, description="Identificador natural do documento na origem.")
    row_id: str | None = Field(default=None, description="UUID da linha persistida.")
    version: int | None = Field(default=None, description="Versão do documento considerado.")
    account_code: str | None = Field(default=None, description="Código da conta CVM utilizada.")
    statement_type: str | None = Field(default=None, description="Tipo da demonstração de origem.")
    order: str | None = Field(default=None, description="Valor de `ordem_exercicio` da linha original.")
    start_date: date | None = Field(default=None, description="Data inicial da observação de origem, em ISO 8601.")
    end_date: date | None = Field(default=None, description="Data final da observação de origem, em ISO 8601.")
    filed_at: date | None = Field(default=None, description="Data de entrega/recebimento do documento, em ISO 8601.")
    link_download: str | None = Field(default=None, description="Link oficial para download do documento na CVM.")
    account_label: str | None = Field(default=None, description="Rótulo original da conta. Para LPA, identifica a classe da ação, como ON ou PNA.")
    source_file: str | None = Field(default=None, description="Nome do membro CSV que contém a linha da métrica por ação.")
    source_line: int | None = Field(default=None, description="Número da linha de origem no CSV, quando disponível.")


class AnaliseEvidenceItem(BaseModel):
    metric_id: str | None = Field(default=None, description="Métrica usada como evidência, quando aplicável.")
    period_id: str | None = Field(default=None, description="Período associado à evidência.")
    value: CanonicalDecimal | None = Field(default=None, description="Valor canônico usado como evidência.")
    unit: AnaliseUnit | None = Field(default=None, description="Unidade do valor de evidência.")
    note: str = Field(description="Explicação curta da evidência.")


class AnaliseSeriesObservation(BaseModel):
    metric_id: str = Field(description="Identificador estável da métrica.")
    period_id: str = Field(description="Identificador canônico do período.")
    fiscal_year: int = Field(description="Ano fiscal da observação.")
    quarter: int | None = Field(default=None, description="Trimestre fiscal quando aplicável.")
    period_nature: AnaliseNaturezaPeriodo = Field(description="Natureza temporal da observação.")
    period_basis: AnaliseBasePeriodo = Field(description="Base temporal da observação.")
    start_date: date | None = Field(default=None, description="Data inicial do período em ISO 8601.")
    end_date: date = Field(description="Data final do período em ISO 8601.")
    value: CanonicalDecimal = Field(description="Valor da observação serializado como decimal canônico.")
    unit: AnaliseUnit = Field(description="Unidade do valor. LPA e VPA usam BRL/ação.", examples=["BRL", "BRL/ação"])
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    form: AnaliseForm = Field(description="Formulário principal usado para a observação.")
    version: int | None = Field(default=None, description="Versão documental principal usada.")
    restated: bool = Field(description="Indica se a observação se apoia em documento reapresentado.")
    value_source: AnaliseValueSource = Field(description="Como o valor foi obtido.")
    comparables: AnaliseComparables = Field(description="Referências de períodos comparáveis para YoY e QoQ.")
    provenance: list[AnaliseProvenienciaItem] = Field(description="Evidências documentais completas da observação.")


class AnaliseSeriesUnavailable(BaseModel):
    model_config = ConfigDict(json_schema_extra={
        "examples": [{
            "metric_id": "vpa",
            "period_id": "FY2025",
            "status": "unavailable",
            "reason_code": "MISSING_FORMULA_COMPONENT",
            "message": "Falta composição de capital na mesma versão do balanço.",
            "missing": ["composicao_capital"],
        }],
    })

    metric_id: str = Field(description="Métrica indisponível.")
    period_id: str = Field(description="Período solicitado/avaliado.")
    status: Literal["unavailable"] = Field(description="Marca a indisponibilidade.")
    reason_code: str = Field(description="Código estável da indisponibilidade.")
    message: str = Field(description="Descrição objetiva da indisponibilidade.")
    missing: list[str] = Field(default_factory=list, description="Elementos ausentes para cálculo ou seleção.")


class AnaliseSeriesResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    periodicidade: AnalisePeriodicidade
    base_periodo: AnaliseBasePeriodo
    escopo: AnaliseEscopo
    horizonte_anos: int | None = Field(default=None, description="Horizonte anual efetivamente aplicado, quando a consulta for histórica.")
    metricas: list[str] = Field(description="Métricas efetivamente consideradas na resposta.")
    resolution: AnaliseResolutionMetadata = Field(description="Metadados da estratégia de resolução usada na resposta.")
    observacoes: list[AnaliseSeriesObservation] = Field(description="Observações analíticas disponíveis.")
    indisponibilidades: list[AnaliseSeriesUnavailable] = Field(description="Métricas/períodos que não puderam ser produzidos.")
    issues: list[AnaliseIssue] = Field(default_factory=list, description="Problemas contextuais detectados durante a resolução.")


class AnaliseComparacaoItem(BaseModel):
    metric_id: str = Field(description="Métrica comparada.")
    period_id: str = Field(description="Período atual.")
    comparison_kind: AnaliseComparisonKind = Field(description="Tipo de comparação calculada.")
    status: AnaliseStatus = Field(description="Status da comparação.")
    reason_code: str | None = Field(default=None, description="Motivo da indisponibilidade quando `status=unavailable`.")
    current_value: CanonicalDecimal | None = Field(default=None, description="Valor atual.")
    comparable_period_id: str | None = Field(default=None, description="Período comparável quando aplicável.")
    comparable_metric_id: str | None = Field(default=None, description="Métrica denominadora ou base, quando aplicável.")
    comparable_value: CanonicalDecimal | None = Field(default=None, description="Valor comparável.")
    absolute_change: CanonicalDecimal | None = Field(default=None, description="Variação absoluta calculada.")
    relative_change: CanonicalDecimal | None = Field(
        default=None,
        description="Variação relativa em decimal canônico quando aplicável."
    )
    percentage_point_change: CanonicalDecimal | None = Field(
        default=None,
        description="Variação em pontos percentuais para métricas do tipo ratio."
    )
    base100_value: CanonicalDecimal | None = Field(
        default=None,
        description="Índice base 100 quando `comparison_kind=BASE100`."
    )
    metric_unit: AnaliseUnit = Field(description="Unidade dos valores atual e comparável.")
    comparison_unit: AnaliseComparisonUnit | None = Field(default=None, description="Unidade do resultado comparativo.")
    evidence: list[AnaliseEvidenceItem] = Field(default_factory=list, description="Evidências usadas para explicar a comparação.")


class AnaliseComparacoesResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    periodicidade: AnalisePeriodicidade
    base_periodo: AnaliseBasePeriodo
    escopo: AnaliseEscopo
    horizonte_anos: int | None = Field(default=None, description="Horizonte anual efetivamente aplicado, quando a consulta for histórica.")
    metricas: list[str]
    resolution: AnaliseResolutionMetadata = Field(description="Metadados da estratégia de resolução usada na resposta.")
    comparacoes: list[AnaliseComparacaoItem]
    issues: list[AnaliseIssue] = Field(default_factory=list)


class AnaliseQualidadeResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    periodicidade: AnalisePeriodicidade
    escopo: AnaliseEscopo
    resolution: AnaliseResolutionMetadata = Field(description="Metadados da estratégia de resolução usada na resposta.")
    qualidade: AnaliseQualidadeResumo


class AnaliseSignal(BaseModel):
    rule_id: str = Field(description="Identificador estável da regra.")
    rule_version: str = Field(description="Versão da regra determinística.")
    severity: Literal["info", "watch", "warning", "critical"] = Field(description="Severidade do sinal.")
    period_id: str = Field(description="Período principal associado ao sinal.")
    title: str = Field(description="Título curto do sinal.")
    explanation: str = Field(description="Explicação objetiva do que foi detectado.")
    threshold: CanonicalDecimal | None = Field(default=None, description="Threshold configurado para a regra.")
    observed: CanonicalDecimal | None = Field(default=None, description="Valor observado que disparou a regra.")
    unit: AnaliseUnit | None = Field(default=None, description="Unidade de `threshold` e `observed`.")
    evidence: list[AnaliseEvidenceItem] = Field(default_factory=list, description="Evidências que suportam o disparo.")


class AnaliseSinaisResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    resolution: AnaliseResolutionMetadata = Field(description="Metadados da estratégia de resolução usada na resposta.")
    sinais: list[AnaliseSignal]
    issues: list[AnaliseIssue] = Field(default_factory=list)


class AnaliseEvento(BaseModel):
    event_id: str = Field(description="Identificador estável do evento.")
    occurred_at: date = Field(description="Data do evento em ISO 8601.")
    family: Literal["IPE", "FINANCEIRO", "FRE", "VLMO", "CGVN", "FCA"] = Field(description="Família documental do evento.")
    event_type: str = Field(description="Tipo do evento.")
    severity: AnaliseSeverity = Field(description="Severidade informativa do evento.")
    title: str = Field(description="Título curto.")
    explanation: str = Field(description="Descrição objetiva.")
    period_id: str | None = Field(default=None, description="Período afetado, quando houver.")
    link_documento: str | None = Field(default=None, description="Link oficial do documento.")


class AnaliseEventosResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    eventos: list[AnaliseEvento]


class AnaliseTemporalObservation(BaseModel):
    metric_id: str = Field(description="Identificador estável da métrica temporal.")
    period_id: str = Field(description="Período canônico da observação.")
    fiscal_year: int = Field(description="Ano fiscal associado.")
    start_date: date | None = Field(default=None, description="Data inicial do período em ISO 8601.")
    end_date: date = Field(description="Data final do período em ISO 8601.")
    value: CanonicalDecimal = Field(description="Valor canônico da observação.")
    unit: AnaliseUnit = Field(description="Unidade do valor.")
    source_dataset: str = Field(description="Dataset documental de origem.")
    document_id: int | None = Field(default=None, description="Identificador natural do documento.")
    version: int | None = Field(default=None, description="Versão do documento de origem.")
    restated: bool = Field(description="Indica se a observação usa versão reapresentada.")
    details: dict[str, object] = Field(default_factory=dict, description="Campos auxiliares específicos do domínio.")


class AnaliseGovernancaResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    as_of: date | None = Field(default=None, description="Data de corte informacional aplicada.")
    horizonte_anos: int = Field(description="Horizonte anual aplicado.")
    resolution: AnaliseResolutionMetadata = Field(description="Metadados da estratégia de resolução usada na resposta.")
    observacoes: list[AnaliseTemporalObservation]
    issues: list[AnaliseIssue] = Field(default_factory=list)


class AnalisePessoasResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    as_of: date | None = Field(default=None, description="Data de corte informacional aplicada.")
    horizonte_anos: int = Field(description="Horizonte anual aplicado.")
    resolution: AnaliseResolutionMetadata = Field(description="Metadados da estratégia de resolução usada na resposta.")
    observacoes: list[AnaliseTemporalObservation]
    issues: list[AnaliseIssue] = Field(default_factory=list)


class AnaliseBriefReferencias(BaseModel):
    quarter_current: str | None = Field(default=None)
    quarter_previous: str | None = Field(default=None)
    quarter_yoy: str | None = Field(default=None)
    fy_current: str | None = Field(default=None)
    fy_previous: str | None = Field(default=None)


class AnaliseBriefResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    as_of: date | None = Field(default=None)
    escopo: AnaliseEscopo
    periodos_referencia: AnaliseBriefReferencias
    metricas: list[AnaliseSeriesObservation] = Field(default_factory=list)
    comparacoes: list[AnaliseComparacaoItem] = Field(default_factory=list)
    sinais: list[AnaliseSignal] = Field(default_factory=list)
    qualidade: AnaliseQualidadeResumo
    eventos: list[AnaliseEvento] = Field(default_factory=list)
    issues: list[AnaliseIssue] = Field(default_factory=list)


class AnaliseRestatementContaAlterada(BaseModel):
    account_code: str = Field(description="Código de conta CVM alterado.")
    account_label: str | None = Field(default=None, description="Nome determinístico da conta CVM, quando conhecido pelo catálogo analítico.")
    statement_type: str | None = Field(default=None, description="Tipo da demonstração da conta.")
    statement_label: str | None = Field(default=None, description="Nome legível da demonstração financeira, quando conhecido.")
    unit: AnaliseUnit | None = Field(default=None, description="Unidade factual associada à conta alterada.")
    display_rank: int = Field(default=0, description="Ordem determinística sugerida para exibição; não representa materialidade.")
    is_focus: bool = Field(default=False, description="Indica se a conta pertence ao conjunto de contas de foco operacional do relatório.")
    reason_if_available: str | None = Field(default=None, description="Descrição factual do motivo disponível no backend, sem inferir causa econômica.")
    evidence_id: str | None = Field(default=None, description="Identificador opaco de evidência da reapresentação associada.")
    order: str | None = Field(default=None, description="Valor de `ordem_exercicio` associado.")
    start_date: date | None = Field(default=None, description="Data inicial da observação em ISO 8601.")
    end_date: date | None = Field(default=None, description="Data final da observação em ISO 8601.")
    before_value: CanonicalDecimal | None = Field(default=None, description="Valor anterior.")
    after_value: CanonicalDecimal | None = Field(default=None, description="Valor reapresentado.")
    absolute_change: CanonicalDecimal | None = Field(default=None, description="Diferença absoluta entre versão nova e anterior.")
    relative_change: CanonicalDecimal | None = Field(default=None, description="Variação relativa em decimal canônico.")


class AnaliseRestatementItem(BaseModel):
    form: Literal["DFP", "ITR"] = Field(description="Formulário reapresentado.")
    period_id: str = Field(description="Período afetado.")
    previous_version: int = Field(description="Versão imediatamente anterior.")
    current_version: int = Field(description="Versão atual.")
    restated_at: date | None = Field(default=None, description="Data de entrega/recebimento da reapresentação.")
    document_link: str | None = Field(default=None, description="Link oficial do documento reapresentado.")
    changed_accounts: list[AnaliseRestatementContaAlterada] = Field(description="Lista de contas alteradas entre versões consecutivas.")


class AnaliseRestatementsResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    restatements: list[AnaliseRestatementItem]
    issues: list[AnaliseIssue] = Field(default_factory=list)


class CompactEvidenceRef(BaseModel):
    """
    Referência compacta de uma evidência factual mapeada no relatório.
    
    Utilizado pela UI para renderizar de forma rápida e contextualizada links ou dicas de tela
    sobre a proveniência dos números e conclusões factuais expostos no relatório fundamentalista.
    """
    id: str = Field(
        description="Identificador único, estável e determinístico da evidência (formato 'ev::{codigo_cvm}::{type}::{escopo}::{as_of}::{base_periodo}::{identifier}'). Deve ser tratado como opaco pelo cliente.",
        examples=["ev::9512::metric::consolidated::none::fy::receita_liquida::FY2025"]
    )
    type: Literal["observation", "signal", "event", "document", "restatement"] = Field(
        description="Tipo semântico da evidência: 'observation' (métrica), 'signal' (alerta), 'event' (fato/comunicado), 'document' (arquivo) ou 'restatement' (reapresentação)."
    )
    label: str = Field(
        description="Rótulo legível por humanos formatado em português brasileiro para renderização imediata na UI.",
        examples=["Valor de Receita Líquida no período FY2025"]
    )
    period_id: str | None = Field(
        default=None,
        description="Período canônico correspondente à evidência.",
        examples=["FY2025"]
    )


class AnaliseFundamentalistaPeriodoResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo = Field(description="Identificação da companhia analisada.")
    calculation_version: CalculationVersion = Field(description="Versão do motor de cálculo aplicada.")
    periodo: AnalisePeriodoDisponivel = Field(description="Exercício fiscal selecionado, com datas e escopo.")
    escopo: AnaliseEscopo = Field(description="Escopo societário dos fatos: consolidado ou individual.")
    as_of: date | None = Field(default=None, description="Corte de conhecimento aplicado aos documentos CVM.")
    resolution: AnaliseResolutionMetadata = Field(description="Origem canônica ou runtime do resumo.")
    metricas: list[str] = Field(description="Identificadores estáveis das métricas consideradas.")
    observacoes: list[AnaliseSeriesObservation] = Field(description="Valores disponíveis no exercício, com unidades e proveniência.")
    indisponibilidades: list[AnaliseSeriesUnavailable] = Field(description="Métricas que não puderam ser calculadas e seus motivos.")
    comparacoes: list[AnaliseComparacaoItem] = Field(description="Comparações YoY com o exercício fiscal imediatamente anterior.")
    issues: list[AnaliseIssue] = Field(default_factory=list, description="Inconsistências contextuais encontradas.")
    evidence_index: dict[str, CompactEvidenceRef] = Field(default_factory=dict, description="Referências opacas para as evidências das observações.")


class AnaliseEvidenceGraphNode(BaseModel):
    """
    Nó estruturado representando uma evidência factual ou documento na árvore de proveniência lógica.
    """
    id: str = Field(
        description="Identificador exclusivo do nó. Deve ser tratado de forma opaca pelo cliente.",
        examples=["ev::9512::metric::consolidated::none::fy::receita_liquida::FY2025"]
    )
    type: Literal["observation", "signal", "event", "document", "restatement"] = Field(
        description="Tipo de nó que define o ícone e comportamento visual na visualização gráfica da UI."
    )
    label: str = Field(
        description="Título ou rótulo textual do nó.",
        examples=["Receita Líquida (FY2025)"]
    )
    period_id: str | None = Field(
        default=None,
        description="Período canônico do nó, se aplicável.",
        examples=["FY2025"]
    )
    severity: str | None = Field(
        default=None,
        description="Classificação de gravidade ou severidade aplicável a sinais/eventos.",
        examples=["warning"]
    )
    evidence_id: str | None = Field(
        default=None,
        description="Link cruzado para obter o detalhe completo da evidência pela API de auditoria. Deve ser tratado de forma opaca pelo cliente.",
        examples=["ev::9512::metric::consolidated::none::fy::receita_liquida::FY2025"]
    )


class AnaliseEvidenceGraphEdge(BaseModel):
    """
    Aresta direcionada representando o relacionamento factual ou lógico entre dois nós de evidência.
    """
    id: str = Field(
        description="Identificador único da aresta para controle de renderização.",
        examples=["edge_ev::9512::metric::consolidated::none::fy::ebitda::FY2025_derived_ev::9512::metric::consolidated::none::fy::lucro_bruto::FY2025"]
    )
    source: str = Field(
        description="ID do nó de origem da aresta (quem depende ou origina a relação). Deve ser tratado de forma opaca pelo cliente.",
        examples=["ev::9512::metric::consolidated::none::fy::ebitda::FY2025"]
    )
    target: str = Field(
        description="ID do nó de destino (a evidência de suporte ou documento de base). Deve ser tratado de forma opaca pelo cliente.",
        examples=["ev::9512::metric::consolidated::none::fy::receita_liquida::FY2025"]
    )
    relation: Literal[
        "derivada_de",
        "comparada_com",
        "reportada_em",
        "acionou_sinal",
        "reapresentada_por",
        "relacionada_a_evento",
    ] = Field(
        description="Conector semântico da relação factual entre os dados."
    )


class AnaliseEvidenceGraph(BaseModel):
    """
    Grafo direcionado e acíclico mapeando a linhagem de dados e proveniência documental de toda a análise.
    """
    nodes: list[AnaliseEvidenceGraphNode] = Field(
        default_factory=list,
        description="Lista de nós de dados, documentos e alertas que compõem a análise fundamentalista."
    )
    edges: list[AnaliseEvidenceGraphEdge] = Field(
        default_factory=list,
        description="Lista de relações factuais e lógicas entre dados, sinais, reapresentações e documentos que compõem a proveniência da análise."
    )


class AnaliseRecorteEfetivo(BaseModel):
    """
    Parâmetros de consulta e metadados sobre como o relatório foi estruturado pelo motor analítico.
    """
    escopo: AnaliseEscopo = Field(description="Escopo societário considerado.")
    periodicidade: AnalisePeriodicidade = Field(description="Periodicidade solicitada.")
    base_periodo: AnaliseBasePeriodo = Field(description="Base do período de origem.")
    base_efetiva: Literal["fy", "quarter", "ytd", "ttm"] = Field(description="Base efetiva de cálculo utilizada pelo motor analítico.")
    horizonte_anos: int = Field(description="Horizonte temporal de anos considerado.")
    as_of: date | None = Field(default=None, description="Ponto de corte temporal considerado.")
    calculation_version: str = Field(description="Versão do motor de cálculo analítico.")
    resolution_mode: Literal["canonical", "runtime_fallback"] = Field(description="Modo de resolução das séries temporais (canonical ou runtime_fallback).")


class AnaliseStagePontoPartida(BaseModel):
    """
    Etapa 1 (Ponto de Partida): Qualidade Cadastral e Cobertura de Dados.
    
    Traz informações básicas do emissor, histórico de auditoria externa, setor,
    e a cobertura de dados cadastrada/identificada no pipeline de ingestão.
    """
    identidade_companhia: AnaliseCompanhiaResumo = Field(
        description="Informações cadastrais e identificadores da companhia na CVM e CNPJ."
    )
    recorte_efetivo: AnaliseRecorteEfetivo = Field(
        description="Parâmetros de consulta e metadados sobre como este relatório foi estruturado pelo motor analítico."
    )
    periodos_disponiveis: list[AnalisePeriodoDisponivel] = Field(
        default_factory=list,
        description="Todos os períodos temporais canônicos identificados como disponíveis na base do Tucano CVM."
    )
    cobertura: list[AnaliseCoveragePeriodoItem] = Field(
        default_factory=list,
        description="Diagnóstico físico de cobertura do pipeline detalhando a presença de dados brutos e materializados por período."
    )
    qualidade: AnaliseQualidadeResumo = Field(
        description="Resumo de completude, comparabilidade e consistência dos relatórios entregues."
    )
    auditor: str | None = Field(
        default=None,
        description="Nome da empresa de auditoria independente registrada para o último período.",
        examples=["PricewaterhouseCoopers Auditores Independentes Ltda."]
    )
    cnpj_auditor: str | None = Field(
        default=None,
        description="CNPJ da empresa de auditoria registrada.",
        examples=["59281253000123"]
    )
    setor: str | None = Field(
        default=None,
        description="Setor de atividade oficial cadastrado na CVM.",
        examples=["Petróleo, Gás e Biocombustíveis"]
    )
    controle: str | None = Field(
        default=None,
        description="Classificação do tipo de controle acionário declarado.",
        examples=["ESTATAL"]
    )
    situacao_registro: str | None = Field(
        default=None,
        description="Situação cadastral atual de registro na CVM.",
        examples=["ATIVO"]
    )
    metricas_retrato_disponiveis: list[str] = Field(
        default_factory=list,
        description="Lista de métricas de retrato (balanço/instante) que possuem dados cadastrados consistentes."
    )


class AnaliseStageResultadoEficiencia(BaseModel):
    """
    Etapa 2 (Resultado e Eficiência): Desempenho Operacional e Rentabilidade.
    
    Foca na performance econômica e rentabilidade, agrupando dados históricos e variações
    anuais/trimestrais para receitas, custos, margens e lucros.
    """
    series: list[AnaliseSeriesObservation] = Field(
        default_factory=list,
        description="Séries históricas de métricas de fluxo de resultado (ex: receita_liquida, ebit, lucro_liquido)."
    )
    indisponibilidades: list[AnaliseSeriesUnavailable] = Field(
        default_factory=list,
        description="Motivos de indisponibilidade de LPA declarado por classe e recorte exibido.",
    )
    comparacoes: list[AnaliseComparacaoItem] = Field(
        default_factory=list,
        description="Comparações prontas YoY/QoQ e taxas de crescimento CAGR calculadas para as métricas de resultado."
    )
    evidence_ids: list[str] = Field(
        default_factory=list,
        description="Identificadores de evidência contidos nesta etapa para rápida auditoria visual pela UI."
    )


class AnalisePonteCaixaUnavailableReason(BaseModel):
    reason_code: str = Field(description="Código estável indicando o motivo da indisponibilidade (ex.: `MISSING_CASH_COMPONENT`).")
    message: str = Field(description="Mensagem factual detalhando a indisponibilidade dos componentes de caixa.")


class AnalisePonteCaixaItem(BaseModel):
    metric_id: str = Field(description="Identificador da métrica (ex. 'caixa_operacional') ou 'ajuste_caixa' para valores reconciliadores.")
    label: str = Field(description="Rótulo legível para exibição no gráfico.")
    value: CanonicalDecimal = Field(description="Valor numérico formatado como decimal canônico.")
    unit: AnaliseUnit = Field(description="Unidade do valor.")
    role: AnaliseCashBridgeRole = Field(
        description="Papel lógico do item na ponte de caixa."
    )
    evidence_ids: list[str] = Field(
        default_factory=list,
        description="Lista de referências a evidências associadas a este item."
    )


class AnalisePonteCaixaPeriodo(BaseModel):
    period_id: str = Field(description="Identificador do período da ponte de caixa.")
    unit: AnaliseUnit = Field(description="Unidade padrão considerada no período.")
    items: list[AnalisePonteCaixaItem] = Field(
        default_factory=list,
        description="Lista ordenada de itens reconciliadores de caixa."
    )
    unavailable_reason: AnalisePonteCaixaUnavailableReason | None = Field(
        default=None,
        description="Informação de erro caso a conciliação do período não tenha dados suficientes."
    )


class AnalisePainelPosicaoFinanceira(BaseModel):
    monetary_series: list[AnaliseSeriesObservation] = Field(
        default_factory=list,
        description="Observações monetárias do pilar de caixa e posição financeira, preservando proveniência."
    )
    ratio_series: list[AnaliseSeriesObservation] = Field(
        default_factory=list,
        description="Observações de razões/índices do pilar de caixa e posição financeira, preservando proveniência."
    )


class AnaliseStageCaixaSolidez(BaseModel):
    """
    Etapa 3 (Caixa e Solidez): Geração de Caixa, Endividamento e Liquidez.
    
    Apresenta métricas patrimoniais e de caixa, alertas automáticos de alavancagem
    e histórico de reapresentações financeiras que afetaram o fluxo de caixa.
    """
    series: list[AnaliseSeriesObservation] = Field(
        default_factory=list,
        description="Séries históricas de métricas de caixa, investimentos e passivos financeiros."
    )
    indisponibilidades: list[AnaliseSeriesUnavailable] = Field(
        default_factory=list,
        description="Motivos de indisponibilidade do VPA agregado nos fechamentos exibidos.",
    )
    comparacoes: list[AnaliseComparacaoItem] = Field(
        default_factory=list,
        description="Comparações prontas YoY/QoQ para métricas de endividamento e liquidez."
    )
    sinais: list[AnaliseSignal] = Field(
        default_factory=list,
        description="Sinais de alerta determinísticos acionados para endividamento, liquidez ou caixa operacional negativo."
    )
    reapresentacoes: list[AnaliseRestatementItem] = Field(
        default_factory=list,
        description="Histórico de reapresentações documentais entregues que afetaram contas do pilar de caixa."
    )
    evidence_ids: list[str] = Field(
        default_factory=list,
        description="Identificadores de evidência contidos nesta etapa."
    )
    ponte_caixa: list[AnalisePonteCaixaPeriodo] = Field(
        default_factory=list,
        description="Ponte de caixa calculada pelo backend por período, quando os componentes são semanticamente compatíveis."
    )
    painel_posicao_financeira: AnalisePainelPosicaoFinanceira = Field(
        default_factory=AnalisePainelPosicaoFinanceira,
        description="Separação canônica entre séries monetárias e séries de razão/índice para posição financeira."
    )


class AnaliseStageGovernancaConclusao(BaseModel):
    """
    Etapa 4 (Governança e Conclusão): Práticas de Governança, Pessoas, Eventos e Limites.
    
    Unifica dados de práticas de governança corporativa, estatísticas de remuneração de órgãos,
    IPEs e fatos relevantes de canais oficiais, consistência de dados do VLMO, problemas cadastrais,
    e limites analíticos identificados.
    """
    governanca: list[AnaliseTemporalObservation] = Field(
        default_factory=list,
        description="Séries históricas de governança corporativa baseadas no informe CGVN."
    )
    pessoas: list[AnaliseTemporalObservation] | None = Field(
        default=None,
        description="Séries históricas de remuneração média de administradores e quadro de funcionários extraídos do Formulário de Referência (FRE)."
    )
    eventos_ipe: list[AnaliseEvento] = Field(
        default_factory=list,
        description="Lista ordenada de fatos relevantes e comunicados de IPE cadastrados."
    )
    vlmo_disponivel: bool = Field(
        description="Sinaliza a presença de dados estruturados de negociação de administradores e pessoas ligadas (VLMO)."
    )
    estrutura_controle: str | None = Field(
        default=None,
        description="Descrição sintética da estrutura de controle atual.",
        examples=["Controle Definido / Estatal"]
    )
    sinais: list[AnaliseSignal] = Field(
        default_factory=list,
        description="Sinais de governança e controles acionados."
    )
    problemas_qualidade: list[AnaliseIssue] = Field(
        default_factory=list,
        description="Lista detalhada de inconsistências ou omissões cadastrais/financeiras mapeadas."
    )
    reapresentacoes: list[AnaliseRestatementItem] = Field(
        default_factory=list,
        description="Outras reapresentações financeiras e IPEs fora do pilar de caixa."
    )
    limites_analiticos: list[str] = Field(
        default_factory=list,
        description="Avisos legíveis consolidados pelo resolvedor sobre restrições e limites dos dados.",
        examples=[["[WARNING] Dados ausentes para o ano fiscal de 2021"]]
    )
    evidence_ids: list[str] = Field(
        default_factory=list,
        description="Identificadores de evidência contidos nesta etapa."
    )


class AnaliseFundamentalistaEtapas(BaseModel):
    """
    Agrupador das quatro etapas lógicas que constituem a jornada analítica da companhia.
    """
    ponto_partida: AnaliseStagePontoPartida = Field(description="Etapa 1: Qualidade cadastral e cobertura física.")
    resultado_eficiencia: AnaliseStageResultadoEficiencia = Field(description="Etapa 2: Performance de resultado e rentabilidade.")
    caixa_solidez: AnaliseStageCaixaSolidez = Field(description="Etapa 3: Fluxos de caixa, liquidez e endividamento.")
    governanca_conclusao: AnaliseStageGovernancaConclusao = Field(description="Etapa 4: Práticas de governança, remuneração, eventos IPE e integridade.")


class AnaliseEventBucket(BaseModel):
    bucket: str = Field(description="Identificador do agrupamento temporal (`YYYY` ou `YYYY-MM`).", examples=["2025"])
    start_date: date = Field(description="Data inicial do bucket.")
    end_date: date = Field(description="Data final do bucket, limitada por `as_of` quando aplicável.")
    total: int = Field(description="Quantidade total de eventos no bucket.")
    by_family: dict[str, int] = Field(default_factory=dict, description="Contagem de eventos por família.")
    by_severity: dict[str, int] = Field(default_factory=dict, description="Contagem de eventos por severidade.")
    has_more: bool = Field(description="Indica se há eventos detalhados consultáveis para o bucket.")


class AnaliseEvidenceDossierItem(BaseModel):
    group: AnaliseEvidenceDossierGroup = Field(description="Grupo factual do dossiê: dados disponíveis, pontos de atenção ou limitações.")
    display_rank: int = Field(description="Ordem determinística sugerida para exibição.")
    type: Literal["observation", "signal", "event", "document", "restatement"] = Field(description="Tipo da evidência resumida.")
    label: str = Field(description="Rótulo factual curto.")
    summary: str = Field(description="Resumo factual, sem inferir recomendação, explicação econômica ou avaliação qualitativa.")
    period_id: str | None = Field(default=None, description="Período associado, quando aplicável.")
    occurred_at: date | None = Field(default=None, description="Data de ocorrência ou protocolo, quando aplicável.")
    evidence_id: str | None = Field(default=None, description="Identificador opaco da evidência associada.")
    source_status: AnaliseEvidenceSourceStatus = Field(description="Estado factual da fonte usada para compor o item.")
    link_documento: str | None = Field(default=None, description="Link do documento oficial, quando disponível.")


class DiagnosticoFundamentalObservation(BaseModel):
    metric: str = Field(description="Identificador único da métrica analisada.")
    current_value: CanonicalDecimal | None = Field(default=None, description="Valor observado no período atual.")
    comparison_value: CanonicalDecimal | None = Field(default=None, description="Valor no período comparável.")
    change: CanonicalDecimal | None = Field(default=None, description="Variação absoluta ou percentual calculada.")
    change_unit: str = Field(description="Unidade de medida da variação (ex.: 'percentage_points', 'percent', 'BRL').")
    trend: Literal["expanding", "contracting", "stable", "volatile", "insufficient_history"] = Field(
        description="Direção ou comportamento observado da métrica."
    )
    statement: str = Field(description="Mensagem factual descrevendo a métrica e a variação observada.")


class DiagnosticoFundamentalDimensao(BaseModel):
    dimension: Literal["crescimento", "rentabilidade", "conversao_caixa", "solidez_financeira", "alocacao_capital", "qualidade_comparabilidade"] = Field(
        description="Dimensão de diagnóstico fundamental avaliada."
    )
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Estado de disponibilidade dos dados para esta dimensão."
    )
    observations: list[DiagnosticoFundamentalObservation] = Field(
        default_factory=list,
        description="Observações factuais de métricas disponíveis para a dimensão."
    )


class DiagnosticoFundamental(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Estado geral de disponibilidade do diagnóstico fundamental."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas ao diagnóstico.")
    dimensoes: list[DiagnosticoFundamentalDimensao] = Field(
        default_factory=list,
        description="Dimensões do diagnóstico fundamental."
    )


class ResultBridgeItem(BaseModel):
    metric_id: str = Field(description="Identificador da métrica ou etapa do resultado reconciliada.")
    label: str = Field(description="Rótulo legível do item da ponte.")
    current_value: CanonicalDecimal | None = Field(default=None, description="Valor no período atual.")
    comparison_value: CanonicalDecimal | None = Field(default=None, description="Valor no período comparável.")
    change: CanonicalDecimal | None = Field(default=None, description="Diferença absoluta apurada.")
    pct_change: CanonicalDecimal | None = Field(default=None, description="Diferença percentual apurada (em decimal).")
    status: Literal["available", "unavailable"] = Field(description="Status de preenchimento deste item.")


class ResultBridge(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade da ponte de resultados."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    items: list[ResultBridgeItem] = Field(default_factory=list, description="Itens da ponte de resultados.")


class MarginStackItem(BaseModel):
    margin_type: Literal["bruta", "ebitda", "ebit", "antes_tributos", "liquida"] = Field(
        description="Tipo de margem calculada."
    )
    label: str = Field(description="Nome amigável da margem.")
    current_value: CanonicalDecimal | None = Field(default=None, description="Valor da margem no período corrente.")
    comparison_value: CanonicalDecimal | None = Field(default=None, description="Valor da margem no período comparativo.")
    change_pp: CanonicalDecimal | None = Field(default=None, description="Variação calculada em pontos percentuais (pp).")
    series: list[AnaliseSeriesObservation] = Field(
        default_factory=list,
        description="Histórico temporal detalhado dessa margem."
    )
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade desta margem específica."
    )
    formula: str = Field(description="Fórmula matemática declarativa aplicada.")
    limitations: list[str] = Field(default_factory=list, description="Restrições ou ressalvas metodológicas específicas.")


class MarginStack(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade da pilha de margens."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    margins: list[MarginStackItem] = Field(default_factory=list, description="Itens da pilha de margens.")


class SegmentPanelItem(BaseModel):
    name: str = Field(description="Nome do segmento operacional conforme reportado pelo emissor.")
    receita_terceiros: CanonicalDecimal | None = Field(default=None, description="Receita originada de terceiros.")
    receita_intersegmentos: CanonicalDecimal | None = Field(default=None, description="Receitas entre segmentos.")
    receita_total: CanonicalDecimal | None = Field(default=None, description="Soma das receitas de terceiros e intersegmentos.")
    resultado: CanonicalDecimal | None = Field(default=None, description="Resultado atribuído ao segmento.")
    ebitda: CanonicalDecimal | None = Field(default=None, description="EBITDA atribuído ao segmento.")
    margem: CanonicalDecimal | None = Field(default=None, description="Margem do segmento.")
    ativos: CanonicalDecimal | None = Field(default=None, description="Ativos alocados ao segmento.")
    capex: CanonicalDecimal | None = Field(default=None, description="CAPEX realizado no segmento.")
    participacao_consolidado: CanonicalDecimal | None = Field(default=None, description="Fração de representatividade no consolidado.")
    comparacao_anterior: CanonicalDecimal | None = Field(default=None, description="Variação contra o período comparável anterior.")


class SegmentPanel(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade do painel de segmentos."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    segmentos: list[SegmentPanelItem] = Field(default_factory=list, description="Segmentos operacionais encontrados.")
    eliminacoes_reconciliacoes: str | None = Field(default=None, description="Fatos relativos às eliminações e conciliação dos segmentos.")


class ComparabilityItemDetail(BaseModel):
    category: str = Field(description="Categoria do item contábil ou evento (ex. 'impairment', 'provisao_material').")
    description: str = Field(description="Descrição factual do item contida nas demonstrações.")
    value: CanonicalDecimal | None = Field(default=None, description="Impacto financeiro do item.")
    unit: str = Field(description="Unidade do valor (ex.: 'BRL').")
    period_id: str = Field(description="Período em que o item ocorreu.")
    line_affected: str = Field(description="Linha contábil afetada.")
    cash_effect: Literal["cash", "non_cash", "unknown"] = Field(description="Indicação se há efeito financeiro imediato em caixa.")
    classification: Literal["explicitly_non_recurring", "comparability_relevant", "accounting_remeasurement", "unknown_recurrence"] = Field(
        description="Classificação de recorrência ou relevância contábil."
    )
    evidence_ids: list[str] = Field(default_factory=list, description="Lista de referências de proveniência factual.")


class ComparabilityItems(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade de itens que prejudicam a comparabilidade."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    items: list[ComparabilityItemDetail] = Field(default_factory=list, description="Detalhamento dos itens identificados.")


class CashReconciliationItem(BaseModel):
    item_id: str = Field(description="ID do componente (ex.: 'lucro_liquido', 'capex', 'var_estoques').")
    label: str = Field(description="Rótulo amigável do item.")
    value: CanonicalDecimal | None = Field(default=None, description="Valor do fluxo ou saldo apurado.")
    unit: str = Field(description="Unidade monetária do valor.")
    item_type: Literal["flow", "stock", "subtotal", "adjustment"] = Field(description="Natureza analítica do componente.")
    status: Literal["available", "unavailable"] = Field(description="Indica se o dado foi explicitamente encontrado ou é nulo.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências vinculadas.")


class CashReconciliation(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade do painel de reconciliação de caixa."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    reconciliation_items: list[CashReconciliationItem] = Field(default_factory=list, description="Componentes da reconciliação de caixa.")


class WorkingCapitalItem(BaseModel):
    metric_id: str = Field(description="ID da métrica de capital de giro (ex.: 'contas_receber', 'estoques').")
    label: str = Field(description="Rótulo legível.")
    current_balance: CanonicalDecimal | None = Field(default=None, description="Saldo no período atual.")
    comparison_balance: CanonicalDecimal | None = Field(default=None, description="Saldo no período de comparação.")
    variation: CanonicalDecimal | None = Field(default=None, description="Variação monetária calculada (saldo atual - anterior).")
    cash_flow_impact: CanonicalDecimal | None = Field(default=None, description="Impacto líquido no fluxo de caixa.")
    days_outstanding: CanonicalDecimal | None = Field(default=None, description="Prazo médio apurado (ex. DSO, DOH, DPO).")
    days_unit: str | None = Field(default=None, description="Unidade do prazo (ex.: 'dias').")


class WorkingCapitalPanel(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade do painel de capital de giro."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    items: list[WorkingCapitalItem] = Field(default_factory=list, description="Detalhamento das contas do capital de giro.")
    net_operating_working_capital: CanonicalDecimal | None = Field(default=None, description="Capital de giro operacional líquido total.")


class DebtMaturityFaixa(BaseModel):
    faixa: Literal["ate_12_meses", "1_a_2_anos", "2_a_3_anos", "3_a_5_anos", "acima_5_anos"] = Field(description="Faixa temporal do cronograma.")
    value: CanonicalDecimal = Field(description="Montante total de vencimento da dívida nesta faixa.")
    currency: str = Field(description="Moeda associada.")


class DebtProfile(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade do perfil de dívida."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    
    caixa_e_equivalentes: CanonicalDecimal | None = Field(default=None, description="Caixa e equivalentes.")
    aplicacoes_financeiras: CanonicalDecimal | None = Field(default=None, description="Aplicações financeiras de curto prazo.")
    divida_bruta: CanonicalDecimal | None = Field(default=None, description="Dívida bruta total.")
    divida_liquida: CanonicalDecimal | None = Field(default=None, description="Dívida líquida total.")
    divida_curto_prazo: CanonicalDecimal | None = Field(default=None, description="Dívida circulante.")
    divida_longo_prazo: CanonicalDecimal | None = Field(default=None, description="Dívida não circulante.")
    arrendamentos: CanonicalDecimal | None = Field(default=None, description="Passivos de arrendamentos contábeis.")
    divida_ajustada_com_arrendamentos: CanonicalDecimal | None = Field(default=None, description="Dívida total incluindo arrendamentos.")
    
    cronograma_vencimentos: list[DebtMaturityFaixa] = Field(default_factory=list, description="Faixas agregadas de vencimento divulgadas, sem datas de parcelas individuais.")
    cronograma_vencimentos_status: Literal["nao_coletado", "nao_divulgado", "desconhecido", "ausencia_verificada", "disponivel"] = Field(default="nao_coletado", description="Estado da coleta e verificação das faixas agregadas.")
    moedas: list[str] = Field(default_factory=list, description="Moedas de indexação.")
    indexadores: list[str] = Field(default_factory=list, description="Indexadores da dívida.")
    garantias: list[str] = Field(default_factory=list, description="Tipos de garantias declaradas.")
    covenants: list[str] = Field(default_factory=list, description="Textos de covenants coletados, sem indicar por si só compliance.")
    covenants_status: Literal["nao_coletado", "nao_divulgado", "desconhecido", "ausencia_verificada", "disponivel"] = Field(default="nao_coletado", description="Estado da coleta e verificação dos covenants.")
    inadimplencia_ou_descumprimento: bool | None = Field(default=None, description="Resultado verificado de inadimplência contratual. Nulo enquanto não coletado ou verificado.")
    inadimplencia_ou_descumprimento_status: Literal["nao_coletado", "nao_divulgado", "desconhecido", "ausencia_verificada", "disponivel"] = Field(default="nao_coletado", description="Estado da verificação da inadimplência contratual.")
    alavancagem: CanonicalDecimal | None = Field(default=None, description="Métrica de alavancagem calculada (ex.: Dívida Líquida / EBITDA).")


class ProvisionItem(BaseModel):
    category: str = Field(description="Categoria da obrigação (ex.: 'processos_judiciais', 'ambiental', 'barragens').")
    saldo_inicial: CanonicalDecimal | None = Field(default=None)
    adicoes: CanonicalDecimal | None = Field(default=None)
    reversoes: CanonicalDecimal | None = Field(default=None)
    pagamentos: CanonicalDecimal | None = Field(default=None)
    atualizacao_financeira: CanonicalDecimal | None = Field(default=None)
    efeito_cambial: CanonicalDecimal | None = Field(default=None)
    saldo_final: CanonicalDecimal | None = Field(default=None)
    parcela_corrente: CanonicalDecimal | None = Field(default=None)
    parcela_nao_corrente: CanonicalDecimal | None = Field(default=None)
    passivo_contingente_divulgado: CanonicalDecimal | None = Field(default=None, description="Passivos contingentes associados divulgados mas não provisionados.")
    limitacao_mensuracao: list[str] = Field(default_factory=list)


class ProvisionPanel(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade do painel de provisões."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    provisoes: list[ProvisionItem] = Field(default_factory=list, description="Detalhamento das provisões contábeis.")


class CapitalAllocationItem(BaseModel):
    allocation_id: str = Field(description="Identificador (ex.: 'capex_organico', 'dividendos', 'recompra').")
    label: str = Field(description="Rótulo amigável.")
    value: CanonicalDecimal = Field(description="Valor alocado.")
    unit: str = Field(description="Unidade monetária.")
    percentage_of_operating_cash: CanonicalDecimal | None = Field(default=None, description="Porcentagem correspondente sobre o caixa operacional gerado.")


class CapitalAllocation(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade do painel de alocação de capital."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    allocations: list[CapitalAllocationItem] = Field(default_factory=list, description="Detalhamento das destinações do fluxo de caixa.")


class AccountingJudgmentItem(BaseModel):
    theme: str = Field(description="Área contábil afetada (ex.: 'impairment', 'vida_util').")
    description: str = Field(description="Comentário descritivo ou premissa adotada pela companhia.")
    exposed_value: CanonicalDecimal | None = Field(default=None, description="Impacto monetário exposto.")
    premissas_sensibilidades: str | None = Field(default=None, description="Sensibilidades informadas pela companhia.")
    assurance_level: Literal["audit", "limited_review", "none", "unknown"] = Field(default="unknown", description="Nível de asseguração contábil.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências de auditoria associadas.")
    limitations: list[str] = Field(default_factory=list, description="Restrições do julgamento.")


class AccountingJudgments(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade dos julgamentos contábeis."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    judgments: list[AccountingJudgmentItem] = Field(default_factory=list, description="Julgamentos de estimativas e parecer de auditoria.")


class MaterialChangeItem(BaseModel):
    event_date: date | None = Field(default=None, description="Data da ocorrência ou protocolo.")
    category: str = Field(description="Categoria do evento.")
    title: str = Field(description="Título curto do evento.")
    summary: str = Field(description="Resumo factual do ocorrido.")
    related_value: CanonicalDecimal | None = Field(default=None, description="Valor monetário associado ao evento.")
    period_affected: str | None = Field(default=None, description="Período contábil impactado.")
    related_metrics: list[str] = Field(default_factory=list, description="Métricas de suporte afetadas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências correspondentes.")


class MaterialChanges(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade do painel de mudanças materiais."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    changes: list[MaterialChangeItem] = Field(default_factory=list, description="Linha do tempo analítica com fatos financeiramente relevantes.")


class NeutralConclusion(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade da conclusão neutra."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências de suporte às conclusões.")
    
    supported_fundamentals: list[str] = Field(default_factory=list, description="Afirmações neutras sobre tendências dos fundamentos da companhia.")
    pressure_points: list[str] = Field(default_factory=list, description="Fatos representando pontos de pressão financeira ou operacional.")
    cyclical_or_comparability_factors: list[str] = Field(default_factory=list, description="Fatores exógenos ou contábeis que desafiam a comparabilidade direta.")
    analysis_limits: list[str] = Field(default_factory=list, description="Limites que impedem inferências definitivas baseadas nos dados.")
    observed_changes: list[str] = Field(default_factory=list, description="Lista de mudanças factuais observadas nos indicadores sem julgamento de valor.")


class NextFilingWatchlistItem(BaseModel):
    metric: str = Field(description="Identificador da métrica a monitorar.")
    reason: str = Field(description="Fato que justifica o monitoramento.")
    last_value: CanonicalDecimal | None = Field(default=None, description="Último valor registrado.")
    comparison_value: CanonicalDecimal | None = Field(default=None, description="Valor comparável anterior.")
    recent_trend: str = Field(description="Direção ou padrão recente constatado.")
    condition_to_watch: str = Field(description="Condição factual sugerida para observação no próximo relatório.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")


class NextFilingWatchlist(BaseModel):
    status: Literal["available", "partial", "unavailable", "not_applicable"] = Field(
        description="Disponibilidade da lista de acompanhamento de próximos resultados."
    )
    period_id: str | None = Field(default=None, description="Período do relatório.")
    comparison_period_id: str | None = Field(default=None, description="Período de comparação.")
    scope: AnaliseEscopo = Field(description="Escopo societário considerado.")
    limitations: list[str] = Field(default_factory=list, description="Lista de limitações factuais encontradas.")
    evidence_ids: list[str] = Field(default_factory=list, description="Evidências associadas.")
    items: list[NextFilingWatchlistItem] = Field(default_factory=list, description="Itens de monitoramento para a próxima divulgação.")


class AnaliseFundamentalistaResposta(BaseModel):
    """
    Payload unificado e estruturado do Relatório de Análise Fundamentalista.
    """
    report_id: str = Field(
        description="Identificador determinístico único do relatório gerado com base nos filtros aplicados.",
        examples=["rep_9512_consolidated_annual_fy_5_latest_2026.4_runtime"]
    )
    report_version: str = Field(
        description="Versão lógica do formato/layout do relatório para compatibilidade de renderização na UI.",
        examples=["2.1.0"]
    )
    companhia: AnaliseCompanhiaResumo = Field(description="Cadastral básico da companhia analisada.")
    contexto: AnaliseContextoPadrao = Field(description="Contexto informacional padrão (período ativo sugerido, escopo).")
    qualidade: AnaliseQualidadeResumo = Field(description="Métricas agregadas de qualidade dos dados para o recorte.")
    resolution: AnaliseResolutionMetadata = Field(description="Metadados indicando a origem e método de cálculo da resposta.")
    metodologia: dict[str, object] = Field(
        description="Resumo metodológico declarativo das regras aplicadas para auditoria externa.",
        examples=[{
            "motor_versao": "2026.4",
            "etapas_definicao": {
                "ponto_partida": "Identidade e qualidade cadastral/cobertura"
            }
        }]
    )
    etapas: AnaliseFundamentalistaEtapas = Field(description="Pilares de análise com dados históricos estruturados.")
    evidence_index: dict[str, CompactEvidenceRef] = Field(
        default_factory=dict,
        description="Mapa chave-valor indexando cada evidence_id para sua referência compacta amigável."
    )
    evidence_graph: AnaliseEvidenceGraph | None = Field(
        default=None,
        description="Grafo de linhagem factual contendo nós e arestas direcionadas (presente apenas se include=evidence_graph)."
    )
    event_buckets: list[AnaliseEventBucket] = Field(
        default_factory=list,
        description="Agrupamentos agregados de eventos oficiais por período, família e severidade."
    )
    evidence_dossier: list[AnaliseEvidenceDossierItem] = Field(
        default_factory=list,
        description="Dossiê factual priorizado para apoiar a UI sem exigir inferências no frontend."
    )
    diagnostico_fundamental: DiagnosticoFundamental | None = Field(default=None, description="Diagnóstico fundamental da companhia.")
    result_bridge: ResultBridge | None = Field(default=None, description="Ponte de resultados operacionais.")
    margin_stack: MarginStack | None = Field(default=None, description="Pilha de margens de rentabilidade.")
    segment_panel: SegmentPanel | None = Field(default=None, description="Painel de segmentos operacionais.")
    comparability_items: ComparabilityItems | None = Field(default=None, description="Itens que prejudicam a comparabilidade contábil.")
    cash_reconciliation: CashReconciliation | None = Field(default=None, description="Painel de reconciliação de caixa.")
    working_capital_panel: WorkingCapitalPanel | None = Field(default=None, description="Painel de capital de giro.")
    debt_profile: DebtProfile | None = Field(default=None, description="Perfil de endividamento da companhia.")
    provision_panel: ProvisionPanel | None = Field(default=None, description="Painel de provisões contábeis.")
    capital_allocation: CapitalAllocation | None = Field(default=None, description="Painel de alocação de capital.")
    accounting_judgments: AccountingJudgments | None = Field(default=None, description="Estimativas e julgamentos contábeis materiais.")
    material_changes: MaterialChanges | None = Field(default=None, description="Painel de mudanças materiais financeiras.")
    neutral_conclusion: NeutralConclusion | None = Field(default=None, description="Conclusão analítica neutra.")
    next_filing_watchlist: NextFilingWatchlist | None = Field(default=None, description="Lista de acompanhamento para o próximo resultado.")



class AnaliseFundamentalistaEventosResposta(BaseModel):
    companhia: AnaliseCompanhiaResumo
    calculation_version: CalculationVersion
    escopo: AnaliseEscopo
    periodicidade: AnalisePeriodicidade
    base_periodo: AnaliseBasePeriodo
    horizonte_anos: int
    as_of: date | None = Field(default=None, description="Data de corte informacional aplicada.")
    bucket: str | None = Field(default=None, description="Bucket temporal filtrado (`YYYY` ou `YYYY-MM`).")
    items: list[AnaliseEvento] = Field(default_factory=list, description="Eventos ordenados do mais recente para o mais antigo.")
    next_cursor: str | None = Field(default=None, description="Cursor opaco para próxima página, quando houver.")


class AnaliseEvidenceDocumentDetails(BaseModel):
    """
    Metadados de auditoria e proveniência documental de um formulário oficial entregue na CVM.
    """
    form: AnaliseForm = Field(description="Formulário CVM original: 'DFP', 'ITR', 'FRE', 'FCA' ou 'CGVN'.")
    document_id: int | None = Field(
        default=None,
        description="Identificador único oficial do documento no repositório da CVM.",
        examples=[95431]
    )
    version: int | None = Field(
        default=None,
        description="Versão oficial do documento declarada pelo emissor (ex: retificações geram versão > 1).",
        examples=[1]
    )
    filed_at: date | None = Field(
        default=None,
        description="Data oficial de entrega e protocolo do documento na CVM.",
        examples=["2025-03-15"]
    )
    link_download: str | None = Field(
        default=None,
        description="URL direta de download do ZIP/PDF oficial nos servidores públicos da CVM.",
        examples=["https://dados.cvm.gov.br/dfp/2025/v1.zip"]
    )


class AnaliseEvidenceRelationship(BaseModel):
    """
    Relacionamento lógico documentado para fins de explicabilidade acionável de uma evidência.
    """
    target_id: str = Field(
        description="ID da evidência ou fórmula relacionada de destino. Deve ser tratado de forma opaca pelo cliente.",
        examples=["ev::9512::metric::consolidated::none::fy::receita_liquida::FY2025"]
    )
    relation_type: str = Field(
        description="Descrição técnica do conector lógico.",
        examples=["derivada_de"]
    )
    note: str = Field(
        description="Mensagem em português brasileiro detalhando o motivo ou premissa matemática da conexão.",
        examples=["Calculado como: receita_liquida - custo_vendas"]
    )


class AnaliseFundamentalistaEvidenciaDetalhe(BaseModel):
    """
    Payload completo de auditoria sob demanda para uma evidência factual específica.
    """
    evidence_id: str = Field(
        description="Identificador único e estável da evidência consultada. Deve ser tratado de forma opaca pelo cliente.",
        examples=["ev::9512::metric::consolidated::none::fy::receita_liquida::FY2025"]
    )
    type: Literal["observation", "signal", "event", "document", "restatement"] = Field(
        description="Tipo semântico da evidência, definindo o preenchimento dos blocos opcionais."
    )
    label: str = Field(
        description="Rótulo formatado para exibição na UI.",
        examples=["Receita Líquida no período FY2025"]
    )
    period_id: str | None = Field(
        default=None,
        description="Período canônico correspondente à evidência.",
        examples=["FY2025"]
    )
    metric: AnaliseMetricaCatalogoItem | None = Field(
        default=None,
        description="Detalhes do catálogo de métricas (nome, fórmula, contas candidatas) se type='observation'."
    )
    observation: AnaliseSeriesObservation | None = Field(
        default=None,
        description="Fato ou ponto financeiro correspondente (valor, unidade, escala, proveniência) se type='observation'."
    )
    document: AnaliseEvidenceDocumentDetails | None = Field(
        default=None,
        description="Metadados e link do documento de origem oficial na CVM."
    )
    relationships: list[AnaliseEvidenceRelationship] = Field(
        default_factory=list,
        description="Caminhos direcionados demonstrando a derivação da evidência a partir de outras métricas ou fatos de suporte."
    )


class AnaliseEvidenceTrailResponse(BaseModel):
    root_evidence_id: str = Field(description="Identificador opaco da evidência raiz solicitada.")
    nodes: list[AnaliseEvidenceGraphNode] = Field(default_factory=list, description="Nós da trilha focal limitada.")
    edges: list[AnaliseEvidenceGraphEdge] = Field(default_factory=list, description="Relações factuais adjacentes à evidência raiz.")
    truncated: bool = Field(description="Indica se a resposta foi truncada por limite de profundidade ou quantidade de nós.")
