from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.comum import BrazilianDateTime, Paginacao


class RespostaAgendamentoSincronizacao(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"example": {"id_tarefa": "a37f0f88-44b9-4cff-9b0d-b826e4e8f367", "status": "agendada"}}
    )

    id_tarefa: str = Field(description="Identificador da task assíncrona (Celery).")
    status: str = Field(description='Estado inicial do disparo da tarefa. Valor esperado: "agendada".')
    lote_id: str | None = Field(default=None, description="Identificador do lote persistido na fila de admissao.")


class AnaliseArquivo(BaseModel):
    file_name: str = Field(description="Nome do arquivo ou membro do zip.")
    file_size: str = Field(description="Tamanho formatado (ex.: KB, MB).")
    rows_count: int = Field(description="Número de linhas de dados no arquivo.")
    columns_count: int = Field(description="Número de colunas no arquivo.")
    header_columns: list[str] = Field(description="Lista com os nomes das colunas.")
    encoding: str | None = Field(default=None, description="Encoding detectado/usado.")
    delimiter: str = Field(description="Delimitador de campos detectado/usado.")


class ExecucaoSincronizacaoResumo(BaseModel):
    id: str = Field(description="ID da execução de sincronização.")
    id_tarefa: str | None = Field(
        default=None, description="ID da task no Celery associada à execução, quando disponível."
    )
    tipo_fonte: str = Field(description='Tipo da fonte processada (ex.: "cadastro", "dfp", "itr").')
    arquivo: str = Field(description="Nome do arquivo (CSV ou ZIP) associado à execução.")
    status: str = Field(
        description=(
            "Status persistido da execucao. "
            "Valores operacionais esperados incluem: "
            "`agendada`, `em_execucao`, `aguardando_ingestao`, `sucesso`, `sucesso_com_alerta`, "
            "`sem_alteracao`, `falha`, `falha_qualidade` e `cancelada`."
        )
    )
    iniciada_em: BrazilianDateTime = Field(description="Data e hora de início da execução, em `DD/MM/AAAA HH:MM:SS`.")
    finalizada_em: BrazilianDateTime | None = Field(
        description="Data e hora de finalização da execução, em `DD/MM/AAAA HH:MM:SS`."
    )
    total_linhas_lidas: int = Field(description="Total de linhas de dados lidas nos arquivos da execução.")
    total_inseridos: int = Field(
        description=(
            "Total de linhas válidas que criaram um registro ou vínculo de domínio inexistente. "
            "Não representa simplesmente o volume processado por um upsert."
        )
    )
    total_atualizados: int = Field(
        description=(
            "Total de linhas válidas associadas a registros existentes que modificaram ao menos "
            "um campo de negócio. Mudanças apenas de proveniência não entram neste total."
        )
    )
    total_inalterados: int = Field(
        description=(
            "Total de linhas válidas já representadas no domínio e sem alteração de negócio. "
            "O arquivo remoto pode ter mudado em bytes ou metadados mesmo quando este total é positivo."
        )
    )
    total_rejeitados: int = Field(description="Total de registros enviados para quarentena.")
    analise_arquivos: list[AnaliseArquivo] | None = Field(
        default=None, description="Análise dos arquivos processados nesta execução."
    )
    id_execucao_pai: str | None = Field(
        default=None, description="ID da execução pai, se esta for uma execução filha."
    )
    tipo_execucao: str | None = Field(
        default=None, description="Tipo da execução: arquivo_zip, arquivo_membro, ou arquivo_simples."
    )
    arquivo_principal: str | None = Field(
        default=None, description="Nome do arquivo ZIP principal para execuções membro."
    )
    filhos_total: int | None = Field(
        default=None, description="Quantidade total de arquivos membros/filhos agendados."
    )
    filhos_concluidos: int | None = Field(
        default=None, description="Quantidade de arquivos membros/filhos concluídos com sucesso."
    )
    filhos_falha: int | None = Field(
        default=None, description="Quantidade de arquivos membros/filhos que falharam."
    )
    filhos_em_andamento: int | None = Field(
        default=None, description="Quantidade de arquivos membros/filhos em andamento."
    )
    state: str | None = Field(
        default=None,
        description="Estado operacional agregado desta execucao para consumo direto por UI/CLI.",
    )
    liveness: IngestionOperationalLiveness | None = Field(
        default=None,
        description="Liveness agregado da run associada a esta execucao, quando existir run correlata.",
    )
    blocking: IngestionOperationalBlocking | None = Field(
        default=None,
        description="Motivo de espera/bloqueio agregado desta execucao, quando houver.",
    )
    cancellation: IngestionOperationalCancellation | None = Field(
        default=None,
        description="Ultimo pedido de cancelamento persistido para esta execucao, quando houver.",
    )
    last_error: IngestionOperationalError | None = Field(
        default=None,
        description="Erro operacional mais recente conhecido para esta execucao, quando houver.",
    )
    next_action: str | None = Field(
        default=None,
        description=(
            "Acao recomendada para esta execucao: `wait`, `recover`, `inspect_error` ou `none`. "
            "`recover` pode aparecer tanto em estado `stale` quanto em falha marcada como recuperavel pelo recovery sweep."
        ),
    )
    links: dict[str, str] | None = Field(
        default=None,
        description="Links relativos para detalhe desta execucao, run associada e rotas operacionais relacionadas.",
    )


class ListaExecucoesSincronizacao(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"example": {"dados": [], "paginacao": {"pagina": 1, "tamanho_pagina": 100, "total": 0}}}
    )

    dados: list[ExecucaoSincronizacaoResumo] = Field(description="Lista paginada de execuções.")
    paginacao: Paginacao = Field(description="Metadados de paginação da listagem.")


class ExecucaoSincronizacaoDetalhe(BaseModel):
    id: str = Field(description="ID da execução de sincronização.")
    id_tarefa: str | None = Field(
        default=None, description="ID da task no Celery que iniciou a execução, quando conhecido."
    )
    tipo_fonte: str = Field(description='Tipo da fonte processada (ex.: "cadastro", "dfp", "itr").')
    ano: int | None = Field(description="Ano de referência do processamento, quando aplicável.")
    arquivo: str = Field(description="Arquivo principal associado à execução.")
    url: str = Field(description="URL remota da fonte utilizada no processamento.")
    hash_arquivo: str | None = Field(description="Hash SHA-256 do arquivo processado.")
    status: str = Field(
        description=(
            "Status persistido da execucao. "
            "Valores operacionais esperados incluem: "
            "`agendada`, `em_execucao`, `aguardando_ingestao`, `sucesso`, `sucesso_com_alerta`, "
            "`sem_alteracao`, `falha`, `falha_qualidade` e `cancelada`."
        )
    )
    iniciada_em: BrazilianDateTime = Field(description="Data e hora de início, em `DD/MM/AAAA HH:MM:SS`.")
    finalizada_em: BrazilianDateTime | None = Field(description="Data e hora de fim, em `DD/MM/AAAA HH:MM:SS`.")
    total_linhas_lidas: int = Field(description="Total de linhas de dados lidas nos arquivos da execução.")
    total_inseridos: int = Field(
        description=(
            "Linhas válidas que criaram registro ou vínculo de domínio inexistente; "
            "não é o total processado pelo upsert."
        )
    )
    total_atualizados: int = Field(
        description="Linhas válidas que modificaram campos de negócio de registros existentes."
    )
    total_inalterados: int = Field(
        description="Linhas válidas reprocessadas sem alteração de negócio; proveniência técnica não conta como mudança."
    )
    total_rejeitados: int = Field(description="Total rejeitado para quarentena.")
    mensagem_erro: str | None = Field(description="Mensagem de erro in caso de falha.")
    analise_arquivos: list[AnaliseArquivo] | None = Field(
        default=None, description="Análise detalhada dos arquivos processados nesta execução."
    )
    id_execucao_pai: str | None = Field(
        default=None, description="ID da execução pai, se esta for uma execução filha."
    )
    tipo_execucao: str | None = Field(
        default=None, description="Tipo da execução: arquivo_zip, arquivo_membro, ou arquivo_simples."
    )
    arquivo_principal: str | None = Field(
        default=None, description="Nome do arquivo ZIP principal para execuções membro."
    )
    filhos_total: int | None = Field(
        default=None, description="Quantidade total de arquivos membros/filhos agendados."
    )
    filhos_concluidos: int | None = Field(
        default=None, description="Quantidade de arquivos membros/filhos concluídos com sucesso."
    )
    filhos_falha: int | None = Field(
        default=None, description="Quantidade de arquivos membros/filhos que falharam."
    )
    filhos_em_andamento: int | None = Field(
        default=None, description="Quantidade de arquivos membros/filhos em andamento."
    )
    execucoes_filhas: list[ExecucaoSincronizacaoResumo] | None = Field(
        default=None, description="Resumo das execuções filhas, caso aplicável."
    )
    state: str | None = Field(
        default=None,
        description="Estado operacional agregado desta execucao para consumo direto por UI/CLI.",
    )
    liveness: IngestionOperationalLiveness | None = Field(
        default=None,
        description="Liveness agregado da run associada a esta execucao, quando existir run correlata.",
    )
    blocking: IngestionOperationalBlocking | None = Field(
        default=None,
        description="Motivo de espera/bloqueio agregado desta execucao, quando houver.",
    )
    cancellation: IngestionOperationalCancellation | None = Field(
        default=None,
        description="Ultimo pedido de cancelamento persistido para esta execucao, quando houver.",
    )
    last_error: IngestionOperationalError | None = Field(
        default=None,
        description="Erro operacional mais recente conhecido para esta execucao, quando houver.",
    )
    next_action: str | None = Field(
        default=None,
        description="Acao recomendada para esta execucao: `wait`, `recover`, `inspect_error` ou `none`.",
    )
    links: dict[str, str] | None = Field(
        default=None,
        description="Links relativos para detalhe desta execucao, run associada e rotas operacionais relacionadas.",
    )


class TarefaAgendadaResumo(BaseModel):
    tipo_fonte: str = Field(description='Tipo da fonte agendada (ex.: "cadastro", "dfp", "itr", "fre").')
    ano: int | None = Field(description="Ano da sincronizacao quando aplicavel.")
    id_tarefa: str = Field(
        description=(
            "Identificador operacional da execucao assíncrona. "
            "O valor e persistido em `execucoes_sincronizacao.id_tarefa` antes da reserva e publicacao Celery; "
            "a etapa só recebe mensagem Celery depois de obter uma vaga da fila persistida."
        )
    )
    lote_id: str | None = Field(default=None, description="Identificador do lote que preserva a ordem de chegada.")


class RespostaAgendamentoEmLote(BaseModel):
    status: str = Field(description='Status do disparo em lote. Valor esperado: "agendada".')
    lote_id: str | None = Field(default=None, description="Identificador do lote na fila persistida.")
    tarefas: list[TarefaAgendadaResumo] = Field(
        description=(
            "Lista das execucoes registradas no lote e mantidas na fila persistida pela ordem de chegada. "
            "O cadastro tem precedencia temporal na admissao do lote; as fontes ZIP avançam uma por vez, e os CSVs liberados entram antes de novos ZIPs."
        )
    )


class SolicitacaoCancelamentoSincronizacao(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id_execucao": "6a31c7f8-1c89-4f3d-87db-7e6a8e196999",
                    "terminar_imediatamente": True,
                    "motivo": "Execução duplicada do mesmo ano.",
                },
                {
                    "id_tarefa": "a37f0f88-44b9-4cff-9b0d-b826e4e8f367",
                    "terminar_imediatamente": True,
                    "motivo": "Parada operacional solicitada por administrador.",
                },
            ]
        }
    )

    id_execucao: UUID | None = Field(
        default=None,
        description=(
            "ID da execução registrada em `execucoes_sincronizacao`. "
            "Use este seletor quando a sincronização já aparece em `/ingestion/sincronizacoes`."
        ),
    )
    id_tarefa: str | None = Field(
        default=None,
        description=(
            "ID da task Celery retornado no disparo (`id_tarefa`). "
            "Use este seletor quando a execução ainda não apareceu na listagem, "
            "ou quando desejar revogar a task diretamente."
        ),
    )
    terminar_imediatamente: bool = Field(
        default=True,
        description=(
            "Quando `true`, envia revogação com `terminate=True` e sinal `SIGTERM` ao worker Celery. "
            "Este é modo recomendado para interromper sincronizações já em execução. "
            "Quando `false`, a API apenas revoga a task no broker; tarefas já iniciadas podem continuar até conclusão."
        ),
    )
    motivo: str | None = Field(
        default=None,
        description=(
            "Motivo livre para auditoria operacional. "
            "Quando informado, é incorporado à mensagem persistida na execução cancelada."
        ),
        max_length=1000,
    )


class RespostaCancelamentoSincronizacao(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id_execucao": "6a31c7f8-1c89-4f3d-87db-7e6a8e196999",
                "id_tarefa": "a37f0f88-44b9-4cff-9b0d-b826e4e8f367",
                "execucao_encontrada": True,
                "status_execucao": "cancelada",
                "revogacao_solicitada": True,
                "terminar_imediatamente": True,
                "mensagem": "Sincronização cancelada com sucesso.",
            }
        }
    )

    id_execucao: str | None = Field(
        description="ID da execução cancelada, quando a task já havia materializado registro no banco."
    )
    id_tarefa: str | None = Field(
        default=None,
        description=(
            "ID da task revogada no Celery. "
            "Pode ser `null` quando o cancelamento ocorreu apenas sobre um "
            "registro legado em banco sem vínculo de task."
        ),
    )
    execucao_encontrada: bool = Field(
        description="Indica se existia registro em `execucoes_sincronizacao` associado ao seletor informado."
    )
    status_execucao: str | None = Field(
        default=None,
        description=(
            "Status final persistido na execução quando ela foi encontrada. "
            "Valor esperado após cancelamento bem-sucedido: `cancelada`."
        ),
    )
    revogacao_solicitada: bool = Field(description="Indica se a API enviou comando de revogação ao Celery.")
    terminar_imediatamente: bool = Field(description="Espelha opção recebida na solicitação.")
    mensagem: str = Field(description="Resumo textual do efeito aplicado pela API.")


class RegistroQuarentenaResposta(BaseModel):
    id: str = Field(description="Identificador do registro em quarentena.")
    execucao_sincronizacao_id: str = Field(description="ID da execucao de sincronizacao associada.")
    arquivo_origem: str = Field(description="Arquivo de origem da linha rejeitada.")
    ano_origem: int | None = Field(description="Ano de origem do arquivo processado.")
    linha_origem: int | None = Field(description="Numero da linha de origem no CSV.")
    motivo: str = Field(description="Motivo da rejeicao.")
    dados_originais: dict[str, Any] = Field(description="Payload bruto da linha rejeitada.")
    criado_em: BrazilianDateTime = Field(
        description="Data e hora de criacao do registro de quarentena, em `DD/MM/AAAA HH:MM:SS`."
    )


class ListaRegistrosQuarentena(BaseModel):
    dados: list[RegistroQuarentenaResposta] = Field(description="Lista paginada de registros em quarentena.")
    paginacao: Paginacao = Field(description="Metadados de paginacao da listagem.")


class HistoricoAlteracaoCampoResposta(BaseModel):
    id: str = Field(description="Identificador do evento de alteracao.")
    entidade: str = Field(description="Nome da entidade de negocio alterada.")
    entidade_id: str = Field(description="ID da entidade alterada.")
    companhia_id: str | None = Field(description="ID da companhia relacionada quando houver.")
    campo: str = Field(description="Campo alterado.")
    valor_anterior: str | None = Field(description="Valor anterior normalizado.")
    valor_novo: str | None = Field(description="Valor novo normalizado.")
    alterado_em: BrazilianDateTime = Field(
        description="Data e hora da alteracao registrada, em `DD/MM/AAAA HH:MM:SS`."
    )
    execucao_sincronizacao_id: str = Field(description="Execucao que originou a alteracao.")
    arquivo_origem: str = Field(description="Arquivo de origem da alteracao.")
    ano_origem: int | None = Field(description="Ano de origem do arquivo.")


class ListaHistoricoAlteracoes(BaseModel):
    dados: list[HistoricoAlteracaoCampoResposta] = Field(description="Lista paginada de alteracoes por campo.")
    paginacao: Paginacao = Field(description="Metadados de paginacao da listagem.")


class IngestionHistoryCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = Field(description="Estado da captura: completa, parcial ou indisponivel.")
    complete: bool = Field(description="Indica se a versao pode servir de base para inferir retiradas.")
    reason: str | None = Field(default=None, description="Motivo da cobertura parcial ou indisponivel.")
    expected_members: list[str] = Field(default_factory=list, description="Membros esperados para o escopo.")
    captured_members: list[str] = Field(default_factory=list, description="Membros com conteudo historico persistido.")


class IngestionHistoryReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_type: Literal["package", "member"] = Field(description="Tipo do recurso historico referenciado.")
    id: str = Field(description="UUID imutavel do manifesto historico.")
    href: str = Field(description="Caminho relativo para consultar o manifesto pela API de historico.")
    file_id: str = Field(description="Identificador estavel do arquivo logico de ingestao.")
    member_name: str | None = Field(default=None, description="Nome do membro, para referencias de versao de dados.")
    row_kind: str | None = Field(default=None, description="Projecao historica do membro, quando aplicavel.")
    sha256: str = Field(description="SHA-256 do pacote ou membro capturado.")
    coverage_status: str = Field(description="Estado de cobertura comprovado no manifesto.")
    coverage_complete: bool = Field(description="Se esta captura e completa para comparacoes que inferem retiradas.")
    coverage_reason: str | None = Field(default=None, description="Motivo registrado para cobertura parcial ou indisponivel.")


class IngestionHistoryVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_type: Literal["member"] = Field(default="member", description="Tipo de manifesto historico.")
    id: str = Field(description="UUID imutavel da versao capturada. Hashes iguais podem pertencer a versoes distintas.")
    file_id: str = Field(description="Identificador estavel do arquivo logico de ingestao.")
    tipo_fonte: str = Field(description="Fonte CVM da versao.")
    ano: int | None = Field(default=None, description="Ano do escopo, quando aplicavel.")
    dataset: str | None = Field(default=None, description="Dataset logico normalizado associado a versao.")
    row_kind: str | None = Field(default=None, description="Representacao do member, como um tipo normalizado, `raw_csv` ou `raw_text`.")
    member_name: str = Field(description="Nome do arquivo membro ou do CSV/TXT versionado.")
    run_id: str | None = Field(default=None, description="Run que capturou a versao.")
    execucao_sincronizacao_id: str | None = Field(default=None, description="Execucao administrativa associada.")
    sha256: str = Field(description="SHA-256 do conteudo remoto capturado.")
    contrato_version: str = Field(description="Versao do contrato de identidade e normalizacao usada para comparar os registros.")
    identity_strategy: Literal[
        "natural_key", "content_hash_multiset", "natural_key_or_content_hash_multiset"
    ] = Field(
        description=(
            "Estrategia de identidade: chave natural, ocorrencias por conteudo, ou estrategia hibrida que usa "
            "chave natural somente quando o adapter prova sua presenca e recorre a ocorrencias por conteudo nos demais casos."
        )
    )
    captured_at: BrazilianDateTime = Field(description="Instante em que a captura foi publicada no historico.")
    base_version_id: str | None = Field(default=None, description="Versao anterior usada como base comparavel, se houver.")
    coverage: IngestionHistoryCoverage = Field(description="Cobertura comprovada da captura.")
    total_records: int | None = Field(
        default=None,
        description="Quantidade de registros armazenados; `raw_csv` tambem conta o cabecalho estrutural.",
    )
    change_summary: dict[str, int] = Field(default_factory=dict, description="Contagens de inclusoes, retiradas e alteracoes para a base adjacente.")
    status: str = Field(default="published", description="Estado da versao no historico.")
    is_base_snapshot: bool = Field(default=False, description="Indica se esta versao inicia uma cadeia comparavel.")


class IngestionHistoryVersionPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[IngestionHistoryVersion] = Field(description="Versoes ordenadas da mais recente para a mais antiga.")
    next_cursor: str | None = Field(default=None, description="Cursor opaco para a proxima pagina.")
    total: int | None = Field(default=None, ge=0, description="Total quando disponivel sem varrer o historico.")


class IngestionHistoryPackageMember(BaseModel):
    model_config = ConfigDict(extra="forbid")

    member_name: str = Field(description="Nome relativo do membro inventariado no pacote.")
    sha256: str | None = Field(default=None, description="SHA-256 do membro, quando os bytes foram capturados.")
    size_bytes: int | None = Field(default=None, ge=0, description="Tamanho em bytes do membro.")
    header: list[str] | None = Field(default=None, description="Cabecalho CSV detectado, quando aplicavel.")
    status: str = Field(description="Resultado de inventario/captura do membro.")
    coverage_status: str = Field(description="Cobertura historica do membro.")
    history_version_ids: list[str] = Field(
        default_factory=list,
        description="Versoes de todas as projecoes/row_kinds historicos vinculadas a este membro.",
    )


class IngestionHistoryPackageVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_type: Literal["package"] = Field(default="package", description="Tipo de manifesto historico.")
    id: str = Field(description="UUID imutavel da publicacao do pacote.")
    file_id: str = Field(description="Identificador estavel do arquivo logico de ingestao.")
    tipo_fonte: str = Field(description="Fonte CVM do pacote.")
    ano: int | None = Field(default=None, description="Ano do escopo, quando aplicavel.")
    logical_file: str = Field(description="Nome logico do arquivo ou pacote de origem.")
    run_id: str = Field(description="Run que observou/publicou o pacote.")
    execucao_sincronizacao_id: str | None = Field(default=None, description="Execucao administrativa associada.")
    sha256: str = Field(description="SHA-256 dos bytes do pacote ZIP/arquivo recebido.")
    contract_version: str = Field(description="Versao do contrato de inventario do pacote.")
    captured_at: BrazilianDateTime = Field(description="Instante da publicacao do manifesto do pacote.")
    base_version_id: str | None = Field(default=None, description="Manifesto completo comparavel anterior.")
    coverage: IngestionHistoryCoverage = Field(description="Cobertura comprovada do inventario do pacote.")
    member_count: int = Field(ge=0, description="Quantidade de membros inventariados.")
    complete_member_count: int = Field(ge=0, description="Quantidade de membros com cobertura completa.")
    inventory_included: bool = Field(
        description="Indica se a resposta inclui `members`; listagens podem devolver apenas contagens."
    )
    members: list[IngestionHistoryPackageMember] = Field(
        default_factory=list, description="Manifestos dos membros, incluindo hashes e versoes row_kind associadas."
    )
    change_summary: dict[str, int] | None = Field(
        default=None, description="Contagens de mudancas estruturais do pacote em relacao a base adjacente, quando houver."
    )
    status: str = Field(default="published", description="Estado do manifesto do pacote.")


IngestionHistoryResource = Annotated[
    IngestionHistoryVersion | IngestionHistoryPackageVersion,
    Field(discriminator="resource_type"),
]


class IngestionHistoryResourcePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[IngestionHistoryResource] = Field(
        description="Versoes de membros e manifestos de pacote, ordenados pela data de captura."
    )
    next_cursor: str | None = Field(default=None, description="Cursor opaco para a proxima pagina.")
    total: int | None = Field(default=None, ge=0, description="Total conhecido de recursos para os filtros.")


class IngestionHistoryPackagePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[IngestionHistoryPackageVersion] = Field(description="Manifestos de pacote, do mais recente ao mais antigo.")
    next_cursor: str | None = Field(default=None, description="Cursor opaco para a proxima pagina.")
    total: int | None = Field(default=None, ge=0, description="Quantidade de pacotes no escopo filtrado.")


class IngestionHistoryPackageChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    change_type: Literal["added", "removed", "updated"] = Field(
        description="Mudanca estrutural: membro incluido, removido sob inventario completo ou alterado."
    )
    member_name: str = Field(description="Nome relativo do membro cuja presenca ou metadado mudou.")
    previous: IngestionHistoryPackageMember | None = Field(default=None, description="Estado do membro na base.")
    current: IngestionHistoryPackageMember | None = Field(default=None, description="Estado do membro no alvo.")


class IngestionHistoryPackageChangeSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    added: int = Field(default=0, ge=0)
    removed: int = Field(default=0, ge=0)
    updated: int = Field(default=0, ge=0)
    unchanged: int | None = Field(default=None, ge=0)


class IngestionHistoryPackageChangePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_type: Literal["package"] = Field(default="package", description="Tipo de comparacao estrutural.")
    version_id: str = Field(description="Manifesto do pacote alvo.")
    base_version_id: str | None = Field(default=None, description="Manifesto do pacote usado como base.")
    coverage: IngestionHistoryCoverage = Field(description="Cobertura relevante para interpretar membros removidos.")
    summary: IngestionHistoryPackageChangeSummary | None = Field(default=None)
    items: list[IngestionHistoryPackageChange] = Field(description="Mudancas estruturais paginadas por nome de membro.")
    next_cursor: str | None = Field(default=None, description="Cursor opaco vinculado a alvo, base e filtros.")
    total: int | None = Field(default=None, ge=0)


class IngestionHistoryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    natural_key: dict[str, Any] = Field(
        description="Chave canonica do registro ou identidade por conteudo quando nao ha chave estavel declarada."
    )
    values: dict[str, Any] = Field(description="Valores normalizados ou campos brutos preservados para a versao.")
    occurrences: int = Field(default=1, ge=1, description="Quantidade de ocorrencias identicas quando o dataset usa comparacao por ocorrencias.")
    source_line: int | None = Field(default=None, description="Linha original para proveniencia, sem participar da identidade da comparacao.")
    source_file: str | None = Field(default=None, description="Nome do arquivo de origem.")
    source_sha256: str | None = Field(default=None, description="SHA-256 do membro de origem.")


class IngestionHistoryRecordPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: str = Field(description="Versao consultada.")
    history_version_id: str | None = Field(
        default=None, description="Versao de membro consultada quando `version_id` identifica um pacote."
    )
    member_name: str | None = Field(default=None, description="Membro consultado em um pacote ZIP.")
    coverage: IngestionHistoryCoverage = Field(description="Cobertura da versao consultada.")
    items: list[IngestionHistoryRecord] = Field(description="Registros normalizados da versao.")
    next_cursor: str | None = Field(default=None, description="Cursor opaco para a proxima pagina.")
    total: int | None = Field(default=None, ge=0, description="Total quando materializado para o membro.")


class IngestionHistoryFieldChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="Caminho do campo normalizado que mudou.")
    previous: Any = Field(
        description=(
            "Valor anterior do campo. `null` indica campo presente sem valor; `{'$missing': true}` indica que o campo "
            "nao existia na versao anterior."
        )
    )
    current: Any = Field(
        description=(
            "Valor atual do campo. `null` indica campo presente sem valor; `{'$missing': true}` indica que o campo "
            "nao existe na versao atual."
        )
    )


class IngestionHistoryChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    change_type: Literal["added", "removed", "updated", "variants_changed"] = Field(
        description="Tipo da mudanca: added, removed, updated ou variants_changed."
    )
    natural_key: dict[str, Any] = Field(description="Identidade do registro comparado.")
    previous: dict[str, Any] | list[dict[str, Any]] | None = Field(
        default=None,
        description="Valores anteriores; listas representam multiplas ocorrencias ou variantes da mesma identidade.",
    )
    current: dict[str, Any] | list[dict[str, Any]] | None = Field(
        default=None,
        description="Valores atuais; listas representam multiplas ocorrencias ou variantes da mesma identidade.",
    )
    changed_fields: list[IngestionHistoryFieldChange] = Field(default_factory=list, description="Campos alterados quando o pareamento por chave e inequivoco.")
    previous_occurrences: int | None = Field(default=None, description="Ocorrencias na base anterior para comparacao generica.")
    current_occurrences: int | None = Field(default=None, description="Ocorrencias no alvo para comparacao generica.")


class IngestionHistoryChangeSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    added: int = Field(default=0, ge=0, description="Registros incluidos na versao alvo.")
    removed: int = Field(default=0, ge=0, description="Registros retirados com cobertura completa comprovada.")
    updated: int = Field(default=0, ge=0, description="Registros existentes com valores alterados.")
    unchanged: int | None = Field(default=None, ge=0, description="Registros inalterados quando a contagem foi materializada.")


class IngestionHistoryChangePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_type: Literal["member"] = Field(default="member", description="Tipo de comparacao de registros.")
    version_id: str = Field(description="Versao alvo da comparacao.")
    history_version_id: str | None = Field(
        default=None, description="Versao de membro comparada quando `version_id` identifica um pacote."
    )
    base_version_id: str | None = Field(default=None, description="Versao usada como base comparativa.")
    history_base_version_id: str | None = Field(
        default=None, description="Versao de membro base quando `base_version_id` identifica um pacote."
    )
    member_name: str | None = Field(default=None, description="Membro comparado em um pacote ZIP.")
    coverage: IngestionHistoryCoverage = Field(description="Cobertura relevante para interpretar inclusoes e retiradas.")
    summary: IngestionHistoryChangeSummary | None = Field(
        default=None, description="Contagens totais da comparacao quando estiverem materializadas para a base usada."
    )
    items: list[IngestionHistoryChange] = Field(description="Mudancas paginadas da base para o alvo.")
    next_cursor: str | None = Field(default=None, description="Cursor opaco para a proxima pagina.")
    total: int | None = Field(default=None, ge=0, description="Total de mudancas quando materializado.")


IngestionHistoryChangeResource = Annotated[
    IngestionHistoryChangePage | IngestionHistoryPackageChangePage,
    Field(discriminator="resource_type"),
]


class DashboardExecucoesResposta(BaseModel):
    total_execucoes: int = Field(description="Total de execucoes registradas.")
    total_sucesso: int = Field(description="Quantidade de execucoes com status sucesso.")
    total_sem_alteracao: int = Field(description="Quantidade de execucoes sem alteracao.")
    total_falha: int = Field(description="Quantidade de execucoes com falha.")
    total_rejeitados: int = Field(
        description="Total historico acumulado de linhas rejeitadas por execucoes primarias (desduplicado, sem sobreposicao pai-filho)."
    )
    total_quarentena_pendente: int = Field(
        default=0,
        description="Total atual de registros pendentes em quarentena ativa na plataforma que requerem atencao ou resolucao.",
    )
    ultimas_execucoes: list[ExecucaoSincronizacaoResumo] = Field(
        description="Ultimas execucoes registradas (ordenadas por inicio desc)."
    )


class IngestionOperationalLiveness(BaseModel):
    heartbeat_at: BrazilianDateTime | None = Field(
        default=None,
        description="Ultimo heartbeat persistido para a fase atual, quando a execucao publica esse sinal.",
    )
    lease_owner: str | None = Field(default=None, description="Identificador do owner atual do lease operacional.")
    task_id: str | None = Field(default=None, description="ID da task Celery associada ao lease/fase atual.")
    phase_status: str | None = Field(
        default=None,
        description="Status da fase atual no ledger operacional, por exemplo `pending`, `running`, `succeeded`, `failed_retryable`, `failed_final`, `cancel_requested`, `cancelled` ou `stale`.",
    )
    is_stale: bool = Field(description="Indica se o heartbeat ficou velho demais para uma execucao que deveria estar rodando.")
    stale_after_seconds: int = Field(description="Threshold usado para classificar stale.")
    heartbeat_age_seconds: int | None = Field(
        default=None,
        description="Idade do heartbeat atual em segundos, quando houver heartbeat persistido.",
    )


class IngestionOperationalBlocking(BaseModel):
    reason_code: str = Field(
        description=(
            "Motivo compacto de espera ou bloqueio: `none`, `queued`, `awaiting_ingestion`, "
            "`awaiting_parent_window`, `stale` ou `manual_cancel`."
        )
    )
    detail: str | None = Field(default=None, description="Explicacao curta para UI operacional.")


class IngestionOperationalCancellation(BaseModel):
    status: str = Field(
        description="Status do pedido de cancelamento mais recente para este escopo: `none`, `requested`, `propagated` ou `completed`."
    )
    requested_by: str | None = Field(default=None, description="Identificador do originador do cancelamento, quando conhecido.")
    reason: str | None = Field(default=None, description="Motivo livre informado no cancelamento.")
    terminate_immediately: bool | None = Field(
        default=None,
        description="Se `true`, o pedido pediu revogacao imediata com encerramento do worker.",
    )
    requested_at: BrazilianDateTime | None = Field(default=None, description="Timestamp de criacao do pedido de cancelamento.")
    propagated_at: BrazilianDateTime | None = Field(
        default=None,
        description="Timestamp em que a API marcou a revogacao como propagada para tasks conhecidas.",
    )
    completed_at: BrazilianDateTime | None = Field(
        default=None,
        description="Timestamp em que o pedido foi encerrado do ponto de vista administrativo.",
    )
    affected_task_ids: list[str] | None = Field(default=None, description="Tasks afetadas pelo pedido mais recente.")


class IngestionOperationalError(BaseModel):
    error_type: str | None = Field(default=None, description="Classificacao curta do erro mais recente.")
    error_message: str | None = Field(default=None, description="Mensagem do erro mais recente.")
    retryable: bool | None = Field(default=None, description="Indica se o erro mais recente foi classificado como recuperavel.")
    phase: str | None = Field(default=None, description="Fase em que o erro mais recente foi registrado.")


class IngestionRunPhaseExecutionResumo(BaseModel):
    id: str = Field(description="ID do registro de fase.")
    phase: str = Field(
        description=(
            "Nome da fase operacional. Para DFP/ITR financeiro, valores esperados incluem "
            "`profile`, `normalize_artifact`, `load_typed_staging`, `promote`, `reconcile` e `complete`."
        )
    )
    status: str = Field(description="Status da fase no ledger operacional.")
    attempt: int = Field(description="Numero da tentativa desta fase para a mesma run.")
    task_id: str | None = Field(default=None, description="Task Celery associada a esta fase, quando conhecida.")
    lease_owner: str | None = Field(default=None, description="Owner do lease desta fase, quando conhecido.")
    started_at: BrazilianDateTime | None = Field(default=None, description="Inicio da fase.")
    heartbeat_at: BrazilianDateTime | None = Field(default=None, description="Ultimo heartbeat da fase.")
    finished_at: BrazilianDateTime | None = Field(default=None, description="Fim da fase.")
    cancel_requested_at: BrazilianDateTime | None = Field(default=None, description="Quando o cancelamento foi solicitado para a fase.")
    cancelled_at: BrazilianDateTime | None = Field(default=None, description="Quando a fase foi marcada como cancelada.")
    cancel_reason: str | None = Field(default=None, description="Motivo de cancelamento associado a esta fase.")
    error_type: str | None = Field(default=None, description="Tipo do erro associado a esta fase.")
    error_message: str | None = Field(default=None, description="Mensagem do erro associado a esta fase.")
    error_retryable: bool | None = Field(default=None, description="Se o erro de fase foi classificado como retryable.")
    input_artifact_uri: str | None = Field(
        default=None,
        description="URI local do artifact de entrada usado pela fase, quando registrado no manifesto operacional.",
    )
    output_artifact_uri: str | None = Field(
        default=None,
        description="URI local do artifact de saida produzido pela fase, quando registrado no manifesto operacional.",
    )
    metrics: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Snapshot resumido de metricas persistidas para a fase. Pode incluir `rows_read`, "
            "`rows_normalized`, `rows_loaded_to_stage`, `rows_reconciled_deleted` e `artifacts`."
        ),
    )


class ListaIngestionRunPhaseExecutions(BaseModel):
    dados: list[IngestionRunPhaseExecutionResumo] = Field(description="Timeline de fases persistidas para a run.")


class IngestionRunMemberResumo(BaseModel):
    id: str = Field(description="ID do member em `ingestion_file_members`.")
    ingestion_file_id: str = Field(description="ID do arquivo/pacote associado ao member.")
    member_name: str = Field(description="Nome canonico do member CSV dentro do artefato processado.")
    member_sha256: str = Field(description="Hash SHA-256 persistido para o payload bruto do member.")
    member_size_bytes: int = Field(description="Tamanho bruto do member em bytes.")
    row_count: int = Field(description="Quantidade de linhas de dados observada no member.")
    encoding: str | None = Field(default=None, description="Encoding detectado/usado para o member.")
    delimiter: str = Field(description="Delimitador CSV persistido para o member.")
    header: list[str] | None = Field(default=None, description="Cabecalho observado no member, quando registrado.")
    schema_status: str = Field(description="Status de schema persistido para o member.")
    schema_message: str | None = Field(default=None, description="Mensagem complementar de schema, quando houver.")
    row_kind: str | None = Field(default=None, description="Tipo interno de linha associado ao member, quando conhecido.")
    destino_promovido: str | None = Field(
        default=None,
        description="Tabela ou entidade promovida a partir deste member, quando conhecida pelo snapshot.",
    )
    required_member: bool | None = Field(
        default=None,
        description="Indica se o member e obrigatorio dentro do pacote da fonte, quando conhecido pelo snapshot.",
    )
    lifecycle_status: str | None = Field(
        default=None,
        description="Status de lifecycle do member na run, por exemplo `processed` ou `member_skipped`.",
    )
    quarantine_total: int = Field(description="Quantidade de itens de quarentena ancorados neste member.")
    delivery_total: int = Field(description="Quantidade de deliveries documentais capturadas para este member.")
    state: str = Field(
        description="Estado operacional sintetico do member: `processed`, `member_skipped`, `schema_invalid` ou `unknown`."
    )
    links: dict[str, str] | None = Field(
        default=None,
        description="Links relativos para operacoes correlatas deste member dentro da run.",
    )
    history_references: list[IngestionHistoryReference] = Field(
        default_factory=list,
        description="Versoes normalizadas/raw capturadas para este member, incluindo cobertura comprovada.",
    )


class ListaIngestionRunMembers(BaseModel):
    dados: list[IngestionRunMemberResumo] = Field(description="Inventario paginado de members associados a uma run.")
    paginacao: Paginacao = Field(description="Metadados de paginacao da listagem.")


class IngestionRecovery(BaseModel):
    eligible: bool = Field(description="Indica se o estado atual da run autoriza recovery e existe uma fonte executavel.")
    strategy: str | None = Field(
        default=None,
        description=(
            "Estrategia executavel atual: `replay_staged_rows`, `rerun_member_execution` ou `rerun_parent_execution`. "
            "`rerun_member_execution` exige uma execucao pai resolvida e um `IngestionFile` persistido que permita reabrir o ZIP."
        ),
    )
    reason_code: str = Field(
        description=(
            "Codigo estavel da avaliacao: `STAGED_ROWS_AVAILABLE`, `MEMBER_EXECUTION_AVAILABLE`, "
            "`PARENT_EXECUTION_AVAILABLE`, `NO_RECOVERY_SOURCE`, `NON_RETRYABLE_FAILURE`, "
            "`RUN_ALREADY_COMPLETED` ou `RUN_NOT_RECOVERABLE`. Para `rerun_member_execution`, "
            "`MEMBER_EXECUTION_AVAILABLE` exige `IngestionFile` persistido para o pacote pai."
        )
    )


class IngestionFailureAcknowledgementRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    reason: str = Field(
        min_length=3,
        max_length=2000,
        description="Conclusao operacional da investigacao que permite retirar a falha da fila de acao.",
    )


class IngestionFailureAcknowledgement(BaseModel):
    acknowledged_at: BrazilianDateTime = Field(description="Momento em que a falha foi reconhecida.")
    acknowledged_by: str = Field(description="Ator autenticado que reconheceu a falha.")
    reason: str = Field(description="Conclusao operacional informada pelo ator.")
    failure_key: str = Field(description="Identificador da ocorrencia de falha reconhecida.")


class IngestionOperationRunPreview(BaseModel):
    id: str = Field(description="ID da run.")
    execucao_sincronizacao_id: str | None = Field(default=None, description="Execucao correlata, quando houver.")
    tipo_fonte: str = Field(description="Fonte da run.")
    ano: int | None = Field(default=None, description="Ano da run, quando aplicavel.")
    status: str = Field(description="Status persistido da run.")
    phase: str = Field(description="Fase persistida da run.")
    state: str = Field(description="Estado operacional agregado desta run.")
    next_action: str | None = Field(default=None, description="Acao recomendada para consumidor desacoplado.")
    recovery: IngestionRecovery = Field(description="Elegibilidade e estrategia executavel de recuperacao da run.")
    failure_acknowledgement: IngestionFailureAcknowledgement | None = Field(
        default=None,
        description="Reconhecimento da falha atual, quando a investigacao ja foi encerrada.",
    )
    superseded: bool = Field(default=False, description="Indica se esta run foi superada por uma execucao de sucesso posterior.")
    superseded_by: dict[str, Any] | None = Field(default=None, description="Metadados da execucao de sucesso posterior que substituiu esta run.")
    liveness: IngestionOperationalLiveness | None = Field(default=None, description="Snapshot resumido de liveness.")
    blocking: IngestionOperationalBlocking | None = Field(default=None, description="Motivo agregado de espera/bloqueio.")


class IngestionOperationsResumo(BaseModel):
    generated_at: BrazilianDateTime = Field(description="Timestamp do snapshot operacional agregado.")
    run_counts: dict[str, int] = Field(description="Contagens agregadas de runs por estado operacional.")
    execution_counts: dict[str, int] = Field(description="Contagens agregadas de execucoes por status persistido.")
    cancellation_counts: dict[str, int] = Field(description="Contagens agregadas de pedidos de cancelamento por status.")
    task_counts: dict[str, int] = Field(
        description="Snapshot resumido das tasks Celery observadas no cluster para filas relacionadas a ingestao."
    )
    materialization_gate: dict[str, Any] | None = Field(
        default=None,
        description="Estado consolidado atual do gate de materializacao visto do ponto de vista da ingestao.",
    )
    active_runs: list[IngestionOperationRunPreview] = Field(
        description="Preview das runs atualmente ativas ou aguardando continuidade operacional."
    )
    recoverable_runs: list[IngestionOperationRunPreview] = Field(
        description="Preview das runs que hoje pedem `recover` ou outra acao administrativa equivalente."
    )
    revision: int = Field(default=0, description="Revisao monotona do snapshot observada pelo consumidor.")
    poll_after_ms: int = Field(default=5000, description="Intervalo sugerido para polling quando SSE nao estiver disponivel.")
    action_counts: dict[str, int] = Field(default_factory=dict, description="Contagem global por proxima acao de negocio.")
    waiting_for_operator_count: int = Field(default=0, description="Runs aguardando decisao ou continuidade explicita.")
    oldest_action_required_at: BrazilianDateTime | None = Field(default=None, description="Timestamp do item que espera acao ha mais tempo.")
    queue_health: list[dict[str, Any]] = Field(default_factory=list, description="Capacidade e backlog observados por fila Celery.")
    active_runs_total: int = Field(default=0, description="Total real de runs ativas, antes do preview.")
    recoverable_runs_total: int = Field(default=0, description="Total real de runs recuperaveis, antes do preview.")
    previews_truncated: bool = Field(default=False, description="Indica que algum preview foi truncado.")
    aggregate_progress: dict[str, int] = Field(default_factory=dict, description="Contadores agregados de progresso das runs.")
    ingestion_queue: dict[str, Any] = Field(default_factory=dict, description="Profundidade, idade e vagas da fila persistida de ingestao.")


class IngestionQueueSourceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo_fonte: str
    ano: int | None


class IngestionQueueItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str
    execucao_id: str
    tipo_fonte: str
    ano: int | None
    arquivo: str
    etapa: str
    status: str
    motivo_espera: str | None
    reservado_em: BrazilianDateTime | None
    iniciado_em: BrazilianDateTime | None
    tentativa: int


class IngestionQueueProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    concluidos: int
    em_execucao: int
    aguardando: int


class IngestionQueueBatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lote_id: str
    posicao: int
    fontes: list[IngestionQueueSourceResponse]
    itens: list[IngestionQueueItemResponse]
    status: str
    solicitado_em: BrazilianDateTime
    motivo_espera: str | None
    progresso: IngestionQueueProgress


class IngestionQueueListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int = Field(description="Quantidade total de lotes ativos ou aguardando operador.")
    pagina: int = Field(description="Pagina atual.")
    tamanho_pagina: int = Field(description="Tamanho da pagina.")
    dados: list[IngestionQueueBatchResponse] = Field(description="Lotes em ordem de chegada, com progresso e motivo de espera.")


class IngestionScopeRequest(BaseModel):
    fonte: str = Field(description="Fonte CVM do escopo, por exemplo `dfp` ou `itr`.")
    ano: int | None = Field(default=None, ge=2003, description="Ano da fonte anual; nulo apenas para cadastro.")


class IngestionDispatchPlanRequest(BaseModel):
    scopes: list[IngestionScopeRequest] = Field(min_length=1, max_length=50)
    strategy: str = Field(default="direct", pattern="^(direct|two_step)$")
    force_reimport: bool = False
    reason: str | None = Field(default=None, max_length=2000)


class IngestionDispatchPlanResponse(BaseModel):
    plan_token: str
    expires_at: BrazilianDateTime
    valid_scopes: list[dict[str, Any]]
    invalid_scopes: list[dict[str, Any]]
    dependencies: list[dict[str, Any]] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    materialization_gate_impact: dict[str, Any] = Field(default_factory=dict)


class IngestionDispatchRequest(IngestionDispatchPlanRequest):
    plan_token: str = Field(min_length=16)


class IngestionDispatchResponse(BaseModel):
    status: str
    lote_id: str | None = None
    work_items: list[dict[str, Any]]
    idempotent_replay: bool = False


class IngestionWorkItemList(BaseModel):
    dados: list[dict[str, Any]]
    paginacao: Paginacao


class IngestionRunResumo(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "6a31c7f8-1c89-4f3d-87db-7e6a8e196999",
                "execucao_sincronizacao_id": "02be26d3-8db8-48a1-bcd0-4737b8157116",
                "tipo_fonte": "dfp",
                "ano": 2025,
                "status": "sucesso_com_alerta",
                "phase": "promote",
                "remote_probe": {
                    "dataset_url": "https://dados.cvm.gov.br/dataset/cia_aberta-doc-dfp",
                    "resource_url": "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/dfp_cia_aberta_2025.zip",
                    "probe_sources": ["ckan", "head"],
                    "resource_etag": "\"abc123\"",
                    "resource_last_modified": "Mon, 09 Jun 2026 08:03:41 GMT",
                    "resource_content_length": "10485760",
                    "package_metadata_modified": "09/06/2026 02:10:00",
                    "decision": "changed",
                    "decision_reason": "metadata_changed:resource_last_modified",
                },
                "change_summary": {
                    "member_added": [],
                    "member_removed": ["dfp_cia_aberta_DVA_ind_2025.csv"],
                    "required_member_missing": [],
                    "optional_member_missing": [],
                    "row_count_changed": [
                        {"member_name": "dfp_cia_aberta_DRE_ind_2025.csv", "before": 12034, "after": 12080}
                    ],
                    "delivery_index_changed": [
                        {
                            "member_name": "dfp_cia_aberta_2025.csv",
                            "before_count": 1200,
                            "after_count": 1204,
                            "added": 4,
                            "removed": 0,
                        }
                    ],
                    "header_changed": [
                        {
                            "member_name": "dfp_cia_aberta_DRE_ind_2025.csv",
                            "before": ["CNPJ_CIA", "DT_REFER", "VERSAO"],
                            "after": ["CNPJ_CIA", "DT_REFER", "VERSAO", "COLUNA_DF"],
                        }
                    ],
                    "schema_changed": [],
                },
                "quality_summary": {
                    "row_status_counts": {"valid": 1200, "invalid": 3},
                    "reason_counts": {"companhia_nao_encontrada": 2, "schema_inesperado": 1},
                    "resolver_methods": {"codigo_cvm_identificador_alta": 1180, "repair_rule": 20},
                    "quarantine_total": 3,
                    "members_total": 14,
                    "members_processados": 13,
                    "members_skipped": 1,
                    "members_reprocessed": 13,
                    "members_reused_from_previous": 1,
                    "members_reused_from_failed_parent": 1,
                    "staged_rows_purged": 1197,
                    "typed_stage_rows_loaded": 1198,
                    "typed_stage_bytes_loaded": 845231,
                    "typed_stage_rows_replaced": 0,
                    "typed_stage_rows_purged": 1198,
                    "typed_stage_copy_loads": 14,
                    "reconciled_deleted": 4,
                },
                "artifact_snapshot": {
                    "resource_url": "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/dfp_cia_aberta_2025.zip",
                    "source_filename": "dfp_cia_aberta_2025.zip",
                    "storage_uri": "/tmp/artifacts/dfp_cia_aberta_2025.zip",
                    "storage_role": "raw_zip",
                    "storage_content_type": "application/zip",
                    "storage_size_bytes": 845231,
                    "content_sha256": "abc123",
                    "probe_decision": "changed",
                    "probe_confidence": "medium",
                    "sha_confirmation_result": "different",
                    "status": "sucesso_com_alerta",
                },
                "member_snapshot_summary": {
                    "total": 14,
                    "by_status": {"processed": 13, "member_skipped": 1},
                    "by_schema_status": {"ok": 13, "reused": 1},
                    "members": [
                        {
                            "member_name": "dfp_cia_aberta_BPA_con_2025.csv",
                            "raw_artifact_uri": "/tmp/artifacts/dfp_cia_aberta_BPA_con_2025.csv",
                            "normalized_artifact_uri": "/tmp/artifacts/normalized/dfp_cia_aberta_BPA_con_2025.csv",
                            "normalized_artifact_format": "typed_csv",
                        }
                    ],
                },
                "delivery_snapshot_summary": {
                    "total": 1204,
                    "by_status": {"captured": 1204},
                    "by_member": {"dfp_cia_aberta_2025.csv": 1204},
                },
                "reconcile_summary": {
                    "rows_reconciled_deleted": 4,
                    "scope": "member_replace",
                    "target_tables": ["demonstracoes_financeiras"],
                },
                "rows_reconciled_deleted": 4,
                "lifecycle_decision": {
                    "remote_probe": "download_required",
                    "artifact_sha": "changed",
                    "members_skipped_by_sha": 1,
                    "members_processed": 13,
                    "members_reused_from_previous": 1,
                    "members_reused_from_failed_parent": 1,
                },
            }
        }
    )

    id: str = Field(description="ID da execucao em `ingestion_runs`.")
    execucao_sincronizacao_id: str | None = Field(
        default=None,
        description=(
            "ID da execucao correlata em `execucoes_sincronizacao`, quando houver."
        ),
    )
    tipo_fonte: str = Field(description='Tipo da fonte processada na run (ex.: "cadastro", "dfp", "itr", "fre").')
    ano: int | None = Field(description="Ano de referencia da run, quando aplicavel.")
    status: str = Field(
        description=(
            "Status consolidado da run. "
            "`em_execucao` indica run ativa; "
            "`aguardando_ingestao` indica espera pela admissao global de member em uma ingestao de ZIP ou inicio manual da fase 2; "
            "`sucesso` indica processamento completo sem alerta de qualidade; "
            "`sucesso_com_alerta` indica ingestao concluida com drift estrutural ou outro alerta operacional; "
            "`falha` indica erro impeditivo; "
            "`sem_alteracao` indica que o recurso CVM foi considerado igual a referencia anterior, seja por probe remoto forte sem download, seja por download seguido de confirmacao de SHA igual; "
            "`skipped` indica encerramento sem processamento adicional para o escopo da run; "
            "`cancelada` indica interrupcao administrativa."
        )
    )
    phase: str = Field(
        description=(
            "Fase atual ou final da run. "
            "`acquire` cobre o preflight remoto (CKAN/HEAD) e, quando necessario, o download do arquivo; "
            "`stage` cobre extracao de members, captura de header, contagem de linhas, hash de members, artifacts normalizados e carregamento do staging operacional; "
            "`promote` cobre normalizacao, resolucao de companhia, deduplicacao e escrita nas tabelas de dominio; "
            "`reconcile` representa a remocao de linhas promovidas que ficaram obsoletas apos um member alterado ser reprocessado; "
            "`complete` indica encerramento da run."
        )
    )
    remote_probe: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Metadados do preflight remoto executado no inicio de `acquire`. "
            "Este objeto descreve quais fontes de metadado foram consultadas (`probe_sources`, por exemplo `ckan` e `head`), "
            "quais valores remotos foram observados (`resource_etag`, `resource_last_modified`, `resource_content_length`, `package_metadata_modified`) "
            "e qual foi a decisao operacional (`decision` e `decision_reason`). "
            "Quando `decision=unchanged`, a run pode terminar sem download. Quando `decision=unknown`, o pipeline prossegue para download e usa o SHA do payload como veredito final."
        ),
    )
    change_summary: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Resumo estruturado de mudancas no formato do pacote ou na forma dos members observados em `stage`. "
            "Inclui diferencas de inventario (`member_added`, `member_removed`), ausencias operacionais (`required_member_missing`, `optional_member_missing`) "
            "e mudancas de estrutura (`header_changed`, `schema_changed`). "
            "Ele nao lista mudancas de negocio linha a linha; essas mudancas aparecem indiretamente em `quality_summary` e nas tabelas promovidas."
        ),
    )
    quality_summary: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Resumo agregado e orientado a progresso. "
            "O frontend deve tratar `quality_summary` como fonte principal para progresso, contagens por status, "
            "motivos de rejeicao, metodos de resolucao, retries, membros processados/skipped, total real de quarentena, "
            "quantidade de staging purgado com sucesso (`staged_rows_purged`), sinais do staging tipado financeiro "
            "(`typed_stage_rows_loaded`, `typed_stage_bytes_loaded`, `typed_stage_rows_replaced`, `typed_stage_rows_purged`, `typed_stage_copy_loads`) "
            "e remocoes aplicadas no reconcile (`reconciled_deleted`). "
            "`members_reused_from_previous` informa quantos members foram reaproveitados sem nova promocao, "
            "e `members_reused_from_failed_parent` destaca o subconjunto desses members cuja ultima execucao anual pai havia terminado em `falha`. "
            "O contrato esperado para consumo de frontend inclui, quando disponivel: "
            "`members_total` (quantidade total de members avaliados no ZIP atual), "
            "`members_processados` (members que entraram no fluxo normal da run atual), "
            "`members_skipped` (members pulados no fechamento desta run, normalmente por igualdade), "
            "`members_reprocessed` (members que realmente voltaram para `stage -> promote -> reconcile`), "
            "`members_reused_from_previous` (members reaproveitados por SHA a partir de resultado anterior) e "
            "`members_reused_from_failed_parent` (subset reaproveitado cuja execucao anual pai anterior falhou). "
            "Para diagnostico de custo do staging tipado financeiro, consumidores podem ler "
            "`typed_stage_rows_loaded` (linhas carregadas no staging tipado), "
            "`typed_stage_bytes_loaded` (bytes lidos dos artifacts normalizados), "
            "`typed_stage_rows_replaced` (linhas antigas removidas antes de recarga do mesmo member), "
            "`typed_stage_rows_purged` (linhas removidas apos promote/reconcile) e "
            "`typed_stage_copy_loads` (quantas cargas usaram o caminho PostgreSQL `COPY`). "
            "Para cards e resumos operacionais, o frontend deve considerar `members_reprocessed` como trabalho efetivamente executado e "
            "`members_reused_from_previous` como trabalho economizado pelo mecanismo de recuperacao. "
            "Este objeto e um resumo operacional por contadores."
        ),
    )
    artifact_snapshot: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Snapshot duravel do artefato remoto considerado pela run. "
            "Resume o recurso CVM avaliado nesta execucao: URL, nome do arquivo, SHA final quando houve download, "
            "metadados remotos observados, ponteiro do artifact local persistido (`storage_uri`, `storage_role`, `storage_content_type`, `storage_size_bytes`), "
            "confianca do probe e status operacional persistido. "
            "Use este campo quando o frontend precisar explicar por que houve skip, download, reuso ou reconcile."
        ),
    )
    member_snapshot_summary: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Resumo duravel do inventario de members avaliados na run. "
            "Explicita quantos members foram processados, reaproveitados por `member_sha256`, marcados com schema invalido ou tratados como obrigatorios/opcionais. "
            "O frontend deve esperar pelo menos `total`, `by_status`, `by_schema_status` e `members`. "
            "Em `by_status`, valores como `processed` e `member_skipped` permitem separar members realmente executados de members apenas reaproveitados. "
            "Em `by_schema_status`, `reused` identifica skip por `member_sha256`; `ok` identifica members que passaram pelo fluxo normal; "
            "outros valores podem sinalizar schema invalido ou warning estrutural. "
            "Quando disponivel, cada item de `members` tambem inclui os ponteiros de artifact bruto e normalizado para rebuild, replay e troubleshooting operacional."
        ),
    )
    delivery_snapshot_summary: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Resumo duravel dos identificadores de entrega/documento extraidos dos members com papel de indice documental. "
            "Serve para diagnosticar novas versoes (`VERSAO`), re-submissoes, variacoes de protocolo, quantidade de documentos capturados por member e drift documental entre artefatos anuais repostos pela CVM."
        ),
    )
    history_references: list[IngestionHistoryReference] = Field(
        default_factory=list,
        description="Manifestos de pacote ou versoes autonomas de membro capturados por esta run, com cobertura comprovada.",
    )
    reconcile_summary: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Resumo operacional do `reconcile` executado apos promocao de members alterados. "
            "Indica escopo, tabelas-alvo e quantidade de linhas promovidas obsoletas removidas do banco local quando deixaram de existir no member CVM corrente."
        ),
    )
    rows_reconciled_deleted: int | None = Field(
        default=None,
        description=(
            "Atalho numérico para o total de linhas removidas no `reconcile` desta run. "
            "Corresponde ao mesmo fenômeno descrito em `reconcile_summary`, mas facilita cards, badges e ordenação no frontend."
        ),
    )
    lifecycle_decision: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Resumo de decisao do lifecycle engine. "
            "Explica em formato compacto se o probe remoto levou a download, se o SHA final confirmou alteracao ou igualdade, "
            "quantos members foram pulados por igualdade e quantos precisaram de `stage -> promote -> reconcile`. "
            "Em reruns de recuperacao, este bloco tambem resume quantos members foram reaproveitados a partir de resultados anteriores e quantos desses reaproveitamentos vieram de uma execucao anual pai que falhou. "
            "Chaves relevantes para frontend: `remote_probe`, `artifact_sha`, `members_skipped_by_sha`, `members_processed`, `members_reused_from_previous` e `members_reused_from_failed_parent`. "
            "Este bloco serve como explicacao compacta da decisao de lifecycle; para inventario detalhado por member, o frontend deve cruzar com `member_snapshot_summary`."
        ),
    )
    state: str | None = Field(
        default=None,
        description="Estado operacional agregado e pronto para consumo por API/CLI/UI: `queued`, `waiting`, `running`, `stale`, `succeeded`, `skipped`, `failed` ou `cancelled`.",
    )
    progress: dict[str, Any] | None = Field(
        default=None,
        description="Contadores agregados de progresso para a run atual, derivados de `quality_summary` e dos snapshots operacionais.",
    )
    liveness: IngestionOperationalLiveness | None = Field(
        default=None,
        description="Snapshot de liveness da fase atual, incluindo heartbeat, lease e classificacao `stale`.",
    )
    blocking: IngestionOperationalBlocking | None = Field(
        default=None,
        description="Motivo agregado pelo qual a run esta parada, aguardando ou marcada como stale.",
    )
    cancellation: IngestionOperationalCancellation | None = Field(
        default=None,
        description="Ultimo pedido de cancelamento persistido para a run, quando houver.",
    )
    last_error: IngestionOperationalError | None = Field(
        default=None,
        description="Erro operacional mais recente conhecido para a run, quando houver.",
    )
    next_action: str | None = Field(
        default=None,
        description=(
            "Proxima acao recomendada para consumidor desacoplado: `wait`, `start_ingestion`, `recover`, `inspect_error`, `inspect_quarantine` ou `none`. "
            "`recover` aparece quando `recovery.eligible=true`, inclusive para um member aguardando retomada apos falha do ZIP pai; em falhas sem fonte reaplicavel a acao e `inspect_error`."
        ),
    )
    recovery: IngestionRecovery = Field(
        description="Elegibilidade, estrategia e motivo da avaliacao de recovery. Clientes devem usar este campo antes de oferecer o comando de recovery."
    )
    failure_acknowledgement: IngestionFailureAcknowledgement | None = Field(
        default=None,
        description="Reconhecimento auditavel da falha atual. Quando presente, `next_action` deixa de ser `inspect_error`.",
    )
    superseded: bool = Field(
        default=False,
        description="Indica se esta run foi superada por uma execucao de sucesso posterior para o mesmo recurso.",
    )
    superseded_by: dict[str, Any] | None = Field(
        default=None,
        description="Metadados da execucao de sucesso posterior que substituiu esta run com sucesso.",
    )
    links: dict[str, str] | None = Field(
        default=None,
        description="Links relativos para drill-down desta run, incluindo detalhe, fases, replay e quarentena correlata.",
    )


class IngestionCleanupSupersededResposta(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "sucesso",
                "total_superseded_cleaned": 9,
                "cleaned_runs": [
                    {
                        "run_id": "0bf4663e-eb8f-42f3-b46a-e9ba966d6861",
                        "arquivo": "itr_cia_aberta_DRE_ind_2023.csv",
                        "superseded_by_run_id": "7a28fcb3-6df0-4014-a18d-214e1885d6f9",
                        "superseded_by_status": "sucesso",
                    }
                ],
            }
        }
    )

    status: str = Field(description="Status consolidado da operacao de limpeza.")
    total_superseded_cleaned: int = Field(description="Quantidade de runs superadas que foram limpas e reconhecidas.")
    cleaned_runs: list[dict[str, Any]] = Field(description="Lista com detalhes das runs limpas e de suas substitutas.")


class ListaIngestionRuns(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"example": {"dados": [], "paginacao": {"pagina": 1, "tamanho_pagina": 100, "total": 0}}}
    )

    dados: list[IngestionRunResumo] = Field(description="Lista paginada de runs.")
    paginacao: Paginacao = Field(description="Metadados de paginacao da listagem.")


class QuarantineItemResposta(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "0ebc5c67-25a4-4e0c-ab25-66eaf4af4ced",
                "ingestion_run_id": "6a31c7f8-1c89-4f3d-87db-7e6a8e196999",
                "ingestion_row_id": "9b3a4f45-b7ab-4de6-a93d-95f85913df71",
                "arquivo_origem": "itr_cia_aberta_2021.csv",
                "ano_origem": 2021,
                "linha_origem": 1692,
                "row_kind": "itr_documento",
                "status": "pendente",
                "motivo_codigo": "companhia_nao_encontrada",
                "severidade": "error",
                "reparavel": True,
                "tentativas_reprocessamento": 1,
                "diagnostico": {
                    "codigo_cvm": 3,
                    "denominacao_companhia": "EMPRESA FINANCEIRA",
                    "resolution_method": "none",
                },
            }
        }
    )

    id: str = Field(description="ID do item da fila de reparo.")
    ingestion_run_id: str | None = Field(default=None, description="ID da run que gerou o item.")
    ingestion_row_id: str = Field(
        description=(
            "ID da linha staged relacionada ao erro. "
            "Itens de quarentena continuam ancorados em linhas staged de excecao; "
            "linhas bem-sucedidas podem ser removidas do staging ao final do processamento."
        )
    )
    arquivo_origem: str = Field(description="Arquivo de origem da linha rejeitada.")
    ano_origem: int | None = Field(description="Ano do arquivo de origem, quando aplicavel.")
    linha_origem: int | None = Field(description="Numero da linha no arquivo de origem, quando disponivel.")
    row_kind: str = Field(description="Tipo interno da linha staged, por exemplo `dfp_documento` ou `fre_documento`.")
    status: str = Field(
        description="Estado atual da fila de reparo: `pendente`, `resolvido_auto`, `resolvido_manual` ou `ignorado`."
    )
    motivo_codigo: str = Field(description="Codigo estavel do motivo da quarentena, adequado para filtros de frontend.")
    severidade: str = Field(description="Severidade operacional do item, por exemplo `error` ou `warning`.")
    reparavel: bool = Field(description="Indica se o item e elegivel para replay automatico ou assistido.")
    tentativas_reprocessamento: int = Field(description="Numero acumulado de tentativas de replay.")
    diagnostico: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Diagnostico estruturado para UI e suporte operacional. "
            "Falhas de schema em nivel de membro deixam de gerar um item por linha; "
            "este payload deve ser interpretado como diagnostico de excecoes reais."
        ),
    )


class ListaQuarantineItems(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"example": {"dados": [], "paginacao": {"pagina": 1, "tamanho_pagina": 100, "total": 0}}}
    )

    dados: list[QuarantineItemResposta] = Field(description="Lista paginada de itens da quarentena.")
    paginacao: Paginacao = Field(description="Metadados de paginacao da listagem.")


class ErroQuantidade(BaseModel):
    motivo_codigo: str = Field(description="Código estável do motivo de rejeição / tipo de erro (ex: companhia_nao_encontrada).")
    quantidade: int = Field(description="Quantidade total de ocorrências deste erro na quarentena.")


class ArquivoQuantidade(BaseModel):
    arquivo_origem: str = Field(description="Nome físico do arquivo de origem que causou a falha (ex: itr_cia_aberta_2021.csv).")
    quantidade: int = Field(description="Quantidade total de erros registrados originários deste arquivo.")


class ArquivoErroQuantidade(BaseModel):
    arquivo_origem: str = Field(description="Nome do arquivo de origem.")
    motivo_codigo: str = Field(description="Código estável do motivo de rejeição / tipo de erro.")
    quantidade: int = Field(description="Quantidade de ocorrências deste erro específico dentro deste arquivo.")


class QuarentenaResumoResposta(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "total": 3,
                "total_pendentes": 2,
                "total_resolvidos": 1,
                "total_historico": 3,
                "por_status": {
                    "pendente": 2,
                    "resolvido_auto": 1
                },
                "por_erro": [
                    {"motivo_codigo": "companhia_nao_encontrada", "quantidade": 2},
                    {"motivo_codigo": "schema_inesperado", "quantidade": 1}
                ],
                "por_arquivo": [
                    {"arquivo_origem": "itr_cia_aberta_2021.csv", "quantidade": 2},
                    {"arquivo_origem": "dfp_cia_aberta_2022.csv", "quantidade": 1}
                ],
                "por_arquivo_e_erro": [
                    {"arquivo_origem": "itr_cia_aberta_2021.csv", "motivo_codigo": "companhia_nao_encontrada", "quantidade": 2},
                    {"arquivo_origem": "dfp_cia_aberta_2022.csv", "motivo_codigo": "schema_inesperado", "quantidade": 1}
                ]
            }
        }
    )

    total: int = Field(description="Contagem global absoluta de registros atualmente na quarentena sob os filtros informados.")
    por_status: dict[str, int] = Field(description="Distribuição quantitativa de registros mapeados por status operacional (ex: pendente, resolvido_auto, resolvido_manual, ignorado).")
    por_erro: list[ErroQuantidade] = Field(description="Ranking de erros ordenado decrescentemente pela quantidade de registros afetados por cada tipo de falha.")
    por_arquivo: list[ArquivoQuantidade] = Field(description="Ranking de arquivos fonte ordenado decrescentemente pela quantidade de erros neles contidos.")
    por_arquivo_e_erro: list[ArquivoErroQuantidade] = Field(description="Detalhamento cruzado da quantidade de erros agrupados simultaneamente por arquivo e tipo de erro.")
    total_pendentes: int = Field(default=0, description="Total de itens pendentes.")
    total_resolvidos: int = Field(default=0, description="Total de itens resolvidos (auto ou manual).")
    total_historico: int = Field(default=0, description="Total histórico de itens que passaram pela quarentena.")



class ReplayQuarantineRequisicao(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"reason_code": "companhia_nao_encontrada"},
                {"reason_code": "chave_natural_duplicada_no_arquivo", "arquivo_origem": "cad_cia_aberta.csv"},
                {"arquivo_origem": "itr_cia_aberta_2021.csv", "ano": 2021},
            ]
        }
    )

    reason_code: str | None = Field(
        default=None,
        description=(
            "Filtra replay por motivo estavel de quarentena. "
            "Quando omitido, considera todos os itens pendentes. "
            "O replay de quarentena atua apenas sobre excecoes reais, nao sobre todas as linhas bem-sucedidas."
        ),
    )
    arquivo_origem: str | None = Field(
        default=None,
        description="Restringe o replay a um arquivo de origem especifico, por exemplo `itr_cia_aberta_2021.csv`.",
    )
    ano: int | None = Field(
        default=None,
        description=(
            "Restringe o replay a um ano de origem especifico. Normalmente "
            "usado junto com `arquivo_origem` ou `reason_code`."
        ),
    )


class ReplayResposta(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "sucesso",
                "detalhe": {
                    "status": "sucesso",
                    "total": 2,
                    "items": [
                        {"status": "promovido", "row_id": "9b3a4f45-b7ab-4de6-a93d-95f85913df71"},
                        {"status": "inalterado", "row_id": "46f3fc80-4a66-46cb-a0ef-382526dc6289"},
                    ],
                },
            }
        }
    )

    status: str = Field(
        description=(
            "Status da chamada administrativa. Replays de execucao aceitos entram como `agendada`; "
            "reaplicacoes sincrona de staging e operacoes de rebuild concluem como `sucesso`."
        )
    )
    lote_id: str | None = Field(default=None, description="Identificador do lote de admissao criado para o replay.")
    detalhe: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Payload operacional devolvido pelo servico de replay ou rebuild. "
            "Para runs ou membros completos, o replay pode reconstruir o processamento a partir do payload bruto retido do membro; "
            "para quarentena, o retorno resume apenas os itens excepcionais reprocessados. "
            "A fonte de verdade para replay e o artefato retido do member ou da run, com nova execucao das fases operacionais aplicaveis."
        ),
    )


class FonteDatasetResumoResposta(BaseModel):
    dataset: str = Field(description="Chave canônica do dataset dentro da fonte.")
    descricao: str = Field(description="Descrição resumida do dataset.")
    member_name_template: str = Field(description="Template do nome do member CSV.")
    row_kind: str | None = Field(description="Tipo interno de linha staged, quando houver.")
    destino_promovido: str | None = Field(description="Tabela ou entidade promovida, quando houver.")
    obrigatorio: bool = Field(description="Indica se o dataset é obrigatório no pacote da fonte.")
    status_suporte: str = Field(description="Status de suporte do dataset na aplicação.")
    normalizador: str | None = Field(description="Função normalizadora responsável pelo dataset.")
    chaves_relacao: list[str] = Field(description="Campos-base usados para relacionamento e resolução.")
    observacoes: str | None = Field(default=None, description="Observações operacionais relevantes.")


class FonteResumoResposta(BaseModel):
    fonte: str = Field(description="Chave canônica da família de fonte.")
    familia: str = Field(description="Família lógica da fonte CVM.")
    descricao: str = Field(description="Descrição funcional da fonte.")
    tipo_distribuicao: str = Field(description="Forma de distribuição: `csv_unico` ou `zip_anual`.")
    status_suporte: str = Field(description="Status de suporte da fonte.")
    dependencias: list[str] = Field(description="Fontes que precisam existir antes desta.")
    primeiro_ano: int | None = Field(description="Primeiro ano suportado, quando aplicável.")
    ultimo_ano: int | None = Field(description="Último ano suportado, quando aplicável.")
    total_datasets: int = Field(description="Quantidade total de datasets registrados para a fonte.")
    datasets_obrigatorios: int = Field(description="Quantidade de datasets obrigatórios.")
    datasets_opcionais: int = Field(description="Quantidade de datasets opcionais.")


class ListaFontesResposta(BaseModel):
    dados: list[FonteResumoResposta] = Field(description="Lista ordenada das fontes registradas.")


class FonteDetalheResposta(FonteResumoResposta):
    obrigatorio: bool = Field(description="Indica se a fonte é obrigatória para o fluxo do domínio.")
    dataset_path_template: str = Field(description="Template do path do dataset remoto na CVM.")
    arquivo_principal_template: str = Field(description="Template do arquivo principal esperado para a fonte.")
    datasets: list[FonteDatasetResumoResposta] = Field(description="Datasets registrados para a fonte.")


class AuditoriaFonteDatasetResposta(BaseModel):
    dataset: str = Field(description="Nome interno do dataset auditado.")
    membro_esperado: str = Field(description="Nome de arquivo esperado no CVM.")
    encontrado: bool = Field(description="Indica se o membro esperado foi encontrado.")
    row_kind: str | None = Field(description="Row kind registrado para o dataset.")
    destino_promovido: str | None = Field(description="Destino promovido no pipeline interno.")
    obrigatorio: bool = Field(description="Indica se o dataset é obrigatório.")
    status_suporte: str = Field(description="Status de suporte do dataset no registry.")
    normalizador: str | None = Field(description="Normalizador associado ao dataset.")
    chaves_relacao: list[str] = Field(description="Chaves relacionais do dataset.")
    observacoes: str | None = Field(description="Observacoes operacionais do dataset.")


class AuditoriaFonteResposta(BaseModel):
    fonte: str = Field(description="Chave canônica da fonte auditada.")
    familia: str = Field(description="Familia CVM da fonte.")
    descricao: str = Field(description="Descricao resumida da fonte.")
    status_suporte: str = Field(description="Status de suporte da fonte no registry.")
    artifact_type: str = Field(description="Semantica do artefato remoto da fonte, por exemplo `annual_zip_replacement` ou `current_snapshot`.")
    update_cadence: str = Field(description="Cadencia operacional esperada de atualizacao da fonte.")
    remote_probe_strategy: str = Field(description="Estrategia de probe remoto usada antes do download, por exemplo `ckan_head_sha`.")
    version_semantics: str = Field(description="Semantica de versao retida pela fonte; para DFP/ITR/FRE/FCA o sistema preserva todas as `VERSAO` publicadas.")
    reconcile_policy: str = Field(description="Politica de reconcile aplicada quando um member alterado e promovido novamente.")
    ano: int | None = Field(description="Ano de referência da auditoria, quando aplicável.")
    url: str = Field(description="URL auditada no CVM.")
    arquivo_principal: str = Field(description="Arquivo principal esperado na fonte.")
    acessivel: bool = Field(description="Indica se o arquivo principal respondeu com sucesso.")
    sha256: str | None = Field(description="Hash SHA-256 do payload baixado, quando disponível.")
    tamanho_bytes: int | None = Field(description="Tamanho do payload em bytes, quando disponível.")
    datasets_esperados: int = Field(description="Quantidade de datasets esperados no registry.")
    datasets_encontrados: int = Field(description="Quantidade de datasets encontrados no payload.")
    datasets_faltantes: int = Field(description="Quantidade de datasets ausentes no payload.")
    drift_summary: dict[str, Any] = Field(
        description=(
            "Resumo de drift estrutural detectado na auditoria remota. "
            "Usa a mesma semantica conceitual do sync produtivo para distinguir membros obrigatorios faltantes, membros opcionais faltantes e outras variacoes estruturais relevantes."
        )
    )
    datasets: list[AuditoriaFonteDatasetResposta] = Field(description="Detalhe dos datasets comparados.")
    observacoes: str | None = Field(
        description=(
            "Observacoes operacionais da auditoria. "
            "A auditoria compara a forma remota atual da fonte CVM com o `source_registry` interno usando as mesmas regras conceituais aplicadas no sync normal: "
            "presenca de members obrigatorios/opcionais, nomes esperados e aderencia estrutural de datasets."
        )
    )


class AuditoriaFontesRequisicao(BaseModel):
    ano: int | None = Field(default=None, description="Ano de referência para fontes anuais.")
    fontes: list[str] | None = Field(
        default=None, description="Lista de fontes a auditar; quando omitida, usa fontes implementadas."
    )


class AuditoriaFontesResposta(BaseModel):
    ano: int | None = Field(description="Ano de referência da auditoria.")
    fontes: list[AuditoriaFonteResposta] = Field(description="Lista de resultados por fonte.")
    total_fontes: int = Field(description="Total de fontes auditadas.")
    total_fontes_acessiveis: int = Field(description="Total de fontes com download bem-sucedido.")
    total_datasets_faltantes: int = Field(description="Total de datasets faltantes no conjunto auditado.")
    novidades: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Resumo consultivo da pagina oficial `Novidades` da CVM. "
            "Nao substitui validacao do payload real, mas ajuda operadores a entender alteracoes estruturais, inclusoes, remocoes e recargas historicas anunciadas oficialmente."
        ),
    )


class ListaAuditoriasFontesResposta(BaseModel):
    dados: list[AuditoriaFontesResposta] = Field(description="Lista de auditorias executadas em memória.")


class IngestionMemberSnapshotItem(BaseModel):
    id: str = Field(description="ID do snapshot do member.")
    artifact_snapshot_id: str | None = Field(default=None, description="ID do artifact snapshot pai associado.")
    ingestion_run_id: str | None = Field(default=None, description="ID da run associada ao snapshot pai.")
    member_sha256: str = Field(description="Hash SHA-256 do payload do member observado.")
    member_size_bytes: int | None = Field(default=None, description="Tamanho em bytes do member.")
    row_count: int = Field(default=0, description="Quantidade de linhas do member.")
    schema_status: str | None = Field(default=None, description="Status de validacao do schema.")
    schema_message: str | None = Field(default=None, description="Mensagem de validacao do schema.")
    lifecycle_status: str | None = Field(default=None, description="Status de lifecycle do member (ex: processed, member_skipped).")
    raw_artifact_uri: str | None = Field(default=None, description="URI local do artifact bruto.")
    normalized_artifact_uri: str | None = Field(default=None, description="URI local do artifact normalizado.")
    created_at: BrazilianDateTime = Field(description="Data e hora de registro do snapshot.")


class IngestionMemberUpdateItem(BaseModel):
    id: str = Field(description="ID do registro de membro da atualizacao pendente.")
    pending_update_id: str = Field(description="ID da atualizacao pendente pai.")
    status: str = Field(description="Status da analise do membro na atualizacao.")
    change_category: str = Field(description="Categoria de mudanca detectada (new_member, modified, unchanged, removed).")
    previous_member_sha256: str | None = Field(default=None, description="SHA-256 da versao anterior.")
    current_member_sha256: str | None = Field(default=None, description="SHA-256 da versao atual detectada.")
    previous_row_count: int | None = Field(default=None, description="Total de linhas da versao anterior.")
    current_row_count: int | None = Field(default=None, description="Total de linhas da versao atual.")
    detected_at: BrazilianDateTime | None = Field(default=None, description="Momento da deteccao da atualizacao.")


class IngestionMemberExecutionTimelineItem(BaseModel):
    id: str = Field(description="ID da execucao de sincronizacao do member.")
    parent_execucao_id: str | None = Field(default=None, description="ID da execucao pai (ZIP).")
    parent_arquivo: str | None = Field(default=None, description="Nome do arquivo ZIP pai.")
    status: str = Field(description="Status persistido da execucao do member.")
    tipo_execucao: str | None = Field(default=None, description="Tipo da execucao (ex: arquivo_membro).")
    hash_arquivo: str | None = Field(default=None, description="Hash SHA-256 do arquivo processado.")
    iniciada_em: BrazilianDateTime = Field(description="Data e hora de inicio da execucao.")
    finalizada_em: BrazilianDateTime | None = Field(default=None, description="Data e hora de finalizacao da execucao.")
    total_linhas_lidas: int = Field(default=0, description="Total de linhas lidas.")
    total_inseridos: int = Field(default=0, description="Total de linhas que criaram registros novos.")
    total_atualizados: int = Field(default=0, description="Total de linhas que atualizaram registros existentes.")
    total_inalterados: int = Field(default=0, description="Total de linhas inalteradas.")
    total_rejeitados: int = Field(default=0, description="Total de linhas rejeitadas para quarentena.")
    mensagem_erro: str | None = Field(default=None, description="Mensagem de erro caso a execucao tenha falhado.")
    run_id: str | None = Field(default=None, description="ID da run tecnica associada.")
    run_status: str | None = Field(default=None, description="Status da run tecnica.")
    run_phase: str | None = Field(default=None, description="Fase da run tecnica.")
    run_state: str | None = Field(default=None, description="Estado operacional sintetico da run.")
    next_action: str | None = Field(default=None, description="Proxima acao recomendada para o operador.")
    quality_summary: dict[str, Any] | None = Field(default=None, description="Resumo de qualidade da run.")
    phases: list[IngestionRunPhaseExecutionResumo] = Field(default_factory=list, description="Timeline das fases operacionais executadas.")


class IngestionMemberQuarantineSummary(BaseModel):
    total: int = Field(default=0, description="Total de itens de quarentena gerados por este arquivo.")
    total_pendentes: int = Field(default=0, description="Total de itens de quarentena atualmente pendentes.")
    total_resolvidos: int = Field(default=0, description="Total de itens de quarentena resolvidos.")
    por_status: dict[str, int] = Field(default_factory=dict, description="Distribuicao quantitativa por status.")
    por_motivo: dict[str, int] = Field(default_factory=dict, description="Distribuicao quantitativa por motivo de erro.")
    recent_items: list[QuarantineItemResposta] = Field(default_factory=list, description="Amostra dos itens de quarentena mais recentes.")


class IngestionMemberTimelineResposta(BaseModel):
    member_id: str | None = Field(default=None, description="Identificador estavel e delimitado do member no pacote pai.")
    parent_file_id: str | None = Field(default=None, description="Identificador estavel do arquivo principal pai.")
    member_name: str = Field(description="Nome canonico do arquivo member (ex: fre_cia_aberta_auditor_responsavel_2021.csv).")
    tipo_fonte: str | None = Field(default=None, description="Tipo da fonte CVM associada (ex: fre, itr, dfp, fca).")
    ano: int | None = Field(default=None, description="Ano de referencia do arquivo member.")
    dataset: FonteDatasetResumoResposta | None = Field(default=None, description="Metadados do dataset no catalogo de fontes.")
    total_execucoes: int = Field(default=0, description="Total de execucoes registradas para este member.")
    total_alteracoes_campo: int = Field(default=0, description="Total de alteracoes de campos de negocio registradas no dominio a partir deste member.")
    execucoes: list[IngestionMemberExecutionTimelineItem] = Field(default_factory=list, description="Linha do tempo de execucoes deste member, ordenadas por data de inicio decrescente.")
    snapshots: list[IngestionMemberSnapshotItem] = Field(default_factory=list, description="Historico de snapshots e versoes do arquivo observadas nos pacotes baixados.")
    history_references: list[IngestionHistoryReference] = Field(
        default_factory=list,
        description="Versoes historicas de dados deste membro, com links e cobertura comprovada.",
    )
    updates: list[IngestionMemberUpdateItem] = Field(default_factory=list, description="Historico de deteccao de atualizacoes e drifts CVM para este member.")
    quarentena: IngestionMemberQuarantineSummary = Field(default_factory=IngestionMemberQuarantineSummary, description="Resumo consolidado e itens recentes em quarentena originarios deste member.")


class IngestionActionTarget(BaseModel):
    target_type: str = Field(description="Tipo de alvo da acao (file, member, run, execution).")
    target_id: str = Field(description="Identificador estavel ou UUID do alvo.")
    target_name: str | None = Field(default=None, description="Nome legivel do alvo.")


class IngestionAllowedAction(BaseModel):
    action: str = Field(description="Identificador da acao permitida (replay, recover, start_ingestion, acknowledge_failure).")
    target: IngestionActionTarget = Field(description="Alvo exato desta acao operacional.")
    endpoint: str = Field(description="Endpoint da API para acionar a acao.")
    method: str = Field(description="Metodo HTTP esperado.")
    description: str = Field(description="Descricao da acao e seu impacto operacional.")
    requires_operator: bool = Field(default=True, description="Indica se a acao requer intervencao manual de um operador.")


class IngestionVersionSummary(BaseModel):
    sha256: str | None = Field(default=None, description="Hash SHA-256 do arquivo nesta versao.")
    detected_at: BrazilianDateTime | None = Field(default=None, description="Momento da primeira deteccao desta versao.")
    processed_at: BrazilianDateTime | None = Field(default=None, description="Momento da conclusao do processamento desta versao.")
    status: str = Field(description="Status do processamento desta versao (sucesso, falha, em_execucao, apenas_detectada, etc.).")
    integridade: str = Field(description="Grau de integridade desta versao (completo, completo_com_ressalvas, parcial, nao_aplicado, evidencia_insuficiente).")
    role: str = Field(description="Papel desta versao no ciclo de vida (em_uso, alvo, apenas_detectada, historica).")
    total_linhas: int | None = Field(default=None, description="Total de linhas contidas nesta versao.")
    storage_uri: str | None = Field(default=None, description="URI ou caminho de armazenamento local do arquivo.")


class IngestionIntegrityDetail(BaseModel):
    status: str = Field(description="Status geral de integridade: completo, completo_com_ressalvas, parcial, nao_aplicado, evidencia_insuficiente.")
    motivos: list[str] = Field(default_factory=list, description="Lista explicativa dos motivos determinantes da integridade.")
    membros_obrigatorios_esperados: int = Field(default=0, description="Total de membros obrigatorios esperados pelo catalogo para a fonte.")
    membros_obrigatorios_presentes: int = Field(default=0, description="Total de membros obrigatorios identificados no pacote.")
    membros_processados: int = Field(default=0, description="Total de membros com promocao concluida com sucesso ou reuso comprovado.")
    membros_faltantes: list[str] = Field(default_factory=list, description="Lista de nomes de membros obrigatorios que nao foram encontrados.")
    membros_com_falha: list[str] = Field(default_factory=list, description="Lista de nomes de membros que falharam durante a ingestao.")
    quarentena_total: int = Field(default=0, description="Total de itens de quarentena gerados por este arquivo.")
    quarentena_pendente: int = Field(default=0, description="Total de itens de quarentena com resolucao pendente.")
    evidence_refs: list[str] = Field(default_factory=list, description="Referencias de auditoria e evidencias de escrita canonica confirmada.")


class IngestionFailureDetail(BaseModel):
    target_type: str = Field(description="Alvo da falha: file ou member.")
    target_id: str = Field(description="ID estavel do arquivo ou membro afetado.")
    target_name: str = Field(description="Nome do arquivo ou membro onde ocorreu a falha.")
    etapa: str | None = Field(default=None, description="Etapa ou fase da pipeline onde ocorreu a falha (download, stage, promote, etc.).")
    codigo_erro: str | None = Field(default=None, description="Codigo curto ou tipo da excecao.")
    mensagem_erro: str | None = Field(default=None, description="Mensagem de erro registrada.")
    resolucao: str = Field(description="Estado de resolucao da falha: aberta, em_nova_tentativa, restaurada_com_evidencia, versao_substituida, encerrada_sem_restauracao.")
    reparavel: bool = Field(default=False, description="Indica se a falha admite replay ou recuperacao deterministica.")
    attempt_number: int | None = Field(default=None, description="Numero da tentativa onde a falha foi observada.")
    acknowledged_at: BrazilianDateTime | None = Field(default=None, description="Momento em que a falha foi reconhecida operacionalmente, se houver.")
    acknowledged_by: str | None = Field(default=None, description="Operador ou processo que reconheceu a falha.")


class IngestionAttemptSummary(BaseModel):
    attempt_id: str = Field(description="Identificador da tentativa (ID da run, execucao ou registro de tentativa).")
    attempt_number: int = Field(default=1, description="Numero sequencial da tentativa.")
    correlacao: str = Field(description="Tipo de correlacao comprovada: original, retry, replay, recovery, desconhecida.")
    origem_tentativa_id: str | None = Field(default=None, description="ID da tentativa anterior correlacionada, se comprovada.")
    run_id: str | None = Field(default=None, description="ID da run tecnica associada.")
    execucao_id: str | None = Field(default=None, description="ID da execucao administrativa associada.")
    status: str = Field(description="Status registrado para esta tentativa.")
    phase: str | None = Field(default=None, description="Fase final atingida.")
    iniciada_em: BrazilianDateTime = Field(description="Data e hora de inicio da tentativa.")
    finalizada_em: BrazilianDateTime | None = Field(default=None, description="Data e hora de termino da tentativa.")
    mensagem_erro: str | None = Field(default=None, description="Mensagem de erro registrada nesta tentativa.")
    etapas: list[IngestionRunPhaseExecutionResumo] = Field(default_factory=list, description="Linha do tempo das etapas/fases executadas.")


class IngestionLogicalMemberSummary(BaseModel):
    member_id: str = Field(description="Identificador estavel do membro (ex: dfp:2022:dfp_cia_aberta_2022.zip:dfp_cia_aberta_BPA_con_2022.csv).")
    parent_file_id: str = Field(description="Identificador estavel do arquivo principal pai.")
    member_name: str = Field(description="Nome canonico do arquivo membro.")
    tipo_fonte: str | None = Field(default=None, description="Tipo da fonte CVM associada (ex: fre, itr, dfp, fca).")
    ano: int | None = Field(default=None, description="Ano de referencia do arquivo membro.")
    dataset_key: str | None = Field(default=None, description="Chave do dataset correspondente no catalogo de fontes.")
    descricao: str | None = Field(default=None, description="Descricao legivel do membro.")
    obrigatorio: bool = Field(default=False, description="Indica se o membro e obrigatorio segundo o catalogo da fonte.")
    status: str = Field(description="Status operacional atual do membro (sucesso, falha, aguardando_parent_window, aguardando_ingestao, skipped).")
    integridade: str = Field(description="Integridade calculada para este membro: completo, parcial, nao_aplicado, etc.")
    sha256: str | None = Field(default=None, description="Hash SHA-256 do conteudo do membro.")
    total_linhas: int | None = Field(default=None, description="Total de linhas observadas.")
    quarentena_total: int = Field(default=0, description="Total de itens de quarentena gerados por este membro.")
    next_action: str | None = Field(default=None, description="Proxima acao recomendada para o membro.")
    resolucao_falha: str | None = Field(default=None, description="Resolucao da falha caso haja historico de erro.")
    falha: IngestionFailureDetail | None = Field(default=None, description="Detalhes da falha atual ou historica do membro.")
    history_references: list[IngestionHistoryReference] = Field(
        default_factory=list,
        description="Versoes historicas de dados deste membro, com links e cobertura comprovada.",
    )


class IngestionLogicalMemberListResponse(BaseModel):
    total_membros: int = Field(description="Total de arquivos membro distintos correspondentes aos filtros.")
    pagina: int = Field(description="Numero da pagina atual.")
    tamanho_pagina: int = Field(description="Quantidade de itens por pagina.")
    total_paginas: int = Field(description="Total de paginas disponiveis.")
    filtros_aplicados: dict[str, Any] = Field(default_factory=dict, description="Filtros server-side aplicados na consulta.")
    dados: list[IngestionLogicalMemberSummary] = Field(description="Lista paginada de arquivos membro.")


class IngestionLogicalFileSummary(BaseModel):
    file_id: str = Field(description="Identificador estavel do arquivo logico (ex: dfp:2022:dfp_cia_aberta_2022.zip ou cadastro:cad_cia_aberta.csv).")
    tipo_fonte: str = Field(description="Tipo da fonte CVM associada (dfp, itr, fre, cadastro, etc.).")
    ano: int | None = Field(default=None, description="Ano de referencia do arquivo (nulo para arquivos simples como cadastro).")
    arquivo_principal: str = Field(description="Nome canonico do arquivo principal ou pacote.")
    is_container: bool = Field(description="Verdadeiro se o arquivo e um pacote (ZIP) contendo membros; falso para arquivo simples.")
    atividade_atual: str = Field(description="Atividade operacional atual: idle, na_fila, em_processamento, aguardando_ingestao, aguardando_parent_window ou bloqueada.")
    integridade_em_uso: str = Field(description="Integridade da versao efetivamente em uso: completo, completo_com_ressalvas, parcial, nao_aplicado, evidencia_insuficiente.")
    resultado_alvo: str | None = Field(default=None, description="Resultado da versao alvo da ingestao mais recente: sucesso, falha, skipped, etc.")
    versao_em_uso: IngestionVersionSummary | None = Field(default=None, description="Versao de dados efetivamente em uso no banco.")
    versao_alvo: IngestionVersionSummary | None = Field(default=None, description="Versao alvo da ultima ou atual operacao de ingestao.")
    etapa_relevante: str | None = Field(default=None, description="Etapa ou fase mais relevante da execucao atual ou recente.")
    progresso_porcentagem: float | None = Field(default=None, description="Progresso percentual da etapa ativa (0.0 a 100.0).")
    falha_relevante: IngestionFailureDetail | None = Field(default=None, description="Falha mais relevante aberta ou recente associada ao arquivo.")
    next_action: str | None = Field(default=None, description="Proxima acao recomendada para o operador.")
    requires_operator: bool = Field(default=False, description="Verdadeiro se ha necessidade de acao manual do operador.")
    total_membros: int = Field(default=0, description="Total de membros descobertos ou configurados para o arquivo.")
    membros_com_falha: int = Field(default=0, description="Quantidade de membros com falha ativa.")
    ultima_atividade_em: BrazilianDateTime | None = Field(default=None, description="Timestamp da ultima atividade registrada.")
    concluido_em: BrazilianDateTime | None = Field(default=None, description="Timestamp de conclusao da versao em uso ou ultima tentativa.")
    history_references: list[IngestionHistoryReference] = Field(
        default_factory=list,
        description="Manifestos historicos publicados para este arquivo, com links e cobertura comprovada.",
    )


class IngestionLogicalFileDetalhe(IngestionLogicalFileSummary):
    integridade_detalhe: IngestionIntegrityDetail = Field(description="Auditoria detalhada da integridade do arquivo e seus membros.")
    membros: list[IngestionLogicalMemberSummary] = Field(default_factory=list, description="Lista de membros do pacote com seus estados e falhas.")
    versoes: list[IngestionVersionSummary] = Field(default_factory=list, description="Historico de versoes detectadas e processadas para este arquivo.")
    tentativas: list[IngestionAttemptSummary] = Field(default_factory=list, description="Historico de tentativas de ingestao e etapas executadas.")
    allowed_actions: list[IngestionAllowedAction] = Field(default_factory=list, description="Lista de acoes permitidas com seus alvos exatos.")


class IngestionLogicalFileListResponse(BaseModel):
    total_arquivos: int = Field(description="Total nao truncado de arquivos logicos distintos correspondentes aos filtros.")
    pagina: int = Field(description="Numero da pagina atual.")
    tamanho_pagina: int = Field(description="Quantidade de itens por pagina.")
    total_paginas: int = Field(description="Total de paginas disponiveis.")
    filtros_aplicados: dict[str, Any] = Field(default_factory=dict, description="Filtros server-side aplicados na consulta.")
    dados: list[IngestionLogicalFileSummary] = Field(description="Lista paginada de arquivos logicos.")
