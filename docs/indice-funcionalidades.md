# Índice de funcionalidades

Status de implementação das capacidades do Tucano CVM. Cada item descreve uma funcionalidade e seu estado atual no backend.

- `[x]` implementado completamente
- `[-]` parcialmente implementado
- `[ ]` não implementado

## Produto e fundamentos

- [x] Serviço REST para ingestão, normalização e consulta de dados públicos da CVM sobre companhias abertas
- [x] Normalização de datas, valores monetários, escalas, textos e campos ausentes
- [x] Rastreabilidade por arquivo de origem, ano, linha, hash, versão documental e execução de ingestão
- [x] Separação entre `sincronizado_em` (registro reencontrado na fonte) e `alterado_em` (mudança real de negócio)
- [x] Semântica monetária com valor absoluto e valor reportado, além de serialização decimal canônica
- [x] Paginação uniforme, ordenação e filtros padronizados por companhia, período, ano e versão
- [x] Contrato OpenAPI detalhado com Swagger e Redoc
- [x] Documentação funcional e de API no Docusaurus
- [x] Changelog de contrato para consumidores frontend
- [x] Autenticação por login, token bearer temporário e token de sistema
- [-] Controle de acesso por papéis (apenas flags `is_admin` e `pode_operar_materializacao`, sem RBAC granular)
- [ ] Autenticação com 2FA
- [ ] Autenticação OIDC

## Companhias e cadastro

- [x] Cadastro consolidado de companhias abertas com situação regulatória, setor, responsáveis, auditor e contato
- [x] Consulta de companhia por CNPJ e por código CVM
- [x] Filtros por nome, CNPJ, código CVM, situação, categoria de registro e tipo de emissor
- [x] Endpoint mestre com visão agregada da companhia em todos os domínios documentais
- [x] Referência de ISINs de ações por CNPJ, com importação a partir dos arquivos de emissores e numeração
- [x] Vínculo de códigos ISIN às companhias após a sincronização do cadastro
- [x] Catálogo interno de fontes e datasets em `/fontes`
- [x] Exportação em lote por streaming nos formatos JSON e CSV

## Dados financeiros

- [x] Documentos DFP e ITR com versão, data de referência, recebimento e link
- [x] Demonstrações financeiras por tipo (BPA, BPP, DRE, DFC e demais), escopo e período
- [x] Composição de capital DFP e ITR
- [x] Pareceres e declarações vinculados a DFP e ITR
- [x] Consultas anuais e trimestrais com filtros por documento, versão, período e escopo
- [x] Suporte a contas contábeis fixas e não fixas
- [x] Cálculo de indicadores por ação (LPA básico, LPA diluído e VPA) com proveniência

## Formulário de Referência (FRE)

- [x] Documentos FRE com versão e proveniência
- [x] Auditores, capital social, classes de ações e títulos conversíveis
- [x] Posição acionária, distribuição de capital e relações familiares
- [x] Remuneração por órgão, remuneração variável, baseada em ações e ações entregues
- [x] Empregados por posição, gênero, raça, faixa etária, local e PCD
- [x] Participações em sociedades, responsáveis e valores mobiliários
- [x] Negociação, titularidade, mercados estrangeiros, títulos no exterior e planos de recompra
- [x] Movimentações e saldos de valores mobiliários em tesouraria
- [x] Declarações de gênero, raça e PCD de administradores
- [x] Diagnóstico de disponibilidade dos datasets FRE
- [x] Quadros históricos de endividamento e obrigações

## Formulário Cadastral (FCA)

- [x] Documentos FCA
- [x] Dados gerais, endereços e departamento de atendimento a acionistas
- [x] Diretores de relações com investidores (DRI)
- [x] Auditores independentes
- [x] Valores mobiliários emitidos

## IPE, VLMO e CGVN

- [x] Documentos IPE com filtros por companhia, período, categoria e assunto
- [x] Agregados de documentos IPE por categoria e período
- [x] Documentos VLMO e consolidado de valores mobiliários negociados e detidos
- [x] Documentos CGVN e práticas declaradas de governança corporativa

## Fundos imobiliários (FII)

- [x] Catálogo de fundos e classes com filtros por CNPJ, tipo, nome, ISIN, segmento e negociação em bolsa
- [x] Perfil e fundamentos vigentes por fundo ou classe
- [x] Histórico mensal de informes com filtros por competência e versão
- [x] Informe mensal completo com perfil, seções financeiras, unidades e proveniência
- [x] Tratamento de ambiguidade entre fundo e classe e de seções ausentes
- [x] Ingestão dos informes mensais estruturados desde 2016
- [x] Sincronização semanal agendada dos informes de FII

## Ingestão de dados

- [x] Pipeline em duas fases: pré-processamento e ingestão/processamento
- [x] Sondagem remota, validação de integridade por hash e persistência de payloads para replay
- [x] Ingestão idempotente com histórico de alterações campo a campo
- [x] Reuso de members por hash e reaproveitamento seguro entre execuções
- [x] Direct path financeiro para DFP e ITR com staging tipado no PostgreSQL
- [x] Artifacts normalizados por member (`typed_csv` padrão e `parquet` opcional para benchmark)
- [x] Reconciliação de registros obsoletos por escopo reprocessado
- [x] Resolução de identidade em cascata (identificador exato, header, regras de reparo, tabela legada e criação provisória)
- [x] Grafo de identidade e reconstrução administrativa
- [x] Quarentena de linhas rejeitadas com motivo, severidade e diagnóstico estruturado
- [x] Replay por linha, por filtro de quarentena e por run completa
- [x] Reprocessamento seletivo de ZIP ou member
- [x] Cancelamento de execução, run e member
- [x] Recovery administrativo de runs stale ou com erro recuperável
- [x] Limpeza de estado transitório e reconhecimento de falhas investigadas
- [x] Fila persistida de ingestão com planejamento e confirmação de despacho
- [x] Gate de admissão que bloqueia materialização durante ingestão ativa
- [x] Filas Celery isoladas para ingestão, controle de ingestão e materialização
- [x] Retentativas automáticas para falhas transientes
- [x] Agendamento de cadastro e fontes anuais pelo Celery Beat
- [x] Disparo de sincronização por fonte, por ano, em lote e por ano completo
- [x] Pré-processamento manual e ingestão posterior da fase 2
- [x] Auditoria de fontes e datasets registrados
- [x] Histórico de alterações e dashboard de execuções

## Operação e observabilidade da ingestão

- [x] Monitoramento de `ExecucaoSincronizacao` com árvore pai/filho
- [x] Monitoramento de `IngestionRun` com fases, progresso, liveness e estado operacional
- [x] Inventário de members, arquivos lógicos e arquivos operacionais
- [x] Timeline e ciclo de vida completo de cada member
- [x] Snapshot consolidado do cluster, filas e gate de materialização
- [x] Stream SSE de eventos operacionais de ingestão
- [x] Trabalhos correlacionados e timeline de eventos de ingestão
- [x] Evidência de conclusão de run
- [x] Cobertura consolidada por fonte e ano
- [x] Agrupamento de quarentena por dimensão operacional
- [x] Resumo analítico e reprocessamento de quarentena
- [x] Auto-reparo e replay de quarentena
- [x] Dashboard operacional e métricas Prometheus
- [x] Logs estruturados em JSON com request id e contexto de pool de banco
- [x] Tratamento de saturação do pool de banco com resposta `503` retentável
- [x] Healthcheck público em `/health`
- [ ] Endpoint dedicado de readiness separado do liveness

## Serviço de atualizações (Updates Service)

- [x] Scanner diário de mudanças nas fontes públicas da CVM
- [x] Detecção de mudança por metadados remotos e comparação de members
- [x] Análise profunda de ZIPs e CSVs com relatório de diferenças
- [x] Lista de atualizações pendentes com status, recomendação e correlação de runs
- [x] Detalhamento de membros e diffs de uma atualização
- [x] Disparo manual de ingestão de atualização
- [x] Reconhecimento de referência remota sem reingestão
- [x] Reenfileiramento de atualização com falha
- [x] Descarte de atualização
- [x] Disparo em lote de atualizações prontas
- [x] Sessões de seleção para aprovação e disparo em lote
- [x] Histórico e detalhamento de execuções do scanner
- [x] Saúde e cobertura da última varredura
- [x] Limpeza periódica de arquivos temporários
- [x] CLI operacional do serviço de atualizações

## Radar Informativo

- [x] Coleta assíncrona de notícias, novidades de dados e normas da CVM
- [x] Modelo que separa fonte monitorada, publicação e observação
- [x] Identidade estável de publicação independente de correção de data
- [x] Regras temporais com precedência de data editorial oficial
- [x] Detecção de mudança por hash semântico
- [x] Preservação de snapshot em queda anormal de índice
- [x] Estado operacional versionado e migração de snapshots anteriores
- [x] Publicação de feed JSON estático v2, checksums, histórico e projeção v1
- [x] Publicação em Cloudflare R2 ou storage local
- [x] Coleta periódica de notícias e execução diária completa
- [x] Lock distribuído para impedir execuções concorrentes
- [x] Retentativas com respeito a `Retry-After` e limite de taxa por host

## Análise financeira

- [x] Catálogo versionado de métricas analíticas
- [x] Manifesto analítico por companhia
- [x] Matriz de cobertura por período, escopo, periodicidade e base
- [x] Séries históricas normalizadas anuais e trimestrais (`fy`, `quarter`, `ytd`)
- [x] Diagnóstico de lacunas das séries com reason e remediation codes
- [x] Comparações prontas YoY, QoQ e CAGR
- [x] Qualidade analítica
- [x] Sinais determinísticos com evidências
- [x] Timeline de eventos analíticos
- [x] Histórico de reapresentações e restatements
- [x] Governança analítica temporal
- [x] Pessoas e remuneração temporal
- [x] Brief analítico consolidado por companhia
- [x] Relatório de análise fundamentalista por exercício
- [x] Resumo fundamentalista, eventos e trilha de evidências
- [x] Detalhamento de evidência sob demanda
- [x] Obrigações contratuais com replay temporal, covenants, waivers, vencimentos e processos
- [x] Registro administrativo versionado e idempotente de obrigações contratuais
- [x] Corte informacional `as_of` para consultas históricas
- [x] Distinção explícita entre `canonical` e `runtime_fallback`
- [x] Unidades, escopo societário, base temporal e cortes informacionais explícitos
- [x] Catálogo e séries de margens bruta, EBIT e líquida
- [x] Agregação setorial de margens com média simples, mediana e razão das somas
- [x] Cobertura, elegibilidade e motivos de exclusão nas agregações

## Materialização analítica

- [x] Persistência da camada canônica de análise por companhia e escopo
- [x] Materialização assíncrona por campanha, item e chunk
- [x] Fila dedicada `analise_materializacao`
- [x] Campanhas agregadas por companhia e escopo
- [x] Gate de admissão que bloqueia materialização durante ingestão ativa
- [x] Pausa e retomada manual do processamento
- [x] Limites de concorrência por campanha e por chunk
- [x] Monitoramento de campanhas, chunks, itens e execuções
- [x] Recuperação de chunks stale e reativação de campanhas
- [x] Sweep de recuperação de pendências
- [x] Repair focado por companhia
- [x] Reconciliação de estado terminal
- [x] Read model fundamentalista persistido com cache de entrega
- [x] Cache Redis por contexto, versão de cálculo e geração canônica
- [x] Fallback de execução quando a versão vigente ainda não foi materializada
- [x] Backfill canônico por CLI
- [x] Elegibilidade estrita de companhias ativas nas campanhas automáticas

## Análise pública

- [x] Superfície pública de análise para companhias autorizadas
- [x] Allowlist de companhias por código CVM
- [x] Cache Redis com TTL configurável
- [x] Manifesto, cobertura, séries, diagnóstico, comparações, qualidade, sinais, eventos, governança, pessoas, brief e reapresentações públicas
- [x] Acesso sem autenticação apenas para companhias autorizadas
- [x] Resposta `403` para companhia fora da allowlist

## Setores e classificação

- [x] Dicionário setorial versionado para a taxonomia `cvm_cadastro`
- [x] Identidade estável por UUID e chave normalizada
- [x] Histórico de versões, eventos de mudança e aliases auditáveis
- [x] Correspondências entre taxonomias com curadoria administrativa
- [x] Catálogo, detalhe e listagem de companhias por setor
- [x] Filtro de companhias por setor e taxonomia
- [x] Importação manual da hierarquia B3 a partir de planilha XLSX
- [x] Preservação do arquivo original, checksum e histórico de importações
- [x] Publicação exclusiva de setor, subsetor e segmento da B3, sem importar emissores
- [x] Cache Redis para consultas setoriais
- [ ] Atribuição de companhias CVM à taxonomia B3
- [ ] Classificação setorial histórica por exercício
- [ ] Segmentos operacionais como grão analítico
- [ ] Projeção financeira tipada dedicada para agregações setoriais

## Integrações e IA

- [x] Servidor MCP analítico read-only via `stdio`
- [x] Servidor MCP HTTP opcional montado em `/mcp` com bearer próprio
- [x] Perfil MCP `analyst` separado do token REST
- [x] Ferramenta `healthcheck`
- [x] Ferramenta `buscar_companhias`
- [x] Ferramenta `listar_metricas_analise`
- [x] Ferramenta `obter_coverage_companhia`
- [x] Ferramenta `obter_diagnostico_series`
- [x] Ferramenta `obter_series_temporais`
- [x] Ferramenta `obter_brief_companhia`
- [x] Ferramenta `obter_disponibilidade_fre_dataset`
- [x] Limites de linhas, períodos e timeout por ferramenta
- [x] Respostas compactas e mascaramento de segredos
- [x] Reuso dos services compartilhados entre REST e MCP
- [x] CLI de smoke test do MCP
- [ ] Recursos MCP (`resources`)
- [ ] Prompts MCP (`prompts`)

## Administração e segurança

- [x] CRUD de usuários com ativação, desativação e permissões administrativas
- [x] Login e consulta do usuário autenticado
- [x] Token de sistema para bootstrap e operações administrativas
- [x] Expiração configurável de token
- [x] Bloqueio de tokens de usuários desativados
- [x] Proteção administrativa em operações de ingestão, curadoria e materialização
- [x] CORS configurável
- [x] Migrações Alembic
- [x] Suporte a PostgreSQL e PgBouncer
- [x] Isolamento de pool de banco e tratamento de timeout
- [x] Testes com SQLite em memória e fallback portátil
- [x] Validação com mypy, ruff e pytest

## Consumo e entrega

- [x] API REST autenticada com respostas paginadas
- [x] Swagger UI em `/docs` e ReDoc em `/redoc`
- [x] Exportação JSON e CSV por streaming
- [x] Análise pública para portais e sites institucionais
- [x] Feed público do Radar servido por CDN
- [x] MCP para assistentes e editores com suporte a MCP
- [ ] SDKs oficiais mantidos pelo projeto (a especificação OpenAPI permite geração por terceiros)

## Roadmap e itens fora do escopo atual

- [ ] 2FA e OIDC
- [ ] RBAC granular com papéis e permissões configuráveis
- [ ] Endpoint dedicado de readiness
- [ ] Atribuição de companhias à taxonomia B3
- [ ] Classificação setorial histórica observada por exercício
- [ ] Métricas e fatos por segmento operacional
- [ ] Projeção financeira tipada para agregações setoriais de alto volume
- [ ] Recursos e prompts no servidor MCP
- [ ] SDKs oficiais mantidos pelo projeto
- [ ] Cobertura de fundos de investimento além do informe mensal de FII
- [ ] Participantes de mercado, processos sancionadores e outros domínios regulatórios fora do recorte de companhias

