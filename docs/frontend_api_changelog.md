# Changelog de Contrato da API para Clientes

Este arquivo registra apenas mudancas com impacto consumivel por clientes da API.

## 2026-12-04 · Histórico consultável de ingestão

- `GET /ingestion/historico/versoes` combina versões de membros e manifestos de pacote, diferenciados por `resource_type` (`member` ou `package`). Os manifestos de pacote incluem inventário e `history_version_ids` para cada projeção; hashes iguais ainda podem identificar publicações distintas.
- `GET /ingestion/historico/versoes/{version_id}` retorna o manifesto público identificado pelo UUID, sem expor caminhos do Artifact Store. `GET /ingestion/historico/pacotes` pagina os manifestos de pacote e `GET /ingestion/historico/pacotes/{package_version_id}` detalha hashes, cabeçalhos, cobertura, vínculos de projeção e o resumo estrutural adjacente.
- `GET /ingestion/historico/versoes/{version_id}/registros` recupera valores preservados na versão. Em projeções normalizadas, `values` exclui metadados de origem/armazenamento (`arquivo_origem`, `ano_origem`, `linha_origem`, `companhia_id`, `hash_origem`, `normalized_hash`, `natural_key` e `row_kind`), que não definem mudança de negócio. `raw_csv` e `raw_text` preservam seus valores recebidos. Se `version_id` identificar um pacote ZIP, `member_name` é obrigatório e `row_kind` também deve ser informado quando o membro possuir mais de uma projeção. O retorno inclui `history_version_id` para identificar a projeção selecionada. `key` recebe um objeto JSON com a identidade registrada.
- `GET /ingestion/historico/versoes/{version_id}/alteracoes` aceita `base_version_id`, `member_name`, `row_kind`, `cursor`, `limit`, `change_type` (`added`, `removed`, `updated` ou `variants_changed`) e `key`. Para comparar a estrutura de pacotes, use `GET /ingestion/historico/pacotes/{package_version_id}/alteracoes`; remoções só são inferidas com inventário completo. Cada alteração de registro inclui `natural_key`, `previous`, `current` e `changed_fields`.
- `identity_strategy=natural_key_or_content_hash_multiset` informa o fallback híbrido: chaves naturais são usadas quando o protocolo oficial está presente; sem ele, a comparação preserva o conteúdo e as ocorrências, sem parear por posição.
- Em `changed_fields`, `previous` ou `current` com `{"$missing": true}` significa que o campo não existia naquela versão; `null` significa que o campo existia com valor nulo. A ordem de listas é preservada e a representação textual decimal mantém sua precisão.
- Versões ausentes retornam `404`; base ausente, escopo incompatível ou cobertura insuficiente para inferir retiradas retornam `409`; filtros ou cursores inválidos retornam `422`; falha temporária de leitura retorna `503` com `detail=artifact_store_indisponivel`, e conteúdo ausente/corrompido ou checksum inválido retorna `503` com `detail=artifact_historico_invalido`.
- A primeira captura histórica por escopo estabelece a base, então versões anteriores à ativação podem não ter valores recuperáveis. A posição da linha CSV não participa da identidade da comparação.
- As respostas de `/ingestion/runs`, `/ingestion/runs/{run_id}/members`, `/ingestion/files`, `/ingestion/files/{file_id}`, `/ingestion/members` e timelines de membro incluem `history_references`: UUID, tipo, link, hash e cobertura comprovada dos manifestos associados. Arquivos compactados apontam ao último pacote completo, arquivos simples às projeções completas vigentes, e membros às projeções vinculadas. A ausência da lista significa que ainda não há uma captura histórica correspondente, não que os dados tenham cobertura completa.

## 2026-11-30 · Matriz contábil canônica

- A leitura corrente pode usar a projeção persistida, identificada por `X-Analise-Source: db_projection`. O corpo, os filtros e a leitura histórica mantêm o mesmo contrato. A atualização da versão do validador pode gerar um `200` na primeira revalidação após a publicação.
- `GET /analise/companhias/{codigo_cvm}/series/matriz` entrega até 10 exercícios em `annual` ou 12 trimestres isolados em `quarterly`. Aceita `escopo` e exige `as_of`.
- As linhas incluem valores decimais, unidade, motivos de ausência e referências documentais. O corpo inclui a geração canônica, YoY, médias por horizonte com contagem, CAGR anual e LTM com quatro trimestres consecutivos.
- `not_materialized` identifica recortes sem série preparada. Respostas canônicas incluem `ETag` e aceitam `If-None-Match` para obter `304`.

## 2026-11-27 - Fila de controle no monitoramento de materializacao

- `GET /analise/materializacoes/monitoramento` passa a expor `fila.materialization_control_queue_depth`, com a profundidade da fila exclusiva de orquestracao e varreduras periodicas.
- `fila.materialization_queue_depth` permanece como a profundidade da fila de chunks e materializacoes individuais.
- Os dois campos podem ser `null` quando a consulta ao broker Redis nao estiver disponivel; eles nao substituem os estados persistidos de campanhas, itens e chunks.

## 2026-11-24 - LPA declarado e VPA agregado

- O catálogo, as séries, as comparações e o fundamentalista, incluindo o resumo anual, incluem `lpa_basico_<classe>`, `lpa_diluido_<classe>` e `vpa`, com unidade `BRL/ação`.
- O LPA usa o valor declarado pela classe e pelo recorte, sem aplicar o multiplicador do formulário. O VPA usa balanço e composição de capital da mesma versão do DFP ou ITR. As respostas indicam quando faltam dados e mantêm a proveniência de cada insumo.
- O motor passa a `2026.4` e o relatório a `2.1.0`. Até a materialização da nova versão por companhia, os valores são resolvidos em `runtime_fallback`.
- Os agregados setoriais usam exclusivamente fatos canônicos da versão vigente. A cobertura setorial volta a incorporar cada companhia conforme a materialização em `2026.4` é concluída.

## 2026-11-22 - Documentação OpenAPI dos ISINs

- `POST /ingestion/sincronizacoes/isin` aparece nos grupos `ingestion` e `isin` do Swagger, com exemplos, permissões e estados operacionais.
- `GET /isin` documenta filtros, paginação, autenticação e exemplos da referência importada. A atualização das listas nas companhias ocorre na sincronização posterior do CADASTRO.

## 2026-11-19 - Elegibilidade estrita de companhias na materializacao analitica

### Superficies afetadas

- `GET /analise/materializacoes`
- `GET /analise/materializacoes/{execucao_id}`
- `GET /analise/materializacoes/monitoramento`
- `POST /analise/materializacoes/companhias/{codigo_cvm}/repair`
- Campanhas criadas apos ingestao financeira

### Comportamento entregue

- Execucoes automaticas, pontuais, reparos e backfills materializam somente companhias cujo `situacao_registro`, normalizado, seja `ATIVO`.
- Situacoes diferentes e cadastros ausentes sao excluidos ao criar campanhas; `summary.selection` expoe contagens solicitadas, elegiveis e excluidas, exclusoes por situacao, `selection_policy` e o registro do override legado ignorado.
- Itens antigos que chegam a execucao depois de a companhia deixar de estar `ATIVO` sao concluidos como `skipped`, com motivo `COMPANY_NOT_ACTIVE`, sem gerar revisoes canonicas.
- O repair de uma companhia fora de `ATIVO` e rejeitado e nao cria campanha. Flags legadas de inclusao de canceladas nao fazem bypass da regra.

## 2026-11-18 - FRE histórico de dívida e consulta contratual por corte

### Superfícies afetadas

- `GET /fre/endividamento` e `GET /fre/obrigacoes`
- `GET /analise/companhias/{codigo_cvm}/obrigacoes-contratuais`
- `POST /analise/companhias/{codigo_cvm}/obrigacoes-contratuais`
- `GET /analise/companhias/{codigo_cvm}/fundamentalista`

### Comportamento entregue

- Os dois quadros opcionais históricos do FRE passam a ser promovidos e consultáveis com filtros por emissor, referência, ano de origem, versão e documento. As respostas preservam decimal, arquivo, ano, linha, hash, link do formulário e fingerprint da linha; cópias idênticas são deduplicadas e linhas distintas sob a mesma classificação permanecem separadas.
- As consultas FRE declaram como nulas moeda, escala e unidades que os arquivos não comprovam. Valores não são convertidos e faixas de obrigações não são apresentadas como parcelas contratuais.
- A consulta contratual entrega registros versionados com replay de corte informacional, evidências, identidade do revisor e autoria de gravação separados, comparação aritmética de covenant calculada pelo serviço, estado verificado independente, waiver limitado a testes, projeção de vencimento e eventos de processos.
- O lote administrativo é atômico e idempotente por companhia, tipo, ID estável e revisão. Repetição de conteúdo igual é aceita; divergência para uma revisão existente retorna `409`.
- `debt_profile.inadimplencia_ou_descumprimento` agora é anulável, e vencimentos, covenants e inadimplência recebem estados explícitos. Até coleta ou verificação, os estados são `nao_coletado` e a inadimplência é `null`. `report_version` passa a `2.0.0`; cache Redis e seleção de snapshot usam essa versão para evitar payload legado.

## 2026-11-18 - Catalogo, fundamentos e informes mensais de FII

### Superficies afetadas

- `GET /fiis` com filtros por CNPJ, tipo, nome, ISIN, segmento e negociação em bolsa
- `GET /fiis/{cnpj}/{tipo}` para perfil e fundamentos vigentes
- `GET /fiis/{cnpj}/{tipo}/informes` com filtros por competência e versão
- `GET /fiis/{cnpj}/{tipo}/informes/{competencia}` para os dados das três seções e proveniência

### Comportamento entregue

- Catálogo e histórico são alimentados pelos ZIPs anuais do Informe Mensal Estruturado da CVM desde 2016. A identidade diferencia fundo e classe, aceita CNPJ alfanumérico e mantém decimais da fonte como strings.
- Os payloads expõem perfil, patrimônio, cotistas, indicadores de rentabilidade, dividend yield e composição de ativos e passivos. Decimais chegam como strings exatas; cada seção descreve unidades e proveniência. A seção financeira sem atribuição segura entre fundo e classe é sinalizada como `ambiguo`, com `dados=null` e variantes rastreáveis.
- `todas_versoes=true` inclui versões observadas em publicações anteriores, e `consta_no_snapshot_atual` identifica se cada seção ainda está no ZIP anual publicado.
- A ingestão valida e publica as três seções em conjunto, mantém a última publicação válida em caso de falha, compara alterações efetivas por campo e conserva informes retirados do snapshot.
- Quando `AUTO_TRIGGER_UPDATES=true`, a descoberta dos arquivos da CVM é agendada semanalmente às segundas-feiras, às 08h30, em `America/Sao_Paulo`.

Convencoes deste changelog:

- cada entrada lista endpoints ou superficies afetadas;
- descreve o comportamento atual entregue ao cliente;
- documentacao editorial sem mudanca de contrato nao entra aqui;
- a fonte de verdade de campos e exemplos continua sendo o OpenAPI gerado pela aplicacao.

## 2026-11-17 - Resumo fundamentalista anual por exercício

### Superfícies afetadas

- `GET /analise/companhias/{codigo_cvm}/fundamentalista/periodos/{period_id}`
- `GET /analise/companhias/{codigo_cvm}/fundamentalista`
- `GET /analise/companhias/{codigo_cvm}/series`
- `GET /analise/metricas`

### Comportamento entregue

- Novo endpoint anual aceita `period_id=FYAAAA` e retorna observações do exercício, indisponibilidades tipadas, comparações YoY com o FY anterior, issues, proveniência e `evidence_index`.
- A camada canônica reutiliza fatos materializados limitados ao FY pedido e ao FY anterior. Quando falta projeção canônica completa, o contrato usa `resolution.mode=runtime_fallback` para todo o payload. `as_of` limita o conhecimento documental e `escopo` seleciona a visão societária.
- A resposta envia ETag e cabeçalhos de cache/revalidação; `304` é retornado quando `If-None-Match` corresponde ao payload atual.
- O motor passa a `2026.3` e o relatório fundamentalista a `1.2.0`.
- O catálogo passa a incluir `lucro_liquido_controladora` (CVM `3.11.01`), `lucro_liquido_nao_controladores` (`3.11.02`), `margem_bruta`, `margem_ebit`, `margem_ebitda`, `margem_liquida_controladora`, `giro_ativo`, `capex_receita` e `margem_caixa_livre`.
- ROE e ROA anuais e trimestrais usam saldos médios de abertura e encerramento. Sem o saldo de abertura, a razão é declarada indisponível.

### Migração operacional

Materializações feitas por versões anteriores do motor não são lidas como fatos canônicos `2026.3`. Até a regeneração pela campanha/materialização existente, consumidores podem receber o mesmo contrato via `runtime_fallback`.

## 2026-11-17 - CNPJ canônico corrigido para o registro CVM 80012

### Superfície afetada

- `GET /companhias/codigo-cvm/80012`
- `GET /companhias` quando o registro CVM `80012` estiver na página retornada

### Comportamento entregue

- A resposta da companhia preserva o UUID de provedor existente e retorna o CNPJ válido `05714446000100`.
- O CSV oficial da CVM continua sendo preservado como origem: o registro CVM mantém o valor publicado `05714446000400`, com arquivo, linha e hash de origem. O CNPJ canônico é reconciliado por uma regra restrita respaldada por registro oficial do CARF/RFB.
- Novas divergências de dígitos verificadores no cadastro produzem diagnóstico operacional sanitizado e não promovem o valor de origem como CNPJ canônico.

## 2026-11-16 - Filtro Exato e Resolução Atual de Ticker FCA

### Superfície afetada

- `GET /fca/valores-mobiliarios` aceita `codigo_negociacao` e `current`.

### Comportamento entregue

- `codigo_negociacao` faz comparação exata sem diferenciar maiúsculas e minúsculas.
- `current=true` seleciona o documento FCA e a versão mais recentes por CNPJ antes de aplicar o filtro de ticker. A resposta continua paginada e preserva os identificadores do documento, CNPJ, versão, data de referência, classe, mercado e datas de negociação e listagem.
- Sem os novos parâmetros, a consulta conserva o comportamento anterior.

## 2026-11-11 - Fila Persistida com Admissao de Etapas

### Superficies afetadas

- novo endpoint `GET /ingestion/queue` com paginação de lotes e etapas
- `GET /ingestion/operations` com `ingestion_queue`
- `GET /ingestion/files` com `atividade=na_fila` e sem classificar mera espera como `em_processamento`
- respostas de disparo simples, em lote, `/ingestion/dispatch` e replay de execucao com `lote_id`

### Comportamento entregue

- Cada pedido é persistido no PostgreSQL com sua ordem de chegada; etapas só são publicadas no Celery após reservar
  capacidade. O acompanhamento por lote informa posição, fontes/anos, progresso, etapa e motivo de espera.
- `queued` e `reserved` ainda não representam trabalho iniciado. `em_processamento` passa a exigir início confirmado
  por worker. `waiting_manual` aguarda o operador sem ocupar vaga.
- Cadastro, preparação de ZIP e CSV compartilham o orçamento de vagas configurado a partir das réplicas e concorrência
  do worker. Uma preparação ZIP ativa por vez é permitida; CSVs prontos e dependências de cabeçalho têm precedência
  sobre novos ZIPs.
- O início de ZIP revalida a prioridade sob o bloqueio global. Publicações sem token vigente e duplicatas não executam
  trabalho. Transições e publicações interrompidas são retomadas pelo dispatcher periódico.
- Members liberados pelos ZIPs recebem posições únicas após as etapas já registradas no lote. Disparos anuais com várias
  fontes podem avançar pelas transições sem colisão de posição; o progresso continua visível em `GET /ingestion/queue`.
- `POST /ingestion/sincronizacoes/tudo/{ano}` registra cadastro e fontes anuais em um mesmo lote e devolve o mesmo
  `lote_id` em cada tarefa. `POST /ingestion/dispatch` devolve `lote_id` na resposta e nos itens.
- Bootstrap, tarefas periodicas de beat e gatilhos de atualizacao automatica gravam pedidos na mesma fila persistida;
  a falha de publicacao Celery deixa o item no outbox para nova tentativa, sem converter a run em falha terminal.

## 2026-11-10 - Retry de Members e Recovery com Fonte Pai

### Superficies afetadas

- `GET /ingestion/runs`, `GET /ingestion/runs/{run_id}`, `GET /ingestion/operations` e detalhe de `ExecucaoSincronizacao`
- `POST /ingestion/sincronizacoes/{id_execucao}/replay`
- `POST /ingestion/runs/{run_id}/recover`

### Comportamento entregue

- Durante o backoff de uma falha transitoria, a execucao filha e a run passam para `agendada`; a fase fica em
  `failed_retryable` com `error_retryable=true`. O cliente deve mostrar espera por nova tentativa. Cada tentativa fica
  registrada separadamente. Depois que os retries automaticos se esgotam, a run pode terminar como falha recuperavel e
  oferecer `recover` quando ainda houver fonte executavel.
- O resumo de falha no ZIP pai passa a identificar os members com erro e a primeira linha de cada causa; o detalhe da
  execucao filha continua sendo a fonte para a mensagem completa.
- Replay isolado sem `IngestionFile` persistido para o pacote pai retorna `409` com
  `detail.reason_code=NO_RECOVERY_SOURCE`, `detail.next_action=replay_parent_execution` e `parent_execucao_id`. A
  execucao filha permanece intacta; o consumidor deve reprocessar o arquivo pai primeiro.
- O despacho de members respeita `INGESTION_MAX_ACTIVE_MEMBERS_GLOBAL` entre os pacotes e
  `INGESTION_MAX_ACTIVE_MEMBERS_PER_PARENT` dentro de cada pacote. Enquanto aguarda uma vaga global, o pai e os filhos
  nao admitidos permanecem em `aguardando_ingestao`; os detalhes da fila continuam disponiveis em
  `GET /ingestion/operations`.

## 2026-11-10 - Importação Manual da Hierarquia Setorial B3

### Superfícies afetadas

- novo endpoint administrativo `POST /setores/taxonomias/b3/importacoes` para upload XLSX;
- novo endpoint `GET /setores/taxonomias/b3/importacoes` para histórico;
- nova resposta `SetorTaxonomiaImportacaoResposta` com nome/hash/tamanho do arquivo, data da fonte, responsável, status, versão e contagens.

### Comportamento entregue

- O upload publica apenas a hierarquia setor → subsetor → segmento. As colunas de emissores, tickers e segmento de listagem não são importadas e nenhuma associação com companhias CVM é criada.
- O artefato original é guardado em `STORAGE_DIR`, endereçado pelo SHA-256. O histórico distingue data de atualização indicada pela B3 e data de recebimento, mantém reenvios sem alteração semântica e registra arquivos rejeitados.
- A primeira importação válida publica a taxonomia `b3`; uma mudança semântica gera nova versão e trilha de mudanças. O endpoint recebe arquivos `.xlsx` até 10 MiB e exige autenticação administrativa.

## 2026-11-10 - Monitoramento de Ingestão e Controle de Concorrência

### Superfícies afetadas

- `GET /ingestion/operations` e `GET /ingestion/files`
- despacho de membros da ingestão e parâmetros Helm dos workers

### Comportamento entregue

- Snapshots repetidos de `/ingestion/operations` e `/ingestion/files` podem ser reutilizados pelo TTL `INGESTION_MONITOR_SNAPSHOT_CACHE_TTL_SECONDS` (3 segundos no Helm; `0` desativa o cache). O filtro `atividade=em_processamento` considera os escopos atualmente ativos antes de carregar detalhes históricos.
- Todos os tipos de fonte liberam membros em janelas limitadas por `INGESTION_MAX_ACTIVE_MEMBERS_PER_PARENT`, retomando o despacho conforme os filhos terminam. Isso mantém o backlog controlado em recursos escassos e permite parametrizar o paralelismo com réplicas e `worker.concurrency` no Helm.

## 2026-11-09 - Dicionario Setorial e Agregacao de Margens por Grupo

### Superficies afetadas

- novos endpoints `GET /setores/taxonomias`, `GET /setores/taxonomias/{taxonomia}/versoes`, `GET /setores`, `GET /setores/{setor_id}` e `GET /setores/{setor_id}/companhias`
- novos endpoints administrativos `POST /setores/aliases` e `POST /setores/correspondencias`
- novo endpoint `POST /analise/companhias/agregacoes`
- `GET /companhias` agora aceita `setor_id`, `taxonomia`, `categoria_registro` e `tipo_emissor`
- schemas de companhia incluem `setor_id`, `taxonomia_setorial` e `tipo_emissor`

### Comportamento entregue

- Setores CVM têm UUID opaco, chave determinística com NFC, espaços e caixa baixa Unicode sem expansões de caracteres, histórico de atribuições, publicação versionada e texto de origem preservado. IDs não são fundidos por aproximação de grafia; aliases precisam de evidência, justificativa e revisão administrativa.
- O catálogo publica a taxonomia `cvm_cadastro`. A taxonomia `b3` fica sem publicação até o primeiro upload manual válido; selecioná-la antes retorna `409 TAXONOMIA_SEM_PUBLICACAO`.
- A ingestão v2 e a sincronização cadastral legada promovem as classificações setoriais na transação do cadastro. Migração inicial cria o dicionário e faz backfill dos setores já persistidos.
- A agregação aceita universo por UUID/Código CVM, setor, categoria, tipo de emissor, situação ou `todas=true`; identificadores explícitos formam uma união e filtros distintos se intersectam. Calcula margens bruta, EBIT e líquida anuais com fatos canônicos em BRL, permitindo escolher média simples, mediana e razão das somas (as três por padrão), com elegibilidade e motivos de exclusão.
- O resumo usa leitura financeira em lote e cache Redis curto com chave por corpo, publicação de taxonomia e geração financeira. O detalhamento, limitado a 500 companhias, não é cacheado. A resposta identifica a geração canônica e declara atualidade `indeterminada` enquanto não houver assinatura de entrada por companhia/escopo.

## 2026-11-08 - Arquivos Membro como Ancoras Operacionais de Primeira Classe

### Superficies afetadas

- novo endpoint `GET /ingestion/members`
- novo endpoint `GET /ingestion/members/{member_name}`
- novo endpoint `GET /ingestion/files/{file_id}/members/{member_name}`
- esquema `IngestionLogicalMemberSummary` (campos opcionais `tipo_fonte` e `ano`)
- esquema `IngestionLogicalMemberListResponse` (listagem paginada de membros)

### Comportamento entregue

- **Consulta e Navegacao Ancoradas pelo Arquivo Membro**:
  - Arquivos membros (como `fre_cia_aberta_distribuicao_dividendos_classe_acao_2021.csv`) agora operam diretamente como ancoras primarias de consulta, sem dependencia obrigatoria de navegar primeiro pelo arquivo ZIP pai.
  - O endpoint `GET /ingestion/members` permite listar de forma paginada todos os arquivos membros do sistema, suportando filtros por `ano`, `fonte`, `status`, `obrigatorio` e busca textual (`busca`) por substring do nome do membro (ex: `busca=dividendos`).
  - O endpoint `GET /ingestion/members/{member_name}` disponibiliza o detalhamento e ciclo de vida completo do membro diretamente (mesmo payload e fidelidade de `/timeline`), incluindo catalogo de dataset, arquivo pai, historico de execucoes de sincronizacao, runs tecnicas, timeline de fases (`IngestionPhaseExecution`), snapshots brutos/normalizados com SHAs e quarentena associada.
  - O endpoint `GET /ingestion/files/{file_id}/members/{member_name}` espelha o detalhamento delimitado estritamente pelo pacote pai.

## 2026-11-08 - Superficie Operacional de Ingestao Centrada no Arquivo

### Superficies afetadas

- novo endpoint `GET /ingestion/files`
- novo endpoint `GET /ingestion/files/{file_id}`
- novo endpoint `GET /ingestion/files/{file_id}/members/{member_name}/timeline`
- `GET /ingestion/members/{member_name}/timeline` (campos `member_id` e `parent_file_id`, alem de suporte a busca direta por ID estavel)
- stream SSE `GET /events/stream` (inclusao de `file_id` e `member_id` nos eventos operacionais)

### Comportamento entregue

- **Hierarquia de Dominio Centrada no Arquivo Logico**:
  - A superficie operacional organiza o ciclo de vida na hierarquia estrita: **ANO → ARQUIVO PRINCIPAL → MEMBRO → TENTATIVAS E ETAPAS → RESULTADO**.
  - Arquivos simples (como o cadastro global `cadastro:cad_cia_aberta.csv`) operam diretamente sem ZIP, sem ano ficticio e sem membros artificiais.
  - Runs, work items e execucoes administrativas sao registros subordinados e nao definem a identidade do arquivo.
- **Identificadores Estaveis e Delimitados**:
  - `file_id`: `{tipo_fonte}:{ano}:{arquivo_principal}` para pacotes anuais (ex: `dfp:2022:dfp_cia_aberta_2022.zip`) e `{tipo_fonte}:{arquivo_principal}` para arquivos simples sem ano (`cadastro:cad_cia_aberta.csv`).
  - `member_id`: delimitado estritamente pelo pacote pai `{file_id}:{member_name}` (ex: `dfp:2022:dfp_cia_aberta_2022.zip:dfp_cia_aberta_BPA_con_2022.csv`), garantindo que membros homonimos em pacotes ou anos distintos nunca misturem historicos.
  - Identificacao do arquivo desde o despacho: quando uma falha ocorre antes do download ou da extracao de membros, ela e atribuida diretamente ao arquivo principal, sem inventar membros.
- **Separacao entre Versao em Uso, Versao Alvo e Atividade Atual**:
  - Exibe claramente qual versao foi apenas detectada (`apenas_detectada`), qual esta em processamento ou falhou (`alvo`) e qual esta efetivamente em uso no banco (`em_uso`).
  - Uma falha na atualizacao mais recente nao invalida nem torna incompleta a versao anterior integra que ja estava promovida no dominio.
- **Calculo Server-side de Integridade**:
  - Avalia membros obrigatorios esperados pelo catalogo da fonte (`obrigatorios`), presenca no pacote, resultados por membro e escrita canonica confirmada.
  - Estados retornados: `completo`, `completo_com_ressalvas`, `parcial`, `nao_aplicado` e `evidencia_insuficiente`, com exposicao detalhada dos motivos e referencias de evidencia.
  - Reuso e contado apenas quando a equivalencia de conteudo (SHA) e a aplicacao anterior com escrita canonica estiverem comprovadas.
- **Resolucao e Rastreabilidade de Falhas**:
  - Classificacao determinista: `aberta`, `em_nova_tentativa`, `restaurada_com_evidencia`, `versao_substituida` (quando uma versao posterior sadia substitui uma anterior que falhou) e `encerrada_sem_restauracao` (quando reconhecida via `acknowledge-failure`, sem reparar integridade).
- **Acoes Permitidas e Alvos Exatos**:
  - Retorna `next_action`, `requires_operator` e `allowed_actions[]` com `target_type` (`file`, `member`, `run`, `execution`) e `target_id`.
  - Estados de espera automatica (`awaiting_parent_window`) expõem `next_action: "wait"` e `requires_operator: false`.
  - Quando a acao de recuperacao do pai cobre a mesma falha do membro filho, preserva o vinculo sem anunciar duas intervencoes manuais independentes.
- **Paginacao e Eficiencia de Consulta**:
  - Listagem em `GET /ingestion/files` com filtros server-side (`ano`, `fonte`, `arquivo`, `atividade`, `integridade`, `necessidade_intervencao`, `resolucao_falha`, intervalo de conclusao) e total nao truncado (`total_arquivos`).
  - Eliminacao de consultas N+1 via carregamento e agregacao em lote no backend.

## 2026-11-08 - Linha do Tempo e Rastreabilidade Completa de Arquivos Membro de Ingestao

### Superficies afetadas

- novo endpoint `GET /ingestion/members/{member_name}/timeline`

### Comportamento entregue

- **Auditoria e Rastreabilidade do Ciclo de Vida de Arquivo Membro (`member_name`)**:
  - Disponibiliza visualizacao consolidada e cronologica de tudo o que ocorreu com um arquivo membro individual (ex.: `fre_cia_aberta_auditor_responsavel_2021.csv`).
  - Identifica metadados de catalogo da fonte (`tipo_fonte`, `ano`, `dataset` com descricao, categoria e flag se e arquivo documento principal).
  - Consolida historico de execucoes de sincronizacao (`ExecucaoSincronizacao` e `IngestionRun`), status operacional, contagem de linhas lidas/inseridas/rejeitadas e fases executadas (`stage`, `promote`, etc.) com timestamps, leases e tentativas.
  - Exibe snapshots de artefatos (`SourceMemberSnapshot` e `SourceArtifactSnapshot`), com SHAs, tamanho, contagem de linhas e URIs locais/S3 (raw e normalizado).
  - Exibe historico de deteccao de drifts/atualizacoes (`PendingUpdateMember`), apontando alteracoes de SHA e de volume entre versoes.
  - Consolida itens em quarentena (`QuarantineItem`) associados ao arquivo membro, expondo metricas de pendencias e lista de ocorrencias recentes com codigo do erro e severidade.
  - Informa total de alteracoes pontuais de campos de dominio auditadas (`HistoricoAlteracaoCampo`).

## 2026-11-08 - Resiliencia, Liveness e Eficiencia Operacional em Ingestao com 1 Worker

### Superficies afetadas

- `GET /health`
- `GET /ingestion/operations`
- `GET /ingestion/runs` e `GET /ingestion/runs/{run_id}`
- `GET /ingestion/sincronizacoes` e `GET /ingestion/sincronizacoes/{id_execucao}`
- `POST /ingestion/sincronizacoes/{id_execucao}/replay`
- `POST /ingestion/runs/{run_id}/recover`
- Worker de ingestao e sweep de recuperacao (`reconcile_stale_ingestion_phase_executions`, `pre_processar_sincronizacao_zip`, `ingerir_sincronizacao_zip`)

### Comportamento entregue

- **Eliminacao de Falsos Positivos de `waiting_for_operator_count` para Membros Filhos (`awaiting_parent_window`)**:
  - Quando uma execucao filha (`tipo_execucao == "arquivo_membro"`) encontra-se em `aguardando_ingestao` enquanto sua execucao pai (`arquivo_zip`) esta ativa (`agendada` ou `em_execucao`), ela aguarda apenas a conclusao do membro documento principal (`document_file`) ou vaga na janela de concorrencia (`MAX_CONCURRENT_MEMBERS`), e nao uma acao manual do operador.
  - Nessa condicao, a API agora expoe `next_action: "wait"` (em vez de `"start_ingestion"`), `blocking.reason_code: "awaiting_parent_window"`, omite o link `start_ingestion` e nao contabiliza esses membros em `waiting_for_operator_count` nem em `oldest_action_required_at` no endpoint `GET /ingestion/operations`.
  - Execucoes raiz em modo `two_step` (`parent_execucao_id == null` e `status == "aguardando_ingestao"`) continuam expondo `next_action: "start_ingestion"` e `blocking.reason_code: "awaiting_ingestion"`.
- **Replay/Recovery Idempotente de Sincronizacao Pai e Retomada Automatica de Filhos**:
  - Ao acionar `POST /ingestion/sincronizacoes/{id_execucao}/replay` em uma execucao pai, o sistema reverte automaticamente execucoes filhas em estado `falha`, `cancelada` ou `quality_fail` de volta para `aguardando_ingestao` (expondo `detalhe.reset_children_count`).
  - O reprocessamento do pai reutiliza o `IngestionRun`, `IngestionFile` e as `ExecucaoSincronizacao` filhas existentes sem criar registros duplicados, preserva membros que ja concluiram com `sucesso` na mesma arvore e pula a reexecucao do `document_file` caso ele ja tenha sido concluido com sucesso, despachando diretamente `disparar_dependentes_task` para os membros pendentes.
- **Propagacao de Heartbeat Filho -> Pai e Reconciliacao de Runs Desincronizadas**:
  - Em cenarios de 1 worker onde o processamento dos membros filhos excede o limite de stale individual (15 minutos), o inicio/conclusao de cada membro e o sweep de reconciliacao (`reconcile_stale_ingestion_phase_executions`) renovam automaticamente o heartbeat da fase `process_members` do pai enquanto houver atividade recente nos filhos, evitando timeouts falsos (`stale_phase`) no pai e falhas em cascata nos filhos restantes.
  - O sweep periodico tambem reconcilia automaticamente qualquer `IngestionRun` que tenha permanecido em estado nao-terminal (`em_execucao`, `aguardando_ingestao`, `agendada`) quando sua `ExecucaoSincronizacao` correlata ja atingiu estado terminal (`sucesso`, `skipped`, `falha`, `cancelada`).
- **Otimizacao de Latencia e Memoria**:
  - `GET /health` passa a executar diretamente no event loop assincrono sem competir pelo threadpool sincrono.
  - Eliminacao de consultas N+1 e carregamento em lote nos endpoints `GET /ingestion/operations`, `GET /ingestion/runs` e `GET /ingestion/sincronizacoes`, alem de agregacao SQL (`GROUP BY`) para `delivery_snapshot_summary`.
  - Controle explicito de memoria para DuckDB (`INGESTION_DUCKDB_MEMORY_LIMIT_MB`, padrao `768`), PostgreSQL stage promote (`INGESTION_POSTGRES_PROMOTE_WORK_MEM_MB`, padrao `64`) e coleta de lixo/heartbeat por chunk no processamento do FRE.

### Migracao do frontend e consumidores

- Clientes que exibem badges ou filtros por `blocking.reason_code` podem tratar o novo codigo `"awaiting_parent_window"` como espera automatica do pipeline (sem acao manual necessaria).
- Nenhuma mudanca estrutural quebradora nos schemas de resposta.

## 2026-11-06 - Recuperacao Deterministica de Falhas de Ingestao e Replay de Sincronizacoes

### Superficies afetadas

- novo endpoint `POST /ingestion/sincronizacoes/{id_execucao}/replay`
- `GET /ingestion/sincronizacoes` e `GET /ingestion/sincronizacoes/{id_execucao}` (campo `links.replay`)
- `POST /ingestion/runs/{run_id}/recover`
- `POST /ingestion/runs/{run_id}/replay`
- `POST /ingestion/runs/{run_id}/acknowledge-failure`
- `GET /ingestion/runs` e `GET /ingestion/runs/{run_id}` (campos `next_action`, `recovery.strategy`, `links`)
- Worker de ingestao e sweep de recuperacao (`reconcile_stale_ingestion_phase_executions`, `_cascade_terminal_state_to_children`)

### Comportamento entregue

- **Eliminacao do Beco Sem Saida em Falhas de Ingestao**: Anteriormente, quando uma sincronizacao pai (arquivo ZIP principal de DFP, ITR, FRE, etc.) sofria falha transitoria (timeout, reinicio de container worker, kill de processo ou heartbeat stale), o sistema marcava a execucao com `error_retryable: false` e `next_action: inspect_error` sem rota direta de recuperacao. Agora:
  - Arquivos principais com falha sao reconhecidos como elegiveis para recuperacao com estrategia `rerun_parent_execution`.
  - O campo `next_action` transiciona automaticamente para `recover`, habilitando os botoes de recuperacao e replay na UI.
- **Novo Endpoint `POST /ingestion/sincronizacoes/{id_execucao}/replay`**: Permite reexecutar qualquer sincronizacao diretamente a partir do identificador da execucao (`ExecucaoSincronizacao.id`), sem depender de lookup previo de run ID.
  - Para execucoes pai (arquivo principal): reagenda a tarefa correspondente no Celery com `force_reimport=True`.
  - Para execucoes membro (arquivo filho CSV): reagenda a tarefa `sincronizar_member_task` reaproveitando os artefatos extraidos pelo pai e mantendo a linhagem.
  - Responde com `status: "agendada"` e detalhamento da tarefa Celery despachada.
- **Link `replay` Disponivel em Todas as Execucoes**: O dicionario `links` em `GET /ingestion/sincronizacoes` e `GET /ingestion/sincronizacoes/{id_execucao}` agora inclui `replay: "/ingestion/sincronizacoes/{id_execucao}/replay"`.
- **Reconhecimento Flexivel de Falhas (`acknowledge-failure`)**: O endpoint `POST /ingestion/runs/{run_id}/acknowledge-failure` agora aceita requisicoes nao apenas quando `next_action == "inspect_error"`, mas tambem quando `next_action == "recover"`. Isso permite que operadores descartem conscientemente execucoes falhas que nao desejem retentar, transitando `next_action` para `none` e eliminando alarmes de monitoramento.
- **Resiliencia em Cascata para Filhos Orfaos**: Quando o arquivo pai sofre encerramento terminal ou timeout, as fases de execucoes filhas abertas sao encerradas como `failed_final` com `error_retryable: true`, garantindo que os membros possam ser recuperados individualmente assim que o pai for restabelecido.
- **Fallback de IngestionFile em Workers**: O processamento de membros suporta fallback para reaproveitamento de artefatos pai da mesma fonte/ano caso o `parent_execucao_id` tenha sido recriado ou substituido, eliminando erros do tipo `ValueError: IngestionFile not found for parent execution`.

### Migracao do frontend e consumidores

- Telas de listagem e detalhe de sincronizacoes (`/sincronizacoes`) podem adicionar botao "Replay" / "Reprocessar" diretamente consumindo `item.links.replay` com metodo `POST`.
- Consumidores de `POST /ingestion/runs/{run_id}/acknowledge-failure` podem invocar o endpoint em qualquer run falha (mesmo com `next_action: "recover"`).

## 2026-11-05 - Correcao de Metricas do Dashboard de Ingestao (GET /ingestion/dashboard)

### Superfícies afetadas

- `GET /ingestion/dashboard`
- Schema de resposta `DashboardExecucoesResposta`

### Comportamento entregue

- **Eliminação de Dupla Contagem em `total_rejeitados`**: Anteriormente, a rota somava indiscriminadamente os contadores de `total_rejeitados` de todas as linhas de `ExecucaoSincronizacao`, gerando duplicação artificial ao somar a execução pai (`.zip`) e as execuções filhas (`.csv`). A consulta agora filtra exclusivamente execuções primárias/raiz (`parent_execucao_id IS NULL`), reportando o valor histórico desduplicado.
- **Novo Campo `total_quarentena_pendente`**: Adicionado o campo `total_quarentena_pendente: int` no payload de resposta do dashboard. Ele expõe a contagem em tempo real de registros retidos em quarentena com status `pendente` na base (`QuarantineItem`).
- **Diferenciação Semântica Clara para Clientes**:
  - `total_rejeitados`: odômetro histórico desduplicado de rejeições ocorridas ao longo do tempo.
  - `total_quarentena_pendente`: indicador operacional acionável em tempo real. Deve ser o campo monitorado por dashboards e alertas operacionais para identificar se há pendências reais no pipeline.

### Migração do frontend e consumidores

- **Ajuste de Cards e Métricas no Frontend**:
  - Telas de monitoramento que exibiam `total_rejeitados` como alerta de erro devem passar a consumir `total_quarentena_pendente`. Se `total_quarentena_pendente === 0`, o sistema está completamente saudável e sem nenhuma linha retida em quarentena.
  - O campo `total_rejeitados` permanece disponível para fins de histórico e telemetria acumulada, agora sem o ruído da dupla contagem pai-filho.

## 2026-11-05 - Auto-Reparo e Replay de Quarentena & Otimizacao da Materializacao Analitica

### Superfícies afetadas

- novo endpoint `POST /quarantine/auto-repair`
- endpoint existente `POST /quarantine/replay`
- pipeline de ingestão e normalização (`fre`, `vlmo`, `financeiro`)
- rotina periódica do scheduler `reconciliar_ingestion_stale_task`
- camada de cálculo de materialização analítica (`POST /analise/materializacoes/...` e worker `analise_materializacao`)

### Comportamento entregue

- **Auto-Cura e Resiliência de Normalização de Datas**: O normalizador de datas passa a reconhecer e mapear sistematicamente valores sentinelas de ausência (`"N/A"`, `"-"`, `"ND"`, `"SEM DATA"`, `"0000-00-00"`, etc.) para `None`, além de aceitar com resiliência formatos com timestamp e formato brasileiro (`DD/MM/YYYY`).
- **Proteção contra Estouro de Índices BTree (8191 bytes)**: Campos textuais informados por emissores em relações familiares e governança que compõem chaves naturais/índices (`cargo_Pessoa_relacionada`, etc.) são sanitizados e limitados a 500 caracteres, preservando o texto integral original no campo `observacao`, impedindo que textos extensos inseridos pelas companhias quebrem constraints no PostgreSQL.
- **Resolução de Conflitos de Chaves Secundárias em VLMO**: O pipeline de promoção e upsert de VLMO detecta reapresentações e documentos com novos protocolos de entrega sobre a mesma chave alternativa (`cnpj_companhia`, `codigo_cvm`, `data_referencia`, `categoria`, `tipo`, `data_entrega`, `versao`), atualizando o registro existente de forma idempotente sem violar a constraint `uq_vlmo_documentos_chave_alternativa`.
- **Suporte Integral de Replay para Linhas VLMO**: Adicionado suporte completo a normalização e promoção de linhas `vlmo_` em `replay_ingestion_row`.
- **Novo Endpoint `POST /quarantine/auto-repair` e Reconciliação Contínua**: Permite acionamento de auto-reparo e replay direcionado a itens pendentes em quarentena, sincronizando e limpando tanto `QuarantineItem` quanto a tabela de quarentena legada (`RegistroQuarentena`). Integrado também ao sweep periódico do worker/scheduler para auto-recuperação sem intervenção manual.
- **Otimização de Throughput na Materialização Analítica**:
  - **Throttling de commits de progresso**: Em `materializar_analise_companhia`, os commits síncronos de WAL para atualização de progresso deixam de ocorrer a cada knowledge date e passam a ser limitados a intervalos mínimos de tempo ou marcos (reduzindo em mais de 80% o overhead de I/O de disco).
  - **Short-circuit de snapshots idênticos**: Quando knowledge dates consecutivas não alteram o contexto contábil nem introduzem novas demonstrações financeiras, o cálculo de séries temporais reutiliza o snapshot anterior em memória sem disparar recálculos custosos.

### Migração do frontend

- Novos endpoints e parâmetros são retrocompatíveis.
- O painel de administração pode chamar `POST /quarantine/auto-repair` para acionar a cura imediata de itens pendentes em quarentena.

## 2026-11-05 - Rastreabilidade de Runs Superadas e Limpeza Operacional (Cleanup Superseded)

### Superfícies afetadas

- `GET /ingestion/runs`
- `GET /ingestion/runs/{run_id}`
- novo endpoint `POST /ingestion/runs/cleanup-superseded`
- rotina periódica do scheduler `reconciliar_ingestion_stale_task`

### Comportamento entregue

- **Identificação de Runs Superadas (`superseded`)**: Runs em estado terminal (`falha` ou `cancelada`) que já possuem uma execução de sucesso posterior para o mesmo arquivo/ano passam a expor `superseded: true` e o objeto estruturado `superseded_by: {"run_id", "execucao_id", "status", "completed_at", "arquivo"}`.
- **Encerramento Automático de Pendência Operacional**: Para runs marcadas como `superseded`, o campo `next_action` transiciona de `inspect_error` para `none`. Isso remove ruído operacional imediato da consulta `GET /ingestion/runs?next_action=inspect_error`, garantindo que apenas falhas que realmente requeiram intervenção humana sejam exibidas.
- **Filtro Explícito `superseded`**: O endpoint `GET /ingestion/runs` aceita o parâmetro de query opcional `superseded=true|false` para filtrar runs históricas superadas.
- **Ações Estruturadas de Descarte e Inspeção**: A lista de `actions` de runs superadas expõe `inspect_replacement` (apontando diretamente para a run com sucesso que a substituiu) e `cleanup_transient_state`.
- **Endpoint em Lote de Limpeza (`POST /ingestion/runs/cleanup-superseded`)**: Novo endpoint para administradores e rotinas de manutenção limparem estados transitórios (staging/quarentena) e registrarem auto-reconhecimento auditado em lote para todas as runs superadas.
- **Auto-Reconciliação no Scheduler**: O sweep de reconciliação periódica que roda a cada minuto agora detecta automaticamente runs com falha cujo escopo foi superado por sucesso e registra o encerramento auditado de forma contínua e autônoma.

### Migração do frontend

- Consumidores da listagem `GET /ingestion/runs?next_action=inspect_error` deixam de receber erros obsoletos de execuções já sucedidas.
- Telas de detalhes e tabelas de histórico podem renderizar o badge ou link direto para a run substituta via `run.superseded_by.run_id`.

## 2026-11-03 - Reengenharia de Armazenamento e Ingestão Vetorizada DuckDB

### Superfícies afetadas

- `GET /dfp/demonstracoes` e `GET /itr/demonstracoes`
- `GET /dfp/documentos` e `GET /itr/documentos`
- `GET /analise/companhias/...` (séries temporais, demonstrativos e materialização)
- Pipeline de ingestão assíncrona (`dfp`, `itr`, `fre`, `fca`, `ipe`, `vlmo`, `cgvn`)

### Comportamento entregue

- **Compatibilidade Contratual Total**: Nenhuma quebra de contrato nos endpoints de DFP, ITR, FRE, FCA, IPE, VLMO, CGVN, Mestre ou Análise. Todos os atributos, filtros e ordenações continuam retornando os mesmos esquemas de dados.
- **Deduplicação e Chave Negocial Determinística**: As demonstrações financeiras passam a adotar chave negocial unívoca de 64 caracteres (`chave_negocio`), substituindo a restrição de unicidade composta de 12 colunas por lookup de índice único hash O(1).
- **Ingestão Vetorizada (DuckDB)**: Arquivos de demonstrações financeiras de DFP e ITR são processados diretamente em C++ via engine analítico DuckDB, com deduplicação intra-arquivo em memória por window functions (`QUALIFY ROW_NUMBER() ... = 1`), eliminando gargalos de I/O de SQLite em disco e normalização linha a linha em Python.
- **Redução Massiva de I/O em Ingestão**: Re-ingestões de demonstrativos inalterados não disparam regravação física (`ON CONFLICT DO UPDATE ... WHERE is_distinct_from`), evitando inchaço de tabela e geração de WAL desnecessária.
- **Alinhamento do Plano de Consulta de Análise e Materialização**: Consultas de carregamento analítico operam indexadas por código CVM e escopo, e itens sem novas datas de conhecimento na janela invalidada são concluídos com short-circuit sem recálculo custoso.

### Migração do frontend

- Nenhuma alteração de chamada, payload ou chave é necessária pelo frontend. Todas as respostas e filtros permanecem 100% retrocompatíveis.

## 2026-07-23 - Feed v2 do Radar com datas e identidades estáveis

### Superfícies afetadas

- novo feed canônico `GET {RADAR_CVM_PUBLIC_BASE_URL}/radar-cvm/v2/latest.json`;
- projeção compatível `GET {RADAR_CVM_PUBLIC_BASE_URL}/radar-cvm/latest.json`.

### Comportamento entregue

- `sources[]` expõe sitemaps, RSS e páginas índice como fontes monitoradas; essas URLs não aparecem em `items[]`;
- `items[]` substitui `captured_at` por `first_seen_at` e `last_seen_at`, e `source_hash` por `content_hash`;
- itens passam a expor `source_ids`, `updated_at`, `content_changed_at`, `published_at_precision` e `published_at_source`;
- IDs não incluem data e permanecem estáveis após correções de `published_at`;
- a ordenação usa somente `published_at ?? first_seen_at`; novas observações e atualizações não promovem conteúdo antigo;
- notícias sem data oficial confirmada ficam fora do feed v2 até que a página de detalhe, listagem ou sitemap forneça a data;
- falhas e quedas anormais de índices preservam publicações já conhecidas;
- `summary` adiciona contagens de fontes, itens novos, itens alterados e itens sem data.

### Migração do frontend

- novas integrações devem usar o feed v2;
- a seção “Fontes da CVM” deve ser construída com `sources[]`;
- a linha do tempo deve usar `published_at ?? first_seen_at` e nunca `last_seen_at` ou `generated_at`;
- `radar-cvm/latest.json` continua disponível no contrato v1 durante a migração.

## 2026-07-23 - Operação genérica de materializações analíticas

### Superfícies afetadas

- `GET /analise/materializacoes` e `GET /analise/materializacoes/{execucao_id}`
- `GET /analise/materializacoes/monitoramento`
- `POST /analise/materializacoes/{execucao_id}/reconcile`
- previews de campanhas em monitoramento

### Comportamento entregue

- execuções expõem `operational_state`, `reason_code`, `liveness`, `completion`, `recovery`, `allowed_actions` e `has_action_required`;
- `completion_pending` identifica progresso técnico integral sem task, chunk ou lease ativo e sem finalização persistida;
- o novo endpoint reconcilia uma execução para `success` ou `failed` somente mediante evidências suficientes, registra auditoria persistida e é idempotente;
- `409` informa `reason_code`, evidências e ações autorizadas; indisponibilidade da inspeção Celery retorna `503`, `retryable=true` e `Retry-After`;
- o monitoramento agrega `operational_counts` e previews de execuções pendentes de conclusão ou paradas sem recuperação;
- a listagem aceita `operational_state`, `materialization_mode`, `has_action_required`, período e ordenação estável, com contagens por status persistido e estado operacional;
- campanhas históricas `success`, `failed` ou `partial` não são classificadas como ativas;
- um sweep periódico promove automaticamente apenas `completion_pending` comprovado, sem apagar revisões, artefatos, chunks ou logs.

### Orientação para consumidores

- autorize operações exclusivamente por `allowed_actions`;
- não derive ação a partir de `status=running` ou de um booleano `stalled`;
- use `reason_code` e `recovery.eligible` em consoles, CLIs, automações e integrações externas.

## 2026-07-23 - Resolução terminal do ciclo de vida de Updates

### Superfícies afetadas

- `GET /updates/pending` e `GET /updates/pending/{id}`
- `POST /updates/pending/{id}/trigger`
- `POST /updates/pending/{id}/retry-ingestion`

### Comportamento entregue

- o item persistido passa a `status=triggered` quando o Celery aceita o despacho; esse estado significa apenas espera ou execução ativa;
- uma run em andamento mantém `triggered` e preenche `current_run_id` e `current_execution_id` assim que a correlação existe;
- sucesso terminal em fase `complete` promove o item para `ingested`, preenche `resolved_timestamp`, preserva `last_successful_run_id` e limpa IDs de run, execução e tarefa transitórios;
- falha terminal promove para `ingestion_failed`, preserva `last_failed_run_id` e deriva `retryable` e `next_action` da fase terminal;
- `retry-ingestion` aceita somente falhas com `retryable=true`;
- a leitura aplica reconciliação idempotente ao legado `triggered` sem IDs atuais quando `last_successful_run_id` comprova uma run terminal bem-sucedida; casos ambíguos não são alterados;
- a resposta do `POST .../trigger` continua usando `status=ingestion_queued` exclusivamente como confirmação do aceite assíncrono.

### Orientação para clientes

- use o `status` do item de `GET /updates/pending` como estado do ciclo de vida;
- trate `current_run_id` e `current_execution_id` como correlações exclusivamente transitórias;
- use `last_successful_run_id` ou `last_failed_run_id` para a resolução histórica e `next_action` para decidir entre nova tentativa e inspeção.

## 2026-07-22 - Encerramento auditável de falhas de ingestão

### Superfícies afetadas

- `POST /ingestion/runs/{run_id}/recover`
- `POST /ingestion/runs/{run_id}/acknowledge-failure`
- `GET /ingestion/runs` e `GET /ingestion/runs/{run_id}`
- `GET /ingestion/operations`
- `GET /ingestion/work-items` e `GET /ingestion/work-items/{id}`

### Comportamento entregue

- falha ao publicar recovery no Celery termina a run como falha não retentável e cria fase `failed_final`; a resposta usa `RECOVERY_DISPATCH_FAILED`, `retryable=false` e `run_id`;
- runs já existentes com a mensagem `Falha ao agendar recovery de member:` também são classificadas como não retentáveis, sem exigir backfill;
- essa run deixa imediatamente de `recoverable_runs` e passa a `next_action=inspect_error`;
- falhas aguardando investigação oferecem `allowed_actions[].code=acknowledge_failure`;
- o novo endpoint recebe `{ "reason": "..." }` e retorna `{ acknowledged_at, acknowledged_by, reason, failure_key }`;
- depois do reconhecimento, `next_action=none`, a run sai do filtro `next_action=inspect_error` e continua disponível como histórico `state=failed`;
- nenhum dado, staging ou fila é removido pelo reconhecimento; `start_ingestion` permanece disponível para novo dispatch equivalente.

## 2026-07-22 - Saturação do pool PostgreSQL

### Superfícies afetadas

- endpoints REST autenticados;
- `GET /ingestion/events/stream`.

### Comportamento entregue

- autenticação por token de usuário libera a conexão PostgreSQL imediatamente após validar o usuário, inclusive para conexões SSE longas;
- o orçamento padrão por processo passa a ser `DB_POOL_SIZE=5`, `DB_MAX_OVERFLOW=3` e `DB_POOL_TIMEOUT_SECONDS=10`;
- saturação residual retorna `503`, `detail.reason_code=DATABASE_POOL_EXHAUSTED`, `detail.retryable=true` e `Retry-After: 1`, em vez de `500` com stack trace.

## 2026-07-21 - Elegibilidade explicita de recovery de ingestion

### Superfícies afetadas

- `GET /ingestion/runs` e `GET /ingestion/runs/{run_id}`
- `GET /ingestion/operations`
- `POST /ingestion/runs/{run_id}/recover`

### Comportamento entregue

- os resumos de run e os previews operacionais passam a expor `recovery: { eligible, strategy, reason_code }`;
- `next_action=recover` e `recoverable_runs` so aparecem quando existe uma estrategia que o backend consegue executar: `replay_staged_rows` ou `rerun_member_execution`;
- runs sem fonte executavel retornam `recovery.reason_code=NO_RECOVERY_SOURCE`, usam `next_action=inspect_error` e nao sao anunciadas como recuperaveis;
- `POST /ingestion/runs/{run_id}/recover` passa a retornar `409` estruturado com `reason_code=NO_RECOVERY_SOURCE` e o objeto `recovery`, em vez de sucesso com `rows: []`.

### Orientação para clientes

- habilite recovery somente se `recovery.eligible=true`;
- trate `NO_RECOVERY_SOURCE` como erro de inspeção operacional, não como conclusão de recovery.

## 2026-07-21 - Continuidade explícita para runs aguardando ingestão

### Superfícies afetadas

- `GET /ingestion/runs` e `GET /ingestion/runs/{run_id}`
- `GET /ingestion/operations`
- `GET /ingestion/work-items/{id}`

### Comportamento entregue

- uma run com `state=waiting` e execução correlata em `aguardando_ingestao` passa a expor `next_action=start_ingestion`;
- o work item expõe `allowed_actions[]` com a rota autoritativa `POST /ingestion/sincronizacoes/{execucao_id}/ingerir` e `reason_code=AWAITING_INGESTION`;
- clientes não devem iniciar um novo dispatch para esse escopo: ele ainda é trabalho ativo e pode retornar `409 ACTIVE_EQUIVALENT_WORK`.

### Ajuste de members pendentes de um ZIP pai falho

- quando uma run `waiting` representa um member com execução pai em falha, o backend passa a expor `next_action=recover` e permite `POST /ingestion/runs/{run_id}/recover` para retomar somente esse member;
- runs `waiting` normais continuam usando `next_action=start_ingestion`.
- recovery de member agora responde `status=agendada` e executa pela fila Celery, evitando que a requisição HTTP retenha conexões do pool durante o processamento.

## 2026-07-22 - Recovery terminal e novo dispatch equivalente

### Superfícies afetadas

- `GET /ingestion/runs` e `GET /ingestion/runs/{run_id}`
- `GET /ingestion/operations`
- `GET /ingestion/work-items/{id}`
- `POST /ingestion/runs/{run_id}/recover`
- `POST /ingestion/dispatch/plan` e `POST /ingestion/dispatch`

### Comportamento entregue

- a existência histórica de uma execução filha ou de staging não mantém uma run terminal recuperável;
- runs concluídas expõem `recovery.eligible=false` com `reason_code=RUN_ALREADY_COMPLETED`;
- falhas não retentáveis expõem `recovery.eligible=false`, `reason_code=NON_RETRYABLE_FAILURE` e `next_action=inspect_error`;
- um member que termina sem processar linhas passa a finalizar com `status=falha` e mensagem `NO_ROWS_PROCESSED`, em vez de sucesso vazio;
- runs terminais deixam `recoverable_runs`; work items com falha terminal expõem `start_ingestion` com `TERMINAL_RUN_REDISPATCH_ALLOWED`, permitindo novo dispatch equivalente sem limpeza de filas.

## 2026-07-21 - Resiliência do stream SSE sob saturação temporária do banco

### Superfície afetada

- `GET /ingestion/events/stream`

### Comportamento entregue

- quando não houver conexão PostgreSQL disponível no pool, o SSE não encerra a resposta com erro ASGI;
- o stream envia `heartbeat` com `reason_code=DATABASE_POOL_EXHAUSTED` e `data.retry_after_seconds`, liberando o cliente para manter a conexão até a próxima tentativa;
- índices incrementais foram adicionados para as leituras por `updated_at` de runs, members e campanhas usadas pelo stream.

## 2026-07-20 - Contratos de controle operacional de ingestão

### Superfícies afetadas

- `GET /ingestion/work-items`, `GET /ingestion/work-items/{id}` e `GET /ingestion/work-items/{id}/events`
- `POST /ingestion/dispatch/plan` e `POST /ingestion/dispatch`
- `GET /ingestion/scopes`, `GET /ingestion/runs/{run_id}/completion-evidence` e `GET /ingestion/quarentena/grupos`
- `GET /ingestion/operations`, `GET /ingestion/runs`, `GET /ingestion/sincronizacoes` e `GET /updates/pending`
- `POST /updates/pending/{id}/retry-ingestion`

### Comportamento entregue

- o backend correlaciona atualização, execução administrativa, run e resultado por work item estável (`fonte:ano`), eliminando correlação manual pelo cliente;
- despacho passa pelo fluxo plano → confirmação, exige `Idempotency-Key` e retorna `409` estruturado para plano incompatível, expirado ou trabalho equivalente ativo;
- `force_reimport` exige motivo no novo fluxo de despacho e fica auditado;
- `operations` informa revisão, intervalo de polling, totais não truncados, ações pendentes, progresso e saúde por fila;
- runs, sincronizações e atualizações aceitam filtros e paginação no servidor; em `updates/pending`, os metadados de paginação ficam nos headers `X-Total-Count`, `X-Page` e `X-Page-Size` para preservar o corpo em lista;
- atualizações usam `ingestion_queued`, `ingesting`, `ingestion_failed` e `ingested`; `triggered` não é mais evidência de ingestão concluída;
- `content_unchanged` permanece elegível somente para atualização de referência baseada em SHA-256.

### Orientação para clientes

- use `allowed_actions` e `next_action` retornados pelo backend, sem inferir autorização de status ou fase;
- trate `ingestion_queued` como aceite assíncrono e consulte work item/run para conclusão;
- migre listagens extensas para filtros server-side; não carregue histórico completo para filtrar localmente.

## 2026-07-21 - Stream SSE operacional de ingestão

### Superfície afetada

- `GET /ingestion/events/stream`

### Comportamento entregue

- stream SSE autenticado por bearer, sem dependência de frontend específico;
- suporte a retomada por `Last-Event-ID`, `cursor` ou `since_revision`;
- eventos compactos para operações, runs, work items, members, filas e materialização, além de heartbeat;
- o envelope inclui `event_id`, `revision`, `occurred_at`, `entity_type`, `entity_id`, `reason_code` e `data`.

### Orientação para clientes

- use SSE para invalidar ou atualizar pontualmente recursos e consulte REST para detalhes completos;
- persista o último `id` recebido e envie-o na reconexão;
- não trate `heartbeat` como alteração operacional.

## 2026-07-15 - Contadores de efeito da sincronização do Cadastro

### Superfícies afetadas

- `GET /ingestion/sincronizacoes`
- `GET /ingestion/sincronizacoes/{id_execucao}`
- execuções criadas por `POST /ingestion/sincronizacoes/cadastro`

### Comportamento entregue

- URLs, query params e nomes dos campos permanecem inalterados;
- em novas execuções de `cadastro`, `total_inseridos` deixa de repetir o volume total promovido e passa a contar apenas linhas que criaram registro CVM ou vínculo de mercado inexistente;
- `total_atualizados` conta linhas que alteraram ao menos um campo de negócio existente;
- `total_inalterados` conta linhas reprocessadas sem mudança de negócio;
- alterações somente de arquivo, hash, linha de origem ou outra proveniência técnica não contam como atualização;
- a soma `total_inseridos + total_atualizados + total_inalterados + total_rejeitados` corresponde a `total_linhas_lidas` em uma conclusão normal;
- execuções históricas mantêm os contadores originalmente persistidos e não são recalculadas.

### Orientação para clientes

- não apresente `total_inseridos` como sinônimo de linhas processadas;
- um artefato detectado como diferente pode produzir somente `total_inalterados` quando a diferença não modifica o domínio;
- para volume de processamento, use `total_linhas_lidas`; para efeito canônico, use os três contadores de resultado.

## 2026-07-15 - Saúde, histórico e resolução das checagens de atualizações

### Superfícies afetadas

- `GET /updates/scanner/status`
- `GET /updates/scanner/runs`
- `GET /updates/scanner/runs/latest`
- `GET /updates/scanner/runs/{scan_run_id}`
- `POST /updates/scanner/run`
- `GET /updates/pending`
- `GET /updates/pending/{id}`
- `GET /updates/summary`
- `POST /updates/pending/{id}/acknowledge-reference`

### Comportamento entregue

- toda varredura automática ou manual é persistida, mesmo quando nenhuma atualização é detectada;
- o novo `GET /updates/scanner/runs` lista o histórico paginado e aceita filtro por `status`;
- cada execução identifica `summary.trigger`, `summary.coverage_status`, os contadores de decisão e `summary.items` por fonte/ano;
- `/scanner/status` adiciona `health_status`, cobertura, contadores, janela de obsolescência e fontes sem escopo;
- `/scanner/status` também informa `scanner_enabled`, `schedule_enabled`, `schedule_status` e a última execução agendada; uma execução manual não mascara um job diário obsoleto;
- anos monitorados passam a ser derivados das ingestões bem-sucedidas, sem depender de `ANOS_INICIAIS_*`;
- probes inconclusivos não resolvem nem ocultam uma atualização pendente existente;
- `cadastro` usa comparação SHA-256 em streaming quando os headers HTTP não permitem uma decisão conclusiva.
- análise com `total_changes=0` passa a usar `status=content_unchanged`, sem classificá-la como pronta para ingestão;
- pendências expõem `content_changed` e `recommended_action`; a ação canônica desse caso é `update_reference`;
- o novo `POST /updates/pending/{id}/acknowledge-reference` registra a referência remota e responde `ingestion_triggered=false`;
- após reconhecimento, o status é `reference_updated` e o scanner deixa de redetectar os mesmos headers enquanto a ingestão canônica permanecer vigente;
- `GET /updates/summary` adiciona `reference_update_count`.

### Orientação para clientes

- uma lista vazia em `/updates/pending` significa apenas que não há mudança confirmada pendente;
- para afirmar que não houve novidade, valide `health_status=healthy`, `coverage_status=complete`, `inconclusive_count=0` e `error_count=0`;
- mostre `summary.items[].decision_reason` quando a cobertura estiver degradada.
- para `content_unchanged`, apresente **Atualizar referência** em vez de **Aprovar e ingerir**;
- não trate igualdade de contagem de linhas como evidência suficiente: o backend só retorna `content_changed=false` após equivalência SHA-256;
- **Descartar** não atualiza a referência e pode permitir que o mesmo artefato reapareça.

## 2026-07-13 - Entrega eficiente do relatório fundamentalista

### Superfície afetada

- `GET /analise/companhias/{codigo_cvm}/fundamentalista`

### Comportamento entregue

- URL, query params e schema JSON permanecem inalterados.
- respostas passam a incluir `ETag`, `Cache-Control: private`, `X-Analise-Source` e `X-Analise-Generation`;
- clientes podem enviar `If-None-Match` com o `ETag` anterior e receber `304 Not Modified` sem corpo quando o relatório não mudou;
- `X-Analise-Source` pode ser `redis_cache`, `redis_cache_wait`, `db_snapshot`, `compiled_canonical` ou `compiled_runtime`;
- `X-Analise-Generation` informa o UUID da materialização canônica vigente ou `runtime` quando não há geração canônica;
- o read model e o cache de entrega não alteram `resolution.mode`: a resposta continua informando `canonical` ou `runtime_fallback` conforme a camada analítica utilizada.

### Orientação para clientes

- tratar `304` como reutilização válida do payload associado ao `ETag` enviado;
- não usar `X-Analise-Source` para decidir semântica financeira ou renderização; o campo existe para diagnóstico operacional;
- não armazenar a resposta autenticada em cache público compartilhado.

## 2026-07-12 - Precisão Contábil, Temporal e Neutralidade na Análise Fundamentalista

### Superfícies afetadas

- `GET /analise/companhias/{codigo_cvm}/fundamentalista`

### Comportamento entregue

- **Cálculo de TTM Preciso para Razões (Anual e Trimestral)**: Indicadores percentuais e múltiplos (margens, ROE, ROA, alavancagem, conversão de lucro em caixa) passam a ser recalculados a partir de seus componentes TTM ou saldos médios (ao invés de somados linearmente). O ROE e o ROA anuais (FY) também passam a ser calculados pela média de abertura e encerramento do patrimônio líquido/ativo total.
- **ROE e ROA com Saldos Médios**: O cálculo de ROE e ROA em bases trimestrais passa a utilizar a média aritmética entre o saldo atual e o saldo de 12 meses atrás nos denominadores (patrimônio líquido e ativo total).
- **Capital de Giro Operacional**: O campo `net_operating_working_capital` passa a retornar `null` (ausente) devido à limitação factual de dados operacionais estruturados nas tabelas atuais do backend, evitando falsas aproximações.
- **Consistência Temporal de Mudanças Materiais**: O campo `event_date` nos itens de mudanças materiais passa a aceitar `null` e não utiliza mais a data de execução (`date.today()`) para eventos sem data explícita, mantendo a consistência temporal sob cortes históricos `as_of`.
- **Prevenção de Falsas Diferenças Contábeis**: Ausências de valores (`before_value` ou `after_value`) em reapresentações contábeis não são convertidas em zero, retornando `null` no impacto financeiro final. O efeito imediato em caixa é classificado como `unknown` (desconhecido).
- **Fatores de Atenção e Conclusões Factualmente Neutros**: Remoção de adjetivações e limiares universais arbitrários (como limite de 3x para alavancagem ou palavras avaliativas como "sob controle", "alerta", "robusta").
- **Novo Campo `observed_changes` em `NeutralConclusion`**: Criado o campo `observed_changes: list[str]` na resposta para abrigar variações factuais isoladas (receita, alavancagem, liquidez) sem agrupá-las arbitrariamente sob "fundamentos suportados" ou "pontos de pressão".
- **Tipagem de `recorte_efetivo`**: A propriedade `recorte_efetivo` da etapa 1 passa a ser tipada formalmente pelo modelo `AnaliseRecorteEfetivo` (eliminando a definição genérica de dicionário aberto). Os campos `base_efetiva`, `resolution_mode` e `as_of` dentro do recorte passam a usar tipos formais (`Literal` e `date`), sendo serializados com precisão nas respostas e documentados no OpenAPI. Exposição da base efetiva de cálculo utilizada pelo motor analítico (retornando `"ttm"` para consultas trimestrais e o próprio `base_periodo` nos demais casos).

## 2026-07-10 - Evoluções Aditivas da Análise Fundamentalista

### Superfícies afetadas

- `GET /analise/companhias/{codigo_cvm}/fundamentalista`
- `GET /analise/companhias/{codigo_cvm}/fundamentalista/eventos`
- `GET /analise/companhias/{codigo_cvm}/fundamentalista/evidencias/{evidence_id}/trilha`
- `GET /analise/companhias/{codigo_cvm}/fundamentalista/evidencias/{evidence_id}`

### Comportamento entregue

- O relatório de análise fundamentalista continua compatível e passa a retornar campos aditivos para a revisão de UX.
- `etapas.caixa_solidez.ponte_caixa` entrega a ponte de caixa calculada pelo backend por período, com `role`, `value`, `unit` e `evidence_ids`. Quando não há componentes compatíveis, o período pode retornar `unavailable_reason`.
- `etapas.caixa_solidez.painel_posicao_financeira` separa `monetary_series` de `ratio_series`, preservando `AnaliseSeriesObservation` completo.
- `changed_accounts` em reapresentações passa a incluir `account_label`, `statement_label`, `unit`, `display_rank`, `is_focus`, `reason_if_available` e `evidence_id`.
- `event_buckets` agrega eventos por período, família e severidade. O detalhamento paginado fica em `GET /fundamentalista/eventos`.
- `evidence_dossier` retorna evidências factuais agrupadas em `available`, `attention` e `limitation`.
- `GET /fundamentalista/evidencias/{evidence_id}/trilha` retorna uma trilha focal limitada a `depth=1` e até 12 nós, usando relações factuais estáveis.
- O frontend deve tratar `evidence_id` como opaco e não deve inferir ponte de caixa, agrupamentos financeiros, ranking de contas, prioridade de evidências ou relações entre nós.
- O backend não expõe score, recomendação, preço-alvo, previsão ou classificação de companhia.

## 2026-07-09 - Datas oficiais no Radar Informativo Tucano CVM

### Superficie afetada

- `GET {RADAR_CVM_PUBLIC_BASE_URL}/radar-cvm/latest.json`

### Comportamento entregue

- `items[].published_at` passa a usar a melhor data oficial encontrada pelo coletor, sem mudar o nome ou o tipo do campo.
- Para `noticias`, a data e extraida da pagina de detalhe, preferindo `NewsArticle.datePublished` com timezone e usando texto como `Publicado em 03/07/2026 17h30` como fallback.
- Noticias preservadas de snapshots anteriores que ainda estejam sem `published_at` sao reprocessadas pela URL de detalhe antes da publicacao do proximo `latest.json`.
- Para `novidades_dados`, a data continua vindo do bloco da novidade no portal de dados.
- Para `normas`, a data passa a preferir a publicacao no DOU quando o bloco informar textos como `Publicada no DOU de 03.07.2026`.
- O canal `normas` passa a coletar diretamente os subcanais de resolucoes, deliberacoes, pareceres de orientacao e audiencias/consultas publicas, evitando links de navegacao da pagina agregadora.
- Quando a data oficial nao for encontrada, `published_at` permanece `null` e `captured_at` segue indicando apenas o momento da coleta.

## 2026-07-08 - Radar Informativo Tucano CVM via feed estatico

### Superficie nova

- `GET {RADAR_CVM_PUBLIC_BASE_URL}/radar-cvm/latest.json`

### Comportamento entregue

- O backend passa a produzir um feed JSON estatico com novidades publicas da CVM, publicado fora da API FastAPI em Cloudflare R2 ou storage local.
- O frontend deve ler o feed diretamente pela URL publica; nenhuma chamada ao backend ou consulta ao PostgreSQL ocorre durante leitura.
- O feed inclui `generated_at`, `window`, `summary`, `channels` e `items`.
- Falhas parciais de coleta aparecem em `channels[].status`, `channels[].error` e `summary.channels_failed`.
- A UI deve tratar feed com mais de 24h sem sucesso como obsoleto.

### Campos principais para consumo

- `items[].channel`: `noticias`, `novidades_dados`, `normas` ou `atos_declaratorios`
- `items[].kind`: `noticia`, `novidade_dados`, `norma`, `ato_declaratorio`, `consulta_publica` ou `outro`
- `items[].relevance`: `baixa`, `media`, `alta` ou `desconhecida`
- `items[].tags` e `items[].signals`: classificacao deterministica usada pela UI para filtros e explicabilidade

## 2026-07-04 - Exposição Pública de Companhias Selecionadas via Redis Cache

### Endpoints novos

- `GET /public/analise/companhias/{codigo_cvm}` (Manifesto público)
- `GET /public/analise/companhias/{codigo_cvm}/coverage` (Cobertura analítica pública)
- `GET /public/analise/companhias/{codigo_cvm}/series` (Séries analíticas públicas)
- `GET /public/analise/companhias/{codigo_cvm}/series/diagnostico` (Diagnóstico público)
- `GET /public/analise/companhias/{codigo_cvm}/comparacoes` (YoY/QoQ/CAGR público)
- `GET /public/analise/companhias/{codigo_cvm}/qualidade` (Qualidade de dados pública)
- `GET /public/analise/companhias/{codigo_cvm}/sinais` (Sinais públicos)
- `GET /public/analise/companhias/{codigo_cvm}/eventos` (Timeline pública)
- `GET /public/analise/companhias/{codigo_cvm}/governanca` (Governança pública)
- `GET /public/analise/companhias/{codigo_cvm}/pessoas` (Pessoas e remuneração pública)
- `GET /public/analise/companhias/{codigo_cvm}/brief` (Brief analítico público)
- `GET /public/analise/companhias/{codigo_cvm}/restatements` (Reapresentações públicas)

### Comportamento entregue

- A API passa a expor rotas analíticas públicas sob o prefixo `/public/analise/companhias/{codigo_cvm}` completamente independentes e sem exigência de autenticação bearer.
- O acesso a essas rotas é restrito a uma lista de companhias autorizadas configurada via variável de ambiente `PUBLIC_COMPANIES_CVM` (ex: `PUBLIC_COMPANIES_CVM=12345,67890`). CVMs não permitidos recebem `403 Forbidden`.
- Um cache de tipo *Read-Through* no Redis armazena os payloads das respostas com um TTL configurável via `PUBLIC_CACHE_TTL_SECONDS` (padrão de 24 horas), eliminando requisições recorrentes ao banco PostgreSQL.

## 2026-07-03 - CORS configuravel para clientes web

### Superficie afetada

- Middleware HTTP da API
- Variavel de ambiente `BACKEND_CORS_ORIGINS`

### Comportamento entregue

- a API passa a habilitar CORS quando `BACKEND_CORS_ORIGINS` estiver preenchida
- a variavel aceita lista separada por virgulas com origins completas, por exemplo `http://localhost:3000,http://localhost:5173`
- origins devem usar formato `scheme://host[:port]`, sem path
- quando a variavel estiver vazia, CORS permanece desabilitado
- nenhum endpoint, query param, payload ou status code foi alterado

### Impacto para frontend

- ambientes web devem configurar `BACKEND_CORS_ORIGINS` no backend com a origin exata da aplicacao frontend
- chamadas autenticadas com `Authorization` passam a responder corretamente ao preflight do navegador para origins autorizadas

## 2026-07-02 - Diagnostico de disponibilidade dos datasets FRE

### Endpoint novo

- `GET /fre/datasets/disponibilidade`

### Comportamento entregue

- a API passa a expor um diagnostico operacional por `ano` e `dataset` FRE
- o diagnostico cruza catalogo de fontes, snapshot do pacote anual, snapshot/indexacao do CSV membro e contagem da tabela promovida que alimenta o endpoint publico
- quando um endpoint FRE estiver vazio, o frontend consegue distinguir:
  - pacote anual nao ingerido
  - CSV membro ausente no ZIP anual conhecido
  - CSV membro existente, mas sem linhas
  - CSV membro com linhas, mas promocao ausente
  - endpoint/tabela nao promovidos
  - endpoint disponivel com linhas promovidas

### Campos principais

- `resumo.total`
- `resumo.available`
- `resumo.package_not_ingested`
- `resumo.source_member_missing`
- `resumo.source_member_empty`
- `resumo.promotion_missing`
- `resumo.not_promoted`
- `resumo.unsupported_dataset`
- `dados[].ano`
- `dados[].dataset`
- `dados[].endpoint`
- `dados[].member_name`
- `dados[].row_kind`
- `dados[].destino_promovido`
- `dados[].source_package_seen`
- `dados[].source_member_exists`
- `dados[].source_member_row_count`
- `dados[].member_ingested`
- `dados[].promoted_rows`
- `dados[].endpoint_available`
- `dados[].diagnosis_code`
- `dados[].diagnosis_message`
- `dados[].latest_ingestion_run_id`
- `dados[].latest_execucao_id`

### Códigos estáveis

- `AVAILABLE`
- `PACKAGE_NOT_INGESTED`
- `SOURCE_MEMBER_MISSING`
- `SOURCE_MEMBER_EMPTY`
- `PROMOTION_MISSING`
- `NOT_PROMOTED`
- `UNSUPPORTED_DATASET`

### Leitura recomendada pelo frontend

- quando uma tela de FRE receber `total=0` em um endpoint tematico, chamar `/fre/datasets/disponibilidade` com o mesmo `ano` e o `dataset` correspondente
- se `diagnosis_code=SOURCE_MEMBER_MISSING`, apresentar que a CVM nao publicou ou o sistema nao indexou aquele CSV membro no ZIP conhecido
- se `diagnosis_code=PROMOTION_MISSING`, tratar como problema operacional de ingestao/promocao e oferecer reprocessamento do membro
- se `diagnosis_code=AVAILABLE`, o endpoint tematico deve retornar dados para o ano; divergencia entre os dois contratos deve ser tratada como bug
- para datasets historicos ou esparsos de valores mobiliarios/tesouraria, usar o diagnostico antes de concluir que o endpoint e inutil

## 2026-07-02 - Coverage e diagnostico de lacunas analiticas

### Endpoints novos

- `GET /analise/companhias/{codigo_cvm}/coverage`
- `GET /analise/companhias/{codigo_cvm}/series/diagnostico`
- `POST /analise/materializacoes/companhias/{codigo_cvm}/repair`

### Endpoints estendidos

- `GET /analise/companhias/{codigo_cvm}`
- `GET /analise/materializacoes/companhias/{codigo_cvm}/status`

### Comportamento entregue

- `/coverage` retorna uma matriz por periodo cruzando dado bruto, contexto canonico, fatos canonicos e ultima execucao de materializacao
- `/coverage` passa a distinguir `has_raw_data`, `has_canonical_context`, `has_canonical_facts`, `has_materialized_metrics`, `has_series`, `metrics_count` e `unavailable_count`
- `/coverage` aceita `periodicidade`, `base_periodo` e `horizonte_anos` para alinhar a mesma janela usada por `/series`
- `/series` passa a aplicar `horizonte_anos` por períodos distintos, não por quantidade de observações; quando `/coverage` indica `has_series=true` e `metrics_count>0`, os fatos materializados do mesmo período entram em `/series` para os mesmos filtros
- `/series/diagnostico` usa os mesmos filtros de `/series`, mas retorna periodos candidatos, periodos retornados, periodos rejeitados, status completo do pipeline e motivos de indisponibilidade por metrica
- cada item de `rejected_periods` passa a incluir `has_raw_data`, `has_canonical_context`, `has_canonical_facts`, `has_materialized_metrics`, `materialization_status`, `materialization_execution_id`, `latest_execution_id`, `metrics_count`, `unavailable_count` e `metric_reasons`
- cada item de `metric_reasons` inclui `metric_id`, `reason_code`, `reason_message`, `layer`, `remediation_code` e `remediation_message`
- reason codes estaveis: `RAW_DATA_MISSING`, `CANONICAL_CONTEXT_MISSING`, `CANONICAL_FACTS_MISSING`, `MATERIALIZATION_MISSING`, `MATERIALIZATION_PENDING`, `MATERIALIZATION_RUNNING`, `MATERIALIZATION_FAILED`, `SCOPE_MISMATCH`, `PERIODICITY_MISMATCH`, `BASE_PERIOD_MISMATCH`, `METRIC_MAPPING_MISSING`, `METRIC_INPUT_ACCOUNT_MISSING`, `METRIC_CALCULATION_UNAVAILABLE`, `INSUFFICIENT_SERIES_POINTS`
- remediation codes estaveis: `INGEST_SOURCE`, `RUN_MATERIALIZATION`, `WAIT_MATERIALIZATION`, `REBUILD_CANONICAL_CONTEXT`, `FIX_METRIC_MAPPING`, `CHANGE_SCOPE`, `CHANGE_PERIODICITY`, `CHANGE_BASE_PERIOD`, `SELECT_DIFFERENT_METRIC`
- `/analise/materializacoes/companhias/{codigo_cvm}/repair` cria uma campanha `manual_repair` focada por companhia, escopo e periodos; `metricas` valida/explica a solicitacao, mas a recomposicao real continua por companhia/escopo/janela
- o manifesto passa a incluir `periodos_disponiveis_por_metrica`, com `metric_id` e `period_ids`, para a UI decidir se um grafico pode existir sem chamar `/series`
- o status de materializacao por companhia passa a incluir `periodos_detalhe`
- cada item de `anos` no status de materializacao passa a incluir `period_id`, `has_context_revision`, `has_fact_revision`, `metrics_count` e `unavailable_count`

### Leitura recomendada pelo frontend

- usar `/coverage` para explicar diferenca entre dado bruto existente e camada canonica ausente
- usar `/series/diagnostico` quando um grafico tiver poucos pontos ou nenhum ponto
- nao consultar endpoints brutos DFP/ITR para explicar gaps de grafico; a explicacao canonica deve vir de `/coverage` e `/series/diagnostico`
- quando `metric_reasons[].remediation_code=RUN_MATERIALIZATION`, oferecer acao operacional baseada em `POST /analise/materializacoes/companhias/{codigo_cvm}/repair`
- se `/repair` retornar `NO_MISSING_METRICS` para o mesmo período/métrica/escopo, `/series/diagnostico` não deve recomendar `RUN_MATERIALIZATION`; se houver exclusão por filtro, o motivo vem na camada `filter`
- exemplo de mensagem: `FY2023 tem dado bruto DFP, mas nao tem fatos canonicos para EBITDA e lucro_liquido. Execute repair/materializacao para codigo_cvm=9512, escopo=consolidated, period_id=FY2023.`
- usar `periodos_disponiveis_por_metrica` no manifesto para habilitar/desabilitar secoes de grafico sem consultas extras
- usar `periodos_detalhe` no status de materializacao para mostrar se a lacuna esta em contexto canonico, fatos canonicos ou indisponibilidade de metrica

## 2026-07-02 - Status de materializacao por companhia

### Endpoint novo

- `GET /analise/materializacoes/companhias/{codigo_cvm}/status`

### Comportamento entregue

- o backend passa a expor um snapshot direto para telas de companhia consultarem a materializacao de um `codigo_cvm` em um `escopo`
- o endpoint combina revisao canonica atual, ultima execucao conhecida e eventual item ativo ou pendente de campanha
- `anos` traz status por ano fiscal anual `FY` quando ha revisao canonica
- `dados`, `periodos` e `materializacoes` sao aliases de `anos` para consumidores desacoplados
- `status_por_ano` fornece o mesmo conteudo indexado por ano fiscal
- quando ainda nao ha revisao canonica, o backend tenta inferir o ano por `active_item.invalidated_from` ou pela ultima execucao; se nao houver dado suficiente, retorna `status=missing` e `anos=[]`

### Campos principais

- `codigo_cvm`
- `escopo`
- `status`
- `coverage_complete`
- `latest_execution`
- `active_item`
- `anos`
- `dados`
- `periodos`
- `materializacoes`
- `status_por_ano`
- `generated_at`
- `updated_at`

### Leitura recomendada pelo frontend

- para o painel de detalhe da companhia, consumir este endpoint em vez de derivar estado a partir de `/analise/materializacoes`
- usar `anos` ou `status_por_ano` para renderizar indicadores por ano
- tratar `pending`, `queued` e `running` como trabalho aceito ou em processamento
- tratar `missing` como ausencia de materializacao conhecida para o escopo consultado

## 2026-07-01 - Disparo de ingestao passa a acionar o gate de materializacao imediatamente

### Endpoints e superficies com impacto operacional visivel

- `POST /ingestion/sincronizacoes/cadastro`
- `POST /ingestion/sincronizacoes/dfp/{ano}`
- `POST /ingestion/sincronizacoes/itr/{ano}`
- `POST /ingestion/sincronizacoes/fre/{ano}`
- `POST /ingestion/sincronizacoes/fca/{ano}`
- `POST /ingestion/sincronizacoes/ipe/{ano}`
- `POST /ingestion/sincronizacoes/vlmo/{ano}`
- `POST /ingestion/sincronizacoes/cgvn/{ano}`
- `POST /ingestion/sincronizacoes/tudo/{ano}`
- `POST /ingestion/sincronizacoes/reprocessar-arquivo`
- `GET /ingestion/sincronizacoes`
- `GET /ingestion/operations`
- `GET /analise/materializacoes/monitoramento`
- `GET /analise/materializacoes/controle`

### Mudanca de comportamento

- os endpoints de disparo de ingestao agora persistem `ExecucaoSincronizacao.status=agendada` antes de publicar a task Celery
- o `id_tarefa` retornado pela API e o mesmo valor persistido no banco e enviado ao Celery
- em `POST /ingestion/sincronizacoes/tudo/{ano}`, a API publica apenas `cadastro` no request HTTP; as fontes anuais ja registradas sao publicadas pelo worker quando `cadastro` termina com sucesso, `sem_alteracao` ou `skipped`
- o gate automatico de materializacao passa a considerar `agendada`, `em_execucao` e `aguardando_ingestao` como bloqueadores
- estados finais como `sucesso`, `sem_alteracao`, `skipped`, `falha` e `cancelada` continuam sem bloquear o gate
- quando uma ingestao e disparada durante materializacao, a UI deve esperar `gate.status=red` com `reason_code=INGESTION_ACTIVE` mesmo antes do worker iniciar a task
- `GET /analise/materializacoes/monitoramento` tolera falha/timeout de inspeção Celery e limita a deteccao detalhada de campanhas pendentes recuperaveis pela janela operacional de recovery

### Leitura recomendada pelo frontend

- apos disparar uma sincronizacao, usar `id_tarefa` para correlacionar a linha em `GET /ingestion/sincronizacoes`
- quando `gate.status=red`, pausar expectativas de progresso de novas campanhas/chunks de materializacao
- tratar execucoes `agendada` como trabalho aceito e aguardando worker, nao como chamada perdida

## 2026-06-30 - Direct path financeiro expoe fases e contadores mais precisos para DFP/ITR

### Endpoints e superficies com impacto operacional visivel

- `GET /ingestion/runs`
- `GET /ingestion/runs/{run_id}`
- `GET /ingestion/runs/{run_id}/phases`
- `GET /ingestion/runs/{run_id}/members`
- `GET /ingestion/operations`
- `POST /ingestion/runs/{run_id}/cleanup-transient-state`

### Mudanca de comportamento

- members financeiros DFP/ITR passam a reportar fases especificas: `profile`, `normalize_artifact`, `load_typed_staging`, `promote`, `reconcile` e `complete`
- linhas validas de DFP/ITR nao sao persistidas em `ingestion_rows`; a UI deve usar fases, counters e snapshots de artifacts para progresso operacional
- `quality_summary` e `metrics` podem incluir `rows_read`, `rows_normalized`, `rows_loaded_to_stage`, `rows_reconciled_deleted`, `typed_stage_rows_loaded`, `typed_stage_bytes_loaded`, `typed_stage_rows_replaced`, `typed_stage_rows_purged` e `typed_stage_copy_loads`
- a coordenacao de ZIP financeiro limita members ativos por pai, entao uma run ITR/DFP pode permanecer em execucao com poucos filhos ativos por vez; isso e esperado e reduz pressao no worker/banco
- as filas de ingestion ficam separadas em `ingestion` e `ingestion_control`; materializacao permanece em `analise_materializacao`
- novo endpoint administrativo `POST /ingestion/runs/{run_id}/cleanup-transient-state` limpa staging transitorio de run `cancelada` ou `falha`, fecha fases/execucoes presas e retorna contadores do que foi removido

### Leitura recomendada pelo frontend

- para progresso de ITR/DFP, priorizar `GET /ingestion/runs/{run_id}/phases` e os counters de `quality_summary`
- para tela de filhos/members, tratar filhos aguardando como fila pendente normal quando a janela ativa do pai estiver cheia
- para diagnostico de stuck, considerar `heartbeat_at` e evolucao dos counters da fase atual, nao apenas o status `em_execucao`
- oferecer limpeza transitoria apenas para operadores e apenas depois de cancelamento/falha, pois o endpoint prepara a run para reconstrução a partir dos artifacts/dados remotos

## 2026-06-30 - Snapshots operacionais de ingestao passam a expor ponteiros duraveis para artifacts locais

### Endpoints e superficies com impacto operacional visivel

- `GET /ingestion/runs`
- `GET /ingestion/runs/{run_id}`

### Mudanca de comportamento

- `artifact_snapshot` passa a expor `storage_uri`, `storage_role`, `storage_content_type` e `storage_size_bytes` quando a run persistiu o artifact local correspondente
- `member_snapshot_summary.members[]` passa a poder expor `raw_artifact_uri`, `raw_artifact_content_type`, `raw_artifact_size_bytes`, `normalized_artifact_uri`, `normalized_artifact_format`, `normalized_artifact_content_sha256` e `normalized_artifact_size_bytes`
- esses campos tornam explicito, no contrato da API, qual artifact bruto foi usado no replay e qual artifact normalizado foi produzido para staging e promocao

### Leitura recomendada pelo frontend

- para drill-down operacional de run, usar `artifact_snapshot.storage_uri` como ponteiro primario do artifact persistido da run
- para troubleshooting de member, usar `member_snapshot_summary.members[].raw_artifact_uri` para replay bruto e `member_snapshot_summary.members[].normalized_artifact_uri` para rastrear o artifact que alimentou o staging tipado
- a mudanca e aditiva; consumidores que ignoram esses campos continuam compativeis

## 2026-06-30 - Ingestao ganha recovery sweep para runs stale e `next_action=recover` em falhas recuperaveis

### Endpoints e superficies com impacto operacional visivel

- `GET /ingestion/runs`
- `GET /ingestion/runs/{run_id}`
- `GET /ingestion/sincronizacoes`
- `GET /ingestion/sincronizacoes/{id_execucao}`

### Mudanca de comportamento

- o backend passa a executar recovery sweep periodico sobre fases de ingestao com heartbeat stale
- quando o sweep encontra run presa sem cancelamento pendente, a run pode sair de `state=stale` para `state=failed`, mas com `last_error.retryable=true` e `next_action=recover`
- quando o sweep encontra cancelamento propagado em uma run stale, ele conclui o cancelamento e estabiliza o estado final como `cancelled`
- `next_action=recover` deixa de significar apenas `state=stale`; agora tambem cobre falha recuperavel marcada pelo sweep

### Leitura recomendada pelo frontend

- usar `next_action` como sinal primario de recuperacao administrativa, em vez de depender apenas de `state=stale`
- quando `state=failed` e `last_error.retryable=true`, oferecer a mesma acao de recuperacao usada para stale
- para troubleshooting fino, ler `liveness`, `last_error` e `cancellation` em conjunto

## 2026-06-30 - Ingestao expande telemetria de staging tipado financeiro no resumo operacional

### Endpoints e superficies com impacto operacional visivel

- `GET /ingestion/runs`
- `GET /ingestion/runs/{run_id}`
- `GET /ingestion/sincronizacoes`
- `GET /ingestion/sincronizacoes/{id_execucao}`

### Mudanca de comportamento

- o backend passa a expor no `quality_summary` e no `progress` das runs os sinais `typed_stage_rows_loaded`, `typed_stage_bytes_loaded`, `typed_stage_rows_replaced`, `typed_stage_rows_purged` e `typed_stage_copy_loads`
- esses campos permitem separar custo de carga no staging tipado, recarga de member e limpeza pos-promocao sem depender de logs de worker
- o staging tipado financeiro passa a ser purgado explicitamente ao final do processamento do member, mantendo replay baseado em artifact normalizado e reduzindo residuo operacional

### Leitura recomendada pelo frontend

- para cards de progresso por run: ler `progress.typed_stage_rows_loaded`, `progress.typed_stage_bytes_loaded` e `progress.typed_stage_copy_loads`
- para troubleshooting de custo ou loops de recarga: ler `quality_summary.typed_stage_rows_replaced` e `quality_summary.typed_stage_rows_purged`
- para consumidores que ja usam `quality_summary`, a mudanca e aditiva e nao exige remocao de campos antigos

## 2026-06-30 - Ingestao ganha inventario por member, snapshot consolidado de operacao e acoes diretas por run

### Endpoints e superficies com impacto operacional visivel

- `GET /ingestion/runs/{run_id}/members`
- `GET /ingestion/operations`
- `POST /ingestion/runs/{run_id}/cancel`
- `POST /ingestion/runs/{run_id}/members/{member_id}/cancel`
- `POST /ingestion/runs/{run_id}/recover`

### Mudanca de comportamento

- o backend passa a expor inventario paginado de members por run, com `member_name`, `schema_status`, `lifecycle_status`, `delivery_total`, `quarantine_total`, `state` e `links`
- consumidores desacoplados agora podem ler `GET /ingestion/operations` para obter um snapshot unico de runs ativas, runs recuperaveis, cancelamentos, sinais de fila Celery e estado do gate de materializacao
- cancelamento direto por `run_id` deixa de exigir descoberta previa de `id_execucao`
- cancelamento direto por `member_id` permite interromper apenas o CSV alvo quando existir execucao filha correspondente
- recuperacao administrativa de run (`POST /ingestion/runs/{run_id}/recover`) reaplica o replay completo da run quando ela estiver `stale` ou com erro recuperavel

### Leitura recomendada pelo frontend

- para tabela de ZIP/member: usar `GET /ingestion/runs/{run_id}/members`
- para toolbar operacional global: usar `GET /ingestion/operations`
- para acao de parar ZIP: usar `POST /ingestion/runs/{run_id}/cancel`
- para acao de parar CSV individual: usar `POST /ingestion/runs/{run_id}/members/{member_id}/cancel`
- quando `next_action=recover` em uma run e a UI optar por acao automatizada de operador, usar `POST /ingestion/runs/{run_id}/recover`

## 2026-06-30 - Ingestao passa a expor estado operacional agregado e timeline de fases

### Endpoints e superficies com impacto operacional visivel

- `GET /ingestion/sincronizacoes`
- `GET /ingestion/sincronizacoes/{id_execucao}`
- `GET /ingestion/runs`
- `GET /ingestion/runs/{run_id}`
- `GET /ingestion/runs/{run_id}/phases`
- `POST /ingestion/sincronizacoes/cancelar`

### Mudanca de comportamento

- execucoes administrativas e runs tecnicas passam a expor `state`, `liveness`, `blocking`, `cancellation`, `last_error`, `next_action` e `links`
- `state` deixa explicito se o escopo esta `queued`, `waiting`, `running`, `stale`, `succeeded`, `skipped`, `failed` ou `cancelled`
- `liveness` passa a refletir heartbeat, owner do lease, task ativa e classificacao `is_stale`, evitando depender de logs para diagnostico de run presa
- `blocking` resume por que a execucao esta parada ou aguardando, com codigos como `queued`, `awaiting_ingestion`, `stale` e `manual_cancel`
- `cancellation` passa a refletir o ultimo pedido de cancelamento persistido, inclusive `requested`, `propagated` e `completed`
- o backend agora persiste a timeline operacional de fases da run e a expõe em `GET /ingestion/runs/{run_id}/phases`

### Leitura recomendada pelo frontend

- para listagem operacional: consumir `GET /ingestion/runs` e `GET /ingestion/sincronizacoes`
- para detalhe de run: consumir `GET /ingestion/runs/{run_id}` e `GET /ingestion/runs/{run_id}/phases`
- para detalhe de execucao ZIP/member: consumir `GET /ingestion/sincronizacoes/{id_execucao}`
- quando `state=stale`, tratar `next_action=recover` como sinal de recuperacao administrativa ou investigacao operacional
- quando `status=aguardando_ingestao`, tratar `blocking.reason_code=awaiting_ingestion` como espera normal da fase 2

## 2026-06-29 - Gate de materializacao passa a bloquear tambem o despacho e o inicio de tasks

### Endpoints e superficies com impacto operacional visivel

- `GET /analise/materializacoes/monitoramento`
- `GET /analise/materializacoes/controle`
- `POST /analise/materializacoes/controle/pause`
- `POST /analise/materializacoes/controle/resume`
- campanhas automaticas de materializacao disparadas por pos-ingestao

### Mudanca de comportamento

- o gate de materializacao deixa de atuar apenas dentro da execucao da campanha e passa a bloquear tambem o enfileiramento do dispatcher, o reenfileiramento de campanhas e o inicio de chunks
- quando o gate esta `red`, campanhas podem continuar existindo em `pending`, mas novas tasks de dispatcher/campanha/chunk nao devem entrar em execucao efetiva
- a task direta de materializacao por companhia tambem passa a respeitar o gate antes de iniciar trabalho
- o roteamento Celery de ingestao e materializacao fica explicito: ingestao nas filas `ingestion` e `ingestion_control`, materializacao na fila dedicada `analise_materializacao`

## 2026-06-29 - Worker de replay de member reduz footprint por chunk

### Superficies com impacto operacional visivel

- `POST /ingestion/sincronizacoes/reprocessar-arquivo`
- `GET /ingestion/sincronizacoes`
- `GET /ingestion/sincronizacoes/{id_execucao}`

### Mudanca de comportamento

- o worker de replay de member deixa de materializar todos os chunks restantes de `fre` em memoria de uma vez
- a leitura de `ingestion_rows` por chunk passa a carregar apenas os campos minimos necessarios ao promote e expunge os rows processados da sessao antes de seguir para o proximo chunk
- isso reduz crescimento do identity map por member e diminui o risco de `SIGKILL` em workers durante promote de CSVs volumosos

## 2026-06-27 - Replay de member deixa de reconstruir estado cumulativo do ano

### Superficies com impacto operacional visivel

- `POST /ingestion/sincronizacoes/reprocessar-arquivo`
- `GET /ingestion/sincronizacoes`
- `GET /ingestion/sincronizacoes/{id_execucao}`

### Mudanca de comportamento

- o replay de member isolado para `dfp`, `itr`, `fre` e `fca` deixa de reconstruir em memoria o historico completo de staging de siblings ja processados no mesmo ano
- a task passa a semear a resolucao por cabecalho a partir das tabelas canonicas de documentos ja promovidos, com footprint por task limitado e previsivel
- isso reduz o risco de degradacao progressiva, `SIGKILL` por pressao de memoria e reruns interminaveis do mesmo CSV durante reprocessamentos seletivos

## 2026-06-26 - Gate de materializacao bloqueia apenas ingestao em execucao

### Endpoints com ajuste operacional visivel

- `GET /analise/materializacoes/monitoramento`
- `GET /analise/materializacoes/controle`
- `POST /analise/materializacoes/controle/resume`

### Mudanca de comportamento

- o admission gate da materializacao deixa de considerar execucoes apenas `agendada` ou `cancelada` como bloqueadoras
- somente execucoes de ingestao realmente em `em_execucao` mantem o gate em `red` por `INGESTION_ACTIVE`
- com isso, telas operacionais deixam de exibir bloqueio vermelho indevido quando nao ha ingestao rodando de fato

## 2026-06-26 - Reprocessamento seletivo aceita nomes de arquivos com maiusculas

### Endpoint com correcao de validacao

- `POST /ingestion/sincronizacoes/reprocessar-arquivo`

### Mudanca de comportamento

- o backend agora valida `arquivo` de forma case-insensitive no reprocessamento seletivo
- nomes de members CVM com siglas em maiusculas, como `BPA`, `BPP`, `BPR`, `DRE`, `DVA` e similares, deixam de falhar com `422 Unprocessable Entity`
- o backend passa a preservar o nome canonico do arquivo ao persistir a execucao filha e ao despachar a task de member; o valor nao e mais regravado em minusculas
- nao houve mudanca de payload nem de shape da resposta; a correcao e apenas de aceitacao do nome informado

## 2026-06-26 - Rerun anual de ingestion reaproveita members bem-sucedidos de execucao pai falhada

### Endpoints com semantica operacional atualizada

- `POST /ingestion/sincronizacoes/dfp/{ano}`
- `POST /ingestion/sincronizacoes/itr/{ano}`
- `POST /ingestion/sincronizacoes/fre/{ano}`
- `POST /ingestion/sincronizacoes/fca/{ano}`
- `POST /ingestion/sincronizacoes/ipe/{ano}`
- `POST /ingestion/sincronizacoes/vlmo/{ano}`
- `POST /ingestion/sincronizacoes/cgvn/{ano}`
- `POST /ingestion/sincronizacoes/tudo/{ano}`
- `POST /ingestion/sincronizacoes/reprocessar-arquivo`
- `GET /ingestion/runs`
- `GET /ingestion/runs/{run_id}`

### Mudanca de comportamento

- um rerun anual da mesma fonte/ano agora funciona como rerun de recuperacao
- se a execucao anual anterior falhou, members que ja tinham sido concluídos com sucesso continuam elegiveis para reaproveitamento por `member_sha256`
- o rerun passa a reprocessar apenas members falhados, ausentes, interrompidos ou com SHA alterado
- `force_reimport=true` continua sendo o override explicito para reprocessar tudo
- `/ingestion/sincronizacoes/reprocessar-arquivo` permanece para recuperacao cirurgica, mas nao e mais o caminho normal exigido para falha parcial em ZIP anual

### Leitura recomendada pelo frontend

Para qualquer tela que mostre uma run anual:

1. ler `GET /ingestion/runs` para listagem, cards e badges resumidos
2. ler `GET /ingestion/runs/{run_id}` para detalhe operacional
3. tratar `quality_summary` como fonte principal de contadores
4. tratar `member_snapshot_summary` como inventario duravel por member
5. tratar `lifecycle_decision` como explicacao compacta da decisao de reaproveitamento

### Campos novos ou agora operacionalmente relevantes

#### Em `quality_summary`

- `members_reused_from_previous`
- `members_reused_from_failed_parent`
- `members_reprocessed`
- `members_processados`
- `members_skipped`

#### Em `lifecycle_decision`

- `members_skipped_by_sha`
- `members_processed`
- `members_reused_from_previous`
- `members_reused_from_failed_parent`

#### Em `member_snapshot_summary`

- `by_status.processed`
- `by_status.member_skipped`
- `by_schema_status.ok`
- `by_schema_status.reused`
- `members[]`

### Semantica exata para UI

#### `quality_summary.members_reprocessed`

- representa quantos members realmente voltaram para o fluxo `stage -> promote -> reconcile`
- este e o numero correto para mostrar como "members executados neste rerun"
- nao deve ser somado com `members_reused_from_previous` para representar falha; o reaproveitamento e comportamento esperado

#### `quality_summary.members_reused_from_previous`

- representa quantos members foram reaproveitados por igualdade de `member_sha256`
- este e o numero correto para mostrar como "members reaproveitados" ou "members pulados por igualdade"
- pode incluir reaproveitamento vindo de uma run anual anterior bem-sucedida ou falha

#### `quality_summary.members_reused_from_failed_parent`

- representa o subconjunto de `members_reused_from_previous` cuja execucao anual pai anterior terminou em `falha`
- use este campo para explicar o caso operacional que motivou a mudanca: rerun anual apos falha parcial
- este campo nao substitui `members_reused_from_previous`; ele apenas detalha sua origem

#### `quality_summary.members_processados`

- continua significando members que entraram no fluxo normal da run atual
- em reruns de recuperacao, tende a acompanhar `members_reprocessed`
- para frontend novo, prefira exibir `members_reprocessed` como label principal e manter `members_processados` como compatibilidade/apoio

#### `quality_summary.members_skipped`

- continua sendo o total de members encerrados como `skipped` nesta run
- inclui principalmente skip por igualdade
- para explicar a causa do skip, o frontend deve cruzar com `lifecycle_decision.members_skipped_by_sha` e `member_snapshot_summary.by_schema_status.reused`

#### `lifecycle_decision.members_skipped_by_sha`

- resumo compacto da decisao de lifecycle
- serve bem para badges pequenos e listagens
- para drill-down por member, nao use sozinho; complemente com `member_snapshot_summary`

#### `member_snapshot_summary.by_status.member_skipped`

- inventario duravel por status de member
- e o melhor campo para tabelas por member e dashboards que precisem mostrar distribuicao por status

#### `member_snapshot_summary.by_schema_status.reused`

- identifica members reaproveitados por `member_sha256`
- em telas detalhadas, pode ser apresentado como motivo tecnico do skip

### Exemplo de leitura de uma run de recuperacao

Se uma resposta vier com:

- `quality_summary.members_total = 19`
- `quality_summary.members_reprocessed = 3`
- `quality_summary.members_reused_from_previous = 16`
- `quality_summary.members_reused_from_failed_parent = 16`

o frontend deve comunicar algo como:

- "19 members avaliados"
- "3 members reprocessados neste rerun"
- "16 members reaproveitados por igualdade"
- "os 16 reaproveitados vieram de members bem-sucedidos de uma execucao anual anterior que terminou em falha"

### O que muda no comportamento de botoes e fluxos

#### Fluxo recomendado para falha parcial em ZIP anual

- manter o botao normal de rerun anual
- nao forcar o operador a escolher manualmente os CSVs que falharam
- apos o rerun, mostrar no detalhe da run quantos members foram reaproveitados e quantos realmente rodaram

#### Fluxo recomendado para `/ingestion/sincronizacoes/reprocessar-arquivo`

- manter como acao especializada
- usar quando o operador quer agir sobre um member/arquivo especifico
- nao sugerir esse endpoint como fluxo principal para "3 arquivos falharam em 19", porque o rerun anual agora ja resolve isso de forma inteligente

### Impacto esperado no frontend

- telas operacionais de runs devem diferenciar members reaproveitados de members efetivamente reprocessados
- badges ou resumos de recuperacao podem usar `members_reused_from_failed_parent` para explicar por que um rerun anual nao rodou todos os CSVs novamente
- o frontend deve continuar tratando `/ingestion/sincronizacoes/reprocessar-arquivo` como acao especializada, nao como fluxo padrao para recuperar falha parcial em ZIP anual
- tabelas detalhadas podem mostrar:
  - status da run
  - total de members
  - members reprocessados
  - members reaproveitados
  - members reaproveitados de pai falhado
  - members skipped

### Compatibilidade

- nao houve remocao de endpoint
- nao houve quebra de rota
- a mudanca e de semantica operacional e de campos resumidos que agora devem ser priorizados pela UI
- clientes antigos continuam funcionando, mas nao aproveitam a nova explicacao de recuperacao se ignorarem os novos campos

## 2026-06-25 - Updates Service usa baseline canônico de members para cadastro e demais fontes

### Endpoints com semântica corrigida

- `GET /updates/pending/{id}`
- `GET /updates/pending/{id}/members`

### Mudança de comportamento

- a análise detalhada de updates passa a priorizar o baseline canônico de lifecycle (`SourceMemberSnapshot`) da última run bem-sucedida
- `IngestionFileMember` permanece apenas como fallback de compatibilidade quando o snapshot canônico ainda não existir
- o fluxo de `cadastro` agora persiste o mesmo baseline estrutural de members já usado nas fontes anuais em ZIP

### Impacto esperado no frontend

- redução de falsos `added` em updates de `cadastro`
- maior confiabilidade em `change_summary.members_added`, `members_modified` e no detalhamento retornado por `/updates/pending/{id}/members`
- members removidos passam a preservar metadados anteriores corretos no payload de comparação

## 2026-06-25 - Autorizacao consistente para operacoes delegadas de materializacao

### Endpoints impactados

- `GET /auth/me`
- `GET /usuarios`
- `GET /usuarios/{usuario_id}`
- `POST /usuarios`
- `PATCH /usuarios/{usuario_id}`
- `POST /analise/materializacoes/campanhas/{campanha_id}/reativar`
- `POST /analise/materializacoes/recuperacao/trigger`

### Mudanca de autorizacao

- os endpoints delegados de recuperacao da materializacao deixam de usar token dedicado
- a autorizacao agora aceita:
  - token de sistema
  - usuario com `is_admin=true`
  - usuario com `pode_operar_materializacao=true`

### Campos novos em contratos de usuario

- `pode_operar_materializacao` em:
  - `GET /auth/me`
  - itens de `GET /usuarios`
  - `GET /usuarios/{usuario_id}`
  - resposta de `POST /usuarios`
  - resposta de `PATCH /usuarios/{usuario_id}`
  - payloads de `POST /usuarios`
  - payloads de `PATCH /usuarios/{usuario_id}`

### Impacto esperado no frontend

- telas administrativas podem conceder ou revogar a capacidade operacional de materializacao sem promover o usuario a admin
- o frontend pode usar `GET /auth/me` para habilitar ou ocultar acoes de reativacao e sweep sem depender de configuracao externa
- clientes que usavam token dedicado para os endpoints delegados devem migrar para login de usuario ou token de sistema
- `is_admin` continua implicando acesso operacional, mas a UI nao precisa mais acoplar retry de materializacao a perfil administrativo amplo

## 2026-06-25 - Self-healing delegado para materializacao presa

### Endpoints novos

- `POST /analise/materializacoes/campanhas/{campanha_id}/reativar`
- `POST /analise/materializacoes/recuperacao/trigger`

### Modelo de autenticacao

- os endpoints acima usam o mesmo modelo geral da API
- autorizacao valida token de sistema, usuario admin ou usuario com `pode_operar_materializacao=true`

### Campos novos em `/analise/materializacoes/monitoramento`

- `recoverable_pending_campaigns`
- `undispatched_stuck_campaigns`
- `oldest_undispatched_campaign_created_at`
- `oldest_undispatched_campaign_elapsed_seconds`
- `recoverable_campaign_ids`
- `last_pending_recovery_sweep_at`
- `last_pending_recovery_sweep_summary`
- `pending_recovery_active_tasks`

### Campos novos em `campaigns[]`

- `recovery_state`
- `last_recovery_check_at`
- `last_recovery_action`
- `last_recovery_reason_code`

### Contrato de resposta dos endpoints delegados

- `status`: `triggered`, `recovered`, `noop` ou `rejected`
- `reason_code`: um entre `PENDING_UNDISPATCHED`, `STALE_CHUNK`, `WAITING_FOR_GATE`, `WAITING_FOR_SLOT`, `CHUNK_IN_PROGRESS`, `NO_PENDING_ITEMS`, `CAMPAIGN_NOT_FOUND`, `NOT_PENDING`, `PENDING_RECOVERY_DISABLED`
- `affected_campaigns`
- `requeued_campaigns`
- `recovered_chunks`
- `recovered_items`
- `dispatcher_enqueued`
- `triggered_at`

Campos adicionais do sweep global:

- `scanned_campaigns`
- `recoverable_campaigns`

### Semantica operacional atual

- `PENDING_UNDISPATCHED` representa campanha pendente com itens pendentes, sem chunk ativo, sem execucao canônica `running` e sem bloqueio operacional explícito
- `STALE_CHUNK` continua significando campanha com chunk stale ou recuperável
- quando o worker de campanha encontra chunks stale ativos, ele tenta recuperar e reenfileirar inline antes de permanecer em espera operacional
- quando uma campanha e efetivamente reativada ou reenfileirada, o backend a registra temporariamente como `requeued`; durante essa janela curta ela sai de `recoverable_pending_campaigns` e de `recoverable_campaign_ids`
- a reativacao delegada nao ignora gate vermelho, nao ignora saturacao de slots e nao interrompe chunk vivo
- o trigger global executa apenas uma varredura limitada, respeitando os limites configurados de sweep e reenfileiramento
- o backend agora persiste o resumo do ultimo sweep automatico, usado pelo monitoramento

### Impacto esperado no frontend

- paineis operacionais podem oferecer acao de retry sem exigir acesso administrativo amplo
- campanhas pendentes agora podem ser distinguidas entre bloqueadas, recuperaveis e efetivamente presas
- a UI deve tratar `noop` como resposta operacional válida, nao como erro tecnico
- `recoverable_campaign_ids` e `campaigns[].recovery_state` passam a ser os sinais recomendados para habilitar botao de reativacao
- campanhas marcadas como `requeued` nao devem continuar sendo exibidas pela UI como "ainda recuperaveis agora"; elas ja estao em janela de retry em transito

### Guia rapido de uso dos endpoints

- `POST /analise/materializacoes/campanhas/{campanha_id}/reativar`
  - retry operacional suportado para uma campanha conhecida
- `POST /analise/materializacoes/recuperacao/trigger`
  - sweep limitado para encontrar e recuperar campanhas pendentes elegiveis
- `POST /analise/materializacoes/recuperar-stale`
  - operacao administrativa de baixo nivel para recuperar stale em lote
- `POST /analise/materializacoes/campanhas/{campanha_id}/recuperar`
  - operacao administrativa de baixo nivel para recuperar stale em uma campanha especifica

## 2026-06-24 - Exclusao padrao de companhias canceladas na materializacao

### Superficie impactada

- comportamento operacional de campanhas de materializacao
- `GET /analise/materializacoes`
- `GET /analise/materializacoes/{execucao_id}`
- `GET /analise/materializacoes/monitoramento`

### Semantica operacional atual

- campanhas automaticas e fluxos padrao de materializacao nao incluem companhias com `situacao_registro=CANCELADA`
- a materializacao pontual de uma companhia cancelada continua possivel apenas com override explicito no disparo operacional
- quando uma companhia cancelada for disparada sem esse override, o backend pode registrar uma execucao concluida sem revisoes, usando sinalizacao de skip operacional no `summary`

### Impacto esperado no frontend

- paineis operacionais passam a observar menos itens/campanhas originados de companhias canceladas
- detalhamento de execucao deve tolerar `summary.skipped_reason=COMPANHIA_CANCELADA` sem tratar isso como falha tecnica
- contagens e previsoes de backlog de materializacao deixam de considerar canceladas por padrao

## 2026-06-24 - Materializacao incremental com observabilidade expandida

### Endpoints afetados

- `GET /analise/materializacoes`
- `GET /analise/materializacoes/{execucao_id}`
- `GET /analise/materializacoes/monitoramento`

### Novos campos em execucoes de materializacao

- `materialization_mode`: `full` ou `incremental`
- `invalidated_from`: primeira data de conhecimento recomposta quando a execucao e incremental
- `window_total_knowledge_dates`
- `window_processed_knowledge_dates`
- `inserted_context_revisions`
- `inserted_fact_revisions`
- `closed_context_revisions`
- `closed_fact_revisions`
- `deleted_future_context_revisions`
- `deleted_future_fact_revisions`

### Novos campos em `/analise/materializacoes/monitoramento`

- `running_full_executions`
- `running_incremental_executions`
- `lowest_running_invalidated_from`
- `stalled_incremental_execution_ids`
- `running_execution_previews`

### Novos campos em previews de item

- `materialization_mode` em:
  - `running_items_preview`
  - `pending_items_preview`
- `invalidated_from` em:
  - `running_items_preview`
  - `pending_items_preview`

### Semantica operacional atual

- A primeira materializacao de uma companhia/escopo continua podendo ser `full`.
- Materializacoes recorrentes podem ser `incremental`, recomponto apenas o sufixo a partir de `invalidated_from`.
- `progress.total_knowledge_dates` e `progress.processed_knowledge_dates` passam a representar a janela efetivamente processada pela execucao, nao necessariamente toda a historia da companhia.
- O frontend deve usar `materialization_mode`, `invalidated_from` e os contadores de revisao para distinguir refresh historico completo de recomposicao incremental.
- `running_execution_previews` e `stalled_incremental_execution_ids` sao os sinais recomendados para painel operacional e diagnostico de execucoes presas.

## 2026-06-24 - Quarentena aberta por padrão e métricas separadas de histórico

### Ajustes de contrato em `GET /ingestion/quarentena`

- quando `status` não é enviado, a listagem retorna apenas itens `pendente`
- para consultar histórico completo, o frontend deve enviar `status=all`

### Ajustes de contrato em `GET /ingestion/quarentena/resumo`

- quando `status` não é enviado, `total`, `por_erro`, `por_arquivo` e `por_arquivo_e_erro` passam a refletir apenas a fila aberta (`pendente`)
- novos campos:
  - `total_pendentes`
  - `total_resolvidos`
  - `total_historico`
- `por_status` continua trazendo a distribuição histórica sob os filtros contextuais aplicados

### Impacto esperado

- telas de “Fila de Reparos” deixam de exibir itens já resolvidos por padrão
- contadores de “arquivos com erros” deixam de misturar pendências abertas com histórico resolvido
- o frontend passa a ter uma forma explícita de mostrar fila aberta e histórico sem inferência local

## 2026-06-23 - FRE de plano de recompra por classe sem obrigatoriedade de tipo preferencial

### Ajustes de contrato em `GET /fre/plano-recompra-classes-acoes`

- `tipo_classe_acao_preferencial` passa a aceitar `null`
- novo campo `especie_acao`

### Semântica atual

- o backend não trata mais `Tipo_Classe_Acao_Preferencial` como obrigatório para `fre_cia_aberta_plano_recompra_classe_acao`
- quando esse campo vier vazio, a linha continua elegível para ingestão desde que a espécie da ação esteja presente
- a identidade lógica dessa linha passa a considerar `especie_acao` junto do identificador do plano

## 2026-06-24 - Tolerância ampliada para diagnósticos reais de quarentena em FRE e ITR

### Ajustes de comportamento

- `fre_relacao_subordinacao` não exige mais `Nome_Pessoa_Relacionada` para aceitar a linha
- `fre_relacao_subordinacao` passa a aceitar `nome_administrador = null` quando a linha traz a pessoa relacionada e demais sinais materiais válidos
- `fre_relacao_familiar` passa a tolerar linhas da CVM com aspas desbalanceadas em `Cargo_Pessoa_Relacionada`, preservando `tipo_parentesco` e `observacao` nas colunas corretas
- `fre_participacao_sociedade` passa a tratar `CNPJ=0000000000000` como ausente
- o fluxo financeiro (`DFP` e `ITR`) passa a permitir companhia provisória quando a linha tem identidade suficiente, mas a companhia não está no cadastro local

### Impacto esperado

- menos falsos positivos de `normalizacao_invalida: campo_obrigatorio_ausente` em FRE
- `GET /fre/relacoes-subordinacao` pode retornar `nome_administrador: null` para refletir fielmente linhas válidas publicadas pela CVM
- redução de quarentena causada por `ProgramLimitExceeded` quando uma linha de `fre_relacao_familiar` vinha deslocada por aspas malformadas na origem CVM
- eliminação de quarentena para CNPJ zerado usado como placeholder em participações societárias
- redução de `companhia_nao_encontrada` em documentos financeiros válidos da CVM

## 2026-06-23 - Recuperacao automatica de chunks stale na materializacao

### Novos endpoints operacionais

- `POST /analise/materializacoes/recuperar-stale`
- `POST /analise/materializacoes/campanhas/{campanha_id}/recuperar`

### Campos novos em execucoes e previews

- `chunk_execucao_id` em:
  - `GET /analise/materializacoes`
  - `GET /analise/materializacoes/{execucao_id}`
  - `running_items_preview`
  - `pending_items_preview`

### Campos novos em `/analise/materializacoes/monitoramento`

- `recovering_campaigns`
- `queued_chunks`
- `running_chunks`
- `stale_chunks`
- `stale_item_count`
- `stale_chunk_preview`

### Campos novos em resumo de campanha

- `active_chunks`
- `active_chunk_id`
- `active_chunk_lease_expires_at`
- `active_chunk_ids_preview`
- `stale_chunks`
- `wait_reason`

### Semântica operacional atual

- Liveness de chunk não deve mais ser inferido apenas por `running_items`.
- Cada chunk possui lease e heartbeat persistidos.
- Chunks `queued` ou `running` com lease expirado entram no fluxo de recuperação.
- A recuperação devolve itens inacabados para `pending` e preserva itens já concluídos.
- `stale_chunks`, `stale_item_count` e `stale_chunk_preview` passaram a representar apenas stale ainda acionável no snapshot operacional.
- Chunks stale históricos de campanhas já concluídas não devem mais ser tratados pelo frontend como itens bloqueados ou pendências de recuperação.
- A materialização agora distingue concorrência entre campanhas e concorrência de chunks dentro da mesma campanha.
- `ANALISE_MATERIALIZACAO_MAX_ACTIVE_CAMPAIGNS` limita campanhas simultâneas.
- `ANALISE_MATERIALIZACAO_MAX_ACTIVE_CHUNKS_PER_CAMPAIGN` limita chunks simultâneos dentro da mesma campanha.
- `active_chunks` e `active_chunk_ids_preview` devem ser usados quando a UI precisar refletir paralelismo intra-campanha.
- Campanhas em `pending` por gate vermelho não ficam mais se auto-reagendando continuamente.
- A retomada do processamento pendente acontece por dispatcher explícito quando o sistema volta a verde.
- O frontend pode distinguir:
  - campanha progredindo;
  - campanha aguardando gate vermelho;
  - campanha aguardando recuperação de chunk stale.

## 2026-06-23 - Gate de admissao e controle operacional da materializacao

### Novos endpoints operacionais

- `GET /analise/materializacoes/controle`
- `POST /analise/materializacoes/controle/pause`
- `POST /analise/materializacoes/controle/resume`

### Campos novos em `/analise/materializacoes/monitoramento`

- `gate`
- `waiting_for_gate_campaigns`

### Campos principais de `gate`

- `status`: `green` ou `red`
- `reason_code`: `NO_BLOCKERS`, `INGESTION_ACTIVE`, `MANUAL_PAUSE` ou `GATE_DISABLED`
- `gate_enabled`: indica se o gate automático está ativo
- `manual_control`: `auto` ou `paused`
- `manual_reason`: motivo textual da pausa manual, quando houver
- `blocking_ingestions`: quantidade de execuções/runs bloqueadoras
- `pending_ingestions`: quantidade de execuções em `aguardando_ingestao`
- `next_check_at`: próxima rechecagem recomendada enquanto o gate estiver vermelho
- `blockers`: preview dos bloqueadores operacionais

### Ajustes de comportamento que impactam telas operacionais

- A campanha não enfileira mais todos os chunks de uma vez.
- O orquestrador enfileira um único chunk por ciclo.
- Se a ingestão estiver ativa, a campanha fica `pending` com `wait_reason=INGESTION_ACTIVE`.
- Se houver pausa manual, a campanha fica `pending` com `wait_reason=MANUAL_PAUSE`.
- O chunk em execução termina a companhia atual antes de respeitar o gate vermelho.
- Itens ainda não iniciados voltam para `pending` quando o gate fecha durante um chunk.

## 2026-06-23 - Campanhas e chunks de materializacao analitica

### Mudancas de orquestracao operacional

- O pos-ingestao financeiro nao dispara mais uma task Celery por companhia/escopo.
- O backend agora cria uma campanha de materializacao e a divide em chunks.
- A execucao canônica por companhia continua existindo, mas agora pode ser vinculada a:
  - `campanha_id`
  - `campanha_item_id`
  - `queue_name`
  - `position_in_chunk`
- O frontend administrativo pode mostrar progresso por campanha e por item sem inferencia local.

### Filtros e campos novos

- `GET /analise/materializacoes` aceita `campanha_id`
- `GET /analise/materializacoes` e `GET /analise/materializacoes/{execucao_id}` agora podem retornar:
  - `campanha_id`
  - `campanha_item_id`
  - `queue_name`
  - `position_in_chunk`

### Campos novos em `/analise/materializacoes/monitoramento`

- `fila.materialization_orchestrator_active_tasks`
- `fila.materialization_chunk_active_tasks`
- `fila.materialization_queue_depth`
- `pending_campaigns`
- `running_campaigns`
- `pending_items`
- `running_items`
- `success_items`
- `failed_items`
- `skipped_items`
- `campaigns`
- `running_items_preview`
- `pending_items_preview`

## 2026-06-22 - Consolidacao da API analitica em `/analise/companhias`

### Superficie oficial atual

- `GET /analise/metricas`
- `GET /analise/materializacoes`
- `GET /analise/materializacoes/monitoramento`
- `GET /analise/materializacoes/{execucao_id}`
- `GET /analise/companhias/{codigo_cvm}`
- `GET /analise/companhias/{codigo_cvm}/series`
- `GET /analise/companhias/{codigo_cvm}/comparacoes`
- `GET /analise/companhias/{codigo_cvm}/qualidade`
- `GET /analise/companhias/{codigo_cvm}/sinais`
- `GET /analise/companhias/{codigo_cvm}/eventos`
- `GET /analise/companhias/{codigo_cvm}/restatements`
- `GET /analise/companhias/{codigo_cvm}/governanca`
- `GET /analise/companhias/{codigo_cvm}/pessoas`
- `GET /analise/companhias/{codigo_cvm}/brief`

### Remapeamento obrigatorio de rotas

- `/companhias/{codigo_cvm}/analise/v2` -> `/analise/companhias/{codigo_cvm}`
- `/companhias/{codigo_cvm}/analise/v2/series` -> `/analise/companhias/{codigo_cvm}/series`
- `/companhias/{codigo_cvm}/analise/v2/comparacoes` -> `/analise/companhias/{codigo_cvm}/comparacoes`
- `/companhias/{codigo_cvm}/analise/v2/qualidade` -> `/analise/companhias/{codigo_cvm}/qualidade`
- `/companhias/{codigo_cvm}/analise/v2/sinais` -> `/analise/companhias/{codigo_cvm}/sinais`
- `/companhias/{codigo_cvm}/analise/v2/eventos` -> `/analise/companhias/{codigo_cvm}/eventos`
- `/companhias/{codigo_cvm}/analise/v2/restatements` -> `/analise/companhias/{codigo_cvm}/restatements`

### Rotas removidas sem compatibilidade

- `/companhias/{codigo_cvm}/analise`
- `/companhias/{codigo_cvm}/analise/overview`
- `/companhias/{codigo_cvm}/analise/financeiro`
- `/companhias/{codigo_cvm}/analise/comparativo`
- `/companhias/{codigo_cvm}/analise/eventos`
- `/companhias/{codigo_cvm}/analise/pessoas-remuneracao`
- `/companhias/{codigo_cvm}/analise/mercado-insiders`

Todas as rotas acima agora devem ser consideradas inexistentes. O cliente deve esperar `404 Not Found`, não `410`.

### Convencoes obrigatorias de cliente

- Datas e datetimes usam ISO 8601.
- Valores decimais continuam sendo strings decimais canonicas.
- Razoes usam valor decimal e `unit=ratio`.
- Variacoes em pontos percentuais usam `unit=percentage_point`.
- O cliente nao deve inferir percentual a partir de qualquer campo sem olhar `unit`.
- O cliente nao deve derivar trimestre isolado a partir de acumulados quando consultar `base_periodo=quarter`, pois o backend ja faz isso.

### Parametros e valores permitidos

- `periodicidade`: `annual` ou `quarterly`
- `base_periodo`: `fy`, `quarter` ou `ytd`
- `escopo`: `consolidated` ou `individual`
- `metricas`: lista CSV de ids estaveis do catalogo
- `as_of`: data de corte em `AAAA-MM-DD`
- `horizonte_anos`: horizonte anual maximo retornado em consultas historicas de FY

### Campos importantes do contrato

- `resolution.mode`: `canonical` ou `runtime_fallback`
- `resolution.materialization_execution_id`: id da execucao canônica usada pela resposta
- `resolution.materialized_at`: timestamp de conclusao da materializacao canônica
- `resolution.as_of`: data de corte efetivamente considerada
- `period_id`: id canonico do periodo (`FY2025`, `2025-Q3`, `2025-YTDQ3`)
- `period_nature`: `instant` ou `duration`
- `period_basis`: `fy`, `quarter` ou `ytd`
- `form`: `DFP`, `ITR` ou `DERIVED`
- `version`: versao documental utilizada
- `restated`: indica se a observacao depende de reapresentacao
- `value_source`: `reported`, `derived_from_ytd_delta`, `derived_from_dfp_minus_ytd` ou `derived_from_formula`
- `comparables`: referencia explicita de `yoy_period_id` e `qoq_period_id`
- `provenance`: lista completa de evidencias documentais
- `issues`: problemas contextuais detectados
- `indisponibilidades`: itens nao calculados com `reason_code`
- `horizonte_anos`: ecoa o horizonte anual efetivamente aplicado em `/series` e `/comparacoes`
- `metric_unit`: unidade dos valores atual e comparavel em `/comparacoes`
- `comparison_unit`: unidade do resultado comparativo em `/comparacoes`
- `event_id`: identificador estavel de cada evento em `/eventos`

### Expansoes analiticas anuais e temporais

- `/series` com `periodicidade=annual&base_periodo=fy&horizonte_anos=5` devolve ate cinco FY historicos por metrica.
- `/comparacoes` preserva a unidade economica da metrica em `metric_unit` e usa `comparison_unit` para o resultado comparativo. Em `BASE100`, por exemplo, os valores continuam em `BRL` e o indice usa `index`.
- `/eventos` agora expoe `event_id`, adequado para chave estavel de lista, deduplicacao e deep link.
- `/governanca` retorna observacoes temporais anuais com suporte a `as_of` e `horizonte_anos`.
- `/pessoas` retorna observacoes temporais anuais de remuneracao e empregados com suporte a `as_of` e `horizonte_anos`.
- `/brief` consolida trimestre atual, trimestre anterior, comparavel anual, FY atual e FY anterior no mesmo payload.

### Novas metricas oficiais

- `depreciacao_amortizacao`
- `capex`
- `divida_bruta`
- `ebitda`
- `caixa_livre`
- `divida_liquida`
- `alavancagem`
- `conversao_lucro_caixa`

### Monitoramento da materializacao canônica

Novos endpoints operacionais:

- `GET /analise/materializacoes`
- `GET /analise/materializacoes/monitoramento`
- `GET /analise/materializacoes/{execucao_id}`

Campos principais para monitoramento:

- `status`: `running`, `success` ou `failed`
- `started_at`: inicio da execucao
- `finished_at`: conclusao da execucao, quando houver
- `updated_at`: ultimo heartbeat persistido
- `elapsed_seconds`: tempo decorrido
- `estimated_remaining_seconds`: tempo restante estimado, quando houver progresso parcial suficiente
- `estimated_finish_at`: horario estimado de conclusao
- `progress.total_knowledge_dates`: total previsto de datas de conhecimento
- `progress.processed_knowledge_dates`: quantidade ja processada
- `progress.current_known_from`: data de conhecimento atualmente em processamento
- `progress.progress_ratio`: progresso estimado de `0` a `1`
- `progress.context_revisions`: revisoes de contexto acumuladas
- `progress.fact_revisions`: revisoes de fatos acumuladas
- `summary`: payload bruto persistido para auditoria operacional no endpoint de detalhe
- `campanha_id`: campanha associada a execucao, quando houver
- `campanha_item_id`: item da campanha associado, quando houver
- `queue_name`: fila Celery usada pela execucao
- `position_in_chunk`: posicao do item dentro do chunk processado

Campos do snapshot de fila:

- `fila.workers_reporting`: quantidade de workers que responderam ao inspect
- `fila.materialization_active_tasks`: tasks de materializacao ativas
- `fila.materialization_reserved_tasks`: tasks de materializacao reservadas
- `fila.materialization_scheduled_tasks`: tasks de materializacao agendadas
- `fila.materialization_orchestrator_active_tasks`: tasks orquestradoras de campanha ativas
- `fila.materialization_chunk_active_tasks`: tasks de chunk ativas
- `fila.materialization_queue_depth`: profundidade observada da fila dedicada, quando disponivel
- `running_executions`: execucoes `running` persistidas no banco
- `pending_campaigns`: campanhas pendentes
- `running_campaigns`: campanhas em andamento
- `pending_items`: itens pendentes nas campanhas
- `running_items`: itens em andamento nas campanhas
- `success_items`: itens concluidos com sucesso nas campanhas
- `failed_items`: itens com falha nas campanhas
- `skipped_items`: itens deduplicados/skipped
- `oldest_running_started_at`: inicio da execucao mais antiga em andamento
- `longest_running_elapsed_seconds`: tempo da execucao mais antiga em andamento
- `stalled_threshold_seconds`: janela usada para detectar heartbeat ausente
- `stalled_execution_ids`: execucoes `running` com `updated_at` mais antigo que o threshold
- `campaigns`: resumo das campanhas relevantes
- `running_items_preview`: preview dos itens atualmente em execucao
- `pending_items_preview`: preview dos proximos itens pendentes

### Mudanca de orquestracao operacional

- O pos-ingestao financeiro nao dispara mais uma task Celery por companhia/escopo.
- O backend agora cria uma campanha de materializacao e a divide em chunks.
- A execucao canônica por companhia continua existindo, mas agora pode ser vinculada a:
  - `campanha_id`
  - `campanha_item_id`
  - `queue_name`
  - `position_in_chunk`
- O frontend administrativo pode mostrar progresso por campanha e por item sem inferencia local.

### Mapeamento pratico de consultas do frontend

- Painel operacional da materializacao: usar `/analise/materializacoes`
- Banner ou widget de saturacao dos workers: usar `/analise/materializacoes/monitoramento`
- Drill-down de uma execucao especifica: usar `/analise/materializacoes/{execucao_id}`
- Tela de resumo analitico da companhia: usar `/analise/companhias/{codigo_cvm}`
- Graficos historicos: usar `/analise/companhias/{codigo_cvm}/series`
- Cartoes de YoY, QoQ, CAGR, vertical e base 100: usar `/analise/companhias/{codigo_cvm}/comparacoes`
- Avisos de consistencia e cobertura: usar `/analise/companhias/{codigo_cvm}/qualidade`
- Badges e alertas deterministas: usar `/analise/companhias/{codigo_cvm}/sinais`
- Timeline de eventos: usar `/analise/companhias/{codigo_cvm}/eventos`
- Detalhe de reapresentacoes: usar `/analise/companhias/{codigo_cvm}/restatements`
- Timeline temporal de governanca: usar `/analise/companhias/{codigo_cvm}/governanca`
- Timeline temporal de pessoas e remuneracao: usar `/analise/companhias/{codigo_cvm}/pessoas`
- Brief analitico de leitura rapida: usar `/analise/companhias/{codigo_cvm}/brief`

### Renomeacoes recomendadas no frontend

- Renomear hooks, clients, query keys e types que contenham `V2` para nomes sem versão.
- Remover qualquer tratamento específico para `ANALISE_V1_REMOVED`.
- Ajustar builders de URL para usar o prefixo canônico `/analise/companhias`.

### Calculos de frontend que devem ser removidos

- Conversao cega de razao para percentual sem olhar `unit`
- Derivacao manual de `2T`, `3T` e `4T` a partir de acumulados
- Inferencia manual de periodo comparavel para YoY ou QoQ
- Regras deterministicas hoje cobertas por `/sinais`

### Exemplo de serie trimestral isolada

```json
{
  "resolution": {
    "mode": "canonical",
    "materialization_execution_id": "4f7b0ed0-f2c4-4d7a-90b4-c0b2a0e2db78",
    "materialized_at": "2026-06-22T12:00:00Z",
    "as_of": "2025-11-08"
  },
  "observacoes": [
    {
      "metric_id": "receita_liquida",
      "period_id": "2025-Q3",
      "fiscal_year": 2025,
      "quarter": 3,
      "period_nature": "duration",
      "period_basis": "quarter",
      "start_date": "2025-07-01",
      "end_date": "2025-09-30",
      "value": "127906000000",
      "unit": "BRL",
      "scope": "consolidated",
      "form": "ITR",
      "version": 1,
      "restated": false,
      "value_source": "reported",
      "comparables": {
        "yoy_period_id": "2024-Q3",
        "qoq_period_id": "2025-Q2"
      },
      "provenance": [
        {
          "source": "CVM",
          "dataset": "demonstracoes_financeiras",
          "form": "ITR",
          "document_id": 9103,
          "version": 1,
          "account_code": "3.01"
        }
      ]
    }
  ]
}
```

### Exemplo de comparacao indisponivel

```json
{
  "resolution": {
    "mode": "canonical",
    "materialization_execution_id": "4f7b0ed0-f2c4-4d7a-90b4-c0b2a0e2db78",
    "materialized_at": "2026-06-22T12:00:00Z",
    "as_of": "2025-11-08"
  },
  "comparacoes": [
    {
      "metric_id": "receita_liquida",
      "period_id": "2025-YTDQ3",
      "comparison_kind": "QoQ",
      "status": "unavailable",
      "reason_code": "QOQ_NOT_SUPPORTED_FOR_YTD_FLOW",
      "metric_unit": "BRL",
      "comparison_unit": "ratio"
    }
  ]
}
```

### Sugerestao de contratos TypeScript

```ts
type AnalisePeriodicidade = "annual" | "quarterly";
type AnaliseBasePeriodo = "fy" | "quarter" | "ytd";
type AnaliseEscopo = "consolidated" | "individual";
type AnaliseUnit = "BRL" | "ratio" | "percentage_point" | "count" | "shares" | "index";
type AnaliseResolutionMode = "canonical" | "runtime_fallback";

type AnaliseResolutionMetadata = {
  mode: AnaliseResolutionMode;
  materialization_execution_id: string | null;
  materialized_at: string | null;
  as_of: string | null;
};

type AnaliseMaterializacaoStatus = "running" | "success" | "failed";

type AnaliseMaterializacaoProgress = {
  total_knowledge_dates: number | null;
  processed_knowledge_dates: number | null;
  current_known_from: string | null;
  progress_ratio: number | null;
  context_revisions: number | null;
  fact_revisions: number | null;
};

## 2026-06-29 - Manifesto de artifacts por fase de ingestao

Impacto para frontend/admin: **sim**. O endpoint operacional `GET /ingestion/runs/{run_id}/phases` passou a expor metadados duraveis sobre os artifacts locais efetivamente usados e produzidos por cada fase.

### Alteracoes de contrato

- Schema `IngestionRunPhaseExecutionResumo`:
  - novo campo `input_artifact_uri: string | null`
  - novo campo `output_artifact_uri: string | null`
- Campo existente `metrics`:
  - pode incluir `artifacts: Array<{
      uri: string;
      role: string;
      content_type: string;
      logical_name: string;
      size_bytes: number;
      content_sha256: string;
    }>`

### Uso esperado no consumidor

- Usar `input_artifact_uri` para explicar qual artifact de entrada foi realmente consumido pela fase.
- Usar `output_artifact_uri` para drill-down de replay e troubleshooting operacional.
- Usar `metrics.artifacts` para exibir manifesto resumido por fase sem depender de logs do worker.
- O nome logico do member preserva o case original em `logical_name`.

### Compatibilidade

- Campos novos sao aditivos.
- Consumidores atuais continuam funcionando se ignorarem `input_artifact_uri`, `output_artifact_uri` e `metrics.artifacts`.

type AnaliseMaterializacaoExecucaoResumo = {
  id: string;
  codigo_cvm: number;
  escopo: AnaliseEscopo;
  calculation_version: string;
  status: AnaliseMaterializacaoStatus;
  coverage_complete: boolean;
  source: string;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string | null;
  elapsed_seconds: number | null;
  estimated_remaining_seconds: number | null;
  estimated_finish_at: string | null;
  progress: AnaliseMaterializacaoProgress;
};

type AnaliseMaterializacaoMonitoramento = {
  as_of: string;
  fila: {
    workers_reporting: number;
    materialization_active_tasks: number;
    materialization_reserved_tasks: number;
    materialization_scheduled_tasks: number;
  };
  running_executions: number;
  oldest_running_started_at: string | null;
  longest_running_elapsed_seconds: number | null;
  stalled_threshold_seconds: number;
  stalled_execution_ids: string[];
};

type AnaliseSeriesObservation = {
  metric_id: string;
  period_id: string;
  fiscal_year: number;
  quarter: number | null;
  period_nature: "instant" | "duration";
  period_basis: AnaliseBasePeriodo;
  start_date: string | null;
  end_date: string;
  value: string;
  unit: AnaliseUnit;
  scope: AnaliseEscopo;
  form: "DFP" | "ITR" | "DERIVED";
  version: number | null;
  restated: boolean;
  value_source: "reported" | "derived_from_ytd_delta" | "derived_from_dfp_minus_ytd" | "derived_from_formula";
  comparables: {
    yoy_period_id: string | null;
    qoq_period_id: string | null;
  };
  provenance: Array<{
    source: string;
    dataset: string;
    form: "DFP" | "ITR" | "DERIVED";
    document_id: number | null;
    version: number | null;
    account_code: string | null;
  }>;
};
```

### Checklist de migracao de frontend

- Remapear todas as chamadas antigas para os endpoints sem versão
- Trocar parsing de datas analiticas para ISO 8601
- Passar a respeitar `unit` antes de formatar qualquer valor
- Remover calculos locais de QoQ, YoY comparavel e trimestre isolado
- Consumir `issues` e `indisponibilidades` em vez de assumir ausencia silenciosa
- Tratar `404` das rotas analiticas antigas como contrato removido
- Consumir `/analise/metricas` para ids, nomes e unidades oficiais
- Expor `resolution` para inspeção operacional e troubleshooting de dados `as_of`
- Se houver tela operacional ou admin, consumir `/analise/materializacoes` e `/analise/materializacoes/monitoramento`
# 21/11/2026 — ISIN no cadastro

- As respostas de companhias e o cadastro na consulta mestre incluem `codigos_isin`, lista de ISINs de ações ativas, atualizada após o CADASTRO.
- `GET /isin` consulta a referência com filtros `cnpj_companhia` e `codigo_isin` e paginação.
- `POST /ingestion/sincronizacoes/isin` agenda a importação dos arquivos de emissores e numeração e exige permissão administrativa.

---

# 14/12/2026 — Agendamentos de workers para Atualizações

Nova API autenticada para consultar e administrar verificações recorrentes de mudanças da CVM. O job disponível é `updates`; horários de recorrência usam `America/Sao_Paulo`.

- `GET /workers/schedules/catalog` lista modos, recorrências, fontes e anos mantidos; `POST /workers/schedules/preview` calcula próximas execuções sem salvar.
- `GET`, `POST`, `PATCH` e `DELETE /workers/schedules` permitem listar, criar, editar e remover agendamentos. `daily`, `weekly` e `interval` (mínimo 15 minutos) são aceitos; filtros `scopes` podem limitar fontes e anos.
- `POST /workers/schedules/{id}/pause` e `/resume` controlam execuções futuras; pausar cancela execuções recorrentes ainda enfileiradas, preservando as já iniciadas. `/run` agenda uma execução imediata. Operações de alteração exigem administrador ou token de sistema.
- `GET /workers/schedules/{id}/runs` e `GET /workers/schedules/{id}/runs/{run_id}` expõem histórico, resumo por fonte/ano, decisões e resultados vinculados.
- `mode=check_only` conserva aprovação manual. `mode=auto_ingest` revalida o artefato e só encaminha mudanças reais de conteúdo com baseline e arquivos obrigatórios presentes. `queued` significa aceitação na fila; o detalhe da execução informa o resultado efetivo.
- O agendamento diário inicial às 00:30 é editável. O monitor `/updates/scanner/status` agora informa quantidade de agendamentos ativos e a próxima execução prevista; execuções manuais não renovam a saúde recorrente.

