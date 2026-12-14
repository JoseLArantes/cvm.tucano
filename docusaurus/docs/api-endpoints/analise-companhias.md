---
title: Analise por Companhia
sidebar_position: 8
---

# Analise por Companhia

Esta pagina documenta a parte da API analitica orientada ao usuario final.

Aqui ficam os endpoints que retornam dados relevantes para:

- analise financeira
- leitura de tendencias
- comparacao entre periodos
- diagnostico de qualidade do dado
- consumo em dashboards, briefs e telas de produto

Ao contrario de materializacao e monitoramento operacional, os endpoints abaixo expõem informacao de negocio, nao metadados de processamento interno.

## Endpoints

| Metodo | Rota | Descricao |
| --- | --- | --- |
| `GET` | `/analise/metricas` | Catalogo versionado de metricas analiticas |
| `GET` | `/analise/companhias/{codigo_cvm}` | Manifesto analitico da companhia |
| `GET` | `/analise/companhias/{codigo_cvm}/coverage` | Matriz de cobertura entre dado bruto, contexto canonico e series |
| `GET` | `/analise/companhias/{codigo_cvm}/series` | Series normalizadas por metrica e periodo |
| `GET` | `/analise/companhias/{codigo_cvm}/series/matriz` | Matriz compacta com séries canônicas, comparações e evidências |
| `GET` | `/analise/companhias/{codigo_cvm}/series/diagnostico` | Diagnostico de lacunas das series |
| `GET` | `/analise/companhias/{codigo_cvm}/comparacoes` | Comparacoes prontas sobre as series |
| `GET` | `/analise/companhias/{codigo_cvm}/qualidade` | Diagnostico de qualidade analitica |
| `GET` | `/analise/companhias/{codigo_cvm}/sinais` | Sinais deterministicos com evidencias |
| `GET` | `/analise/companhias/{codigo_cvm}/eventos` | Timeline analitica de eventos |
| `GET` | `/analise/companhias/{codigo_cvm}/restatements` | Historico de reapresentacoes |
| `GET` | `/analise/companhias/{codigo_cvm}/governanca` | Observacoes temporais anuais de governanca |
| `GET` | `/analise/companhias/{codigo_cvm}/pessoas` | Observacoes temporais anuais de pessoas e remuneracao |
| `GET` | `/analise/companhias/{codigo_cvm}/brief` | Brief analitico consolidado da companhia |
| `GET` | `/analise/companhias/{codigo_cvm}/fundamentalista` | Relatório fundamentalista completo |
| `GET` | `/analise/companhias/{codigo_cvm}/fundamentalista/periodos/{period_id}` | Resumo fundamentalista de um exercício fiscal e comparação YoY |

## `GET /analise/metricas`

Retorna o catalogo oficial de metricas com identificador estavel, tipo, unidade, formula, contas CVM candidatas, estrategia de resolucao, bases temporais e limitacoes metodologicas.

```bash
curl -X GET "http://localhost:8007/analise/metricas" \
  -H "Authorization: Bearer <token>"
```

## `GET /analise/companhias/{codigo_cvm}`

Retorna o manifesto analítico da companhia: contexto padrão, períodos disponíveis, disponibilidade compacta por métrica, resumo de qualidade e links para os demais blocos.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `codigo_cvm` | integer | Codigo CVM da companhia |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |

```bash
curl -X GET "http://localhost:8007/analise/companhias/9512?escopo=consolidated" \
  -H "Authorization: Bearer <token>"
```

Campos de disponibilidade:

- `periodos_disponiveis`: períodos canônicos disponíveis no contexto padrão
- `periodos_disponiveis_por_metrica`: lista compacta por métrica, com `metric_id` e `period_ids`, para a UI saber se um gráfico pode existir sem chamar `/series`
- `resolution.mode`: `canonical` quando a resposta veio da camada materializada; `runtime_fallback` quando foi calculada no request

## `GET /analise/companhias/{codigo_cvm}/coverage`

Retorna uma matriz de cobertura por período.

Use este endpoint quando a UI precisa explicar por que um período aparece nos dados brutos, mas não aparece em uma série ou gráfico.

Para os mesmos filtros de `periodicidade`, `base_periodo`, `escopo`, `as_of` e `horizonte_anos`, `/coverage`, `/series` e `/series/diagnostico` usam a mesma janela de períodos. Quando um item de `/coverage` retorna `has_series=true` e `metrics_count>0`, `/series` deve retornar as observações materializadas desse período para as métricas solicitadas disponíveis.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `escopo` | string | `consolidated` ou `individual` |
| `periodicidade` | string | Filtro opcional: `annual` ou `quarterly` |
| `base_periodo` | string | Filtro opcional: `fy`, `quarter` ou `ytd` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |
| `horizonte_anos` | integer | Horizonte anual maximo quando `periodicidade=annual` e `base_periodo=fy` |

```bash
curl -X GET "http://localhost:8007/analise/companhias/9512/coverage?escopo=consolidated" \
  -H "Authorization: Bearer <token>"
```

Cada item de `periodos` contém:

| Campo | Descricao |
| --- | --- |
| `period_id` | Período canônico, como `FY2025`, `2025-Q3` ou `2025-YTDQ3` |
| `ano` | Ano fiscal |
| `periodicidade` | `annual` ou `quarterly` |
| `base_periodo` | `fy`, `quarter` ou `ytd` |
| `escopo` | Escopo societário avaliado |
| `form` | Formulário ou origem principal do período |
| `has_raw_data` | Há dado financeiro bruto/promovido suficiente para listar o período |
| `has_canonical_context` | A revisão de contexto canônica lista o período |
| `has_canonical_facts` | Há ao menos uma revisão de fato canônica, disponível ou indisponível, para o período |
| `has_materialized_metrics` | Há métricas materializadas disponíveis para o período |
| `has_series` | Há ao menos uma métrica canônica disponível para o período |
| `metrics_count` | Quantidade de métricas canônicas disponíveis |
| `unavailable_count` | Quantidade de métricas canônicas avaliadas como indisponíveis |
| `metrics_available` | Métricas disponíveis na camada canônica |
| `metrics_unavailable` | Métricas avaliadas e indisponíveis na camada canônica |
| `latest_execution_id` | Execução de materialização usada |
| `materialized_at` | Momento de conclusão da materialização usada |

## `GET /analise/companhias/{codigo_cvm}/series`

Resolve observações analíticas normalizadas.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `metricas` | string | Lista CSV de metricas estaveis |
| `periodicidade` | string | `annual` ou `quarterly` |
| `base_periodo` | string | `fy`, `quarter` ou `ytd` |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |
| `horizonte_anos` | integer | Horizonte anual maximo quando `periodicidade=annual` e `base_periodo=fy` |

```bash
curl -X GET "http://localhost:8007/analise/companhias/9512/series?metricas=receita_liquida,lucro_liquido&periodicidade=quarterly&base_periodo=quarter&escopo=consolidated" \
  -H "Authorization: Bearer <token>"
```

Cada resposta de serie inclui:

- `resolution.mode`: `canonical` ou `runtime_fallback`
- `resolution.materialization_execution_id`: UUID da materializacao canonica usada, quando houver
- `resolution.materialized_at`: instante de conclusao da materializacao
- `resolution.as_of`: data de corte informacional efetivamente aplicada
- `horizonte_anos`: horizonte anual efetivamente aplicado em consultas historicas FY

### LPA declarado e VPA agregado

As séries, comparações, o fundamentalista e o resumo anual usam as mesmas métricas por ação em `BRL/ação`. O catálogo lista cada combinação de classe e modalidade de LPA.

| Métrica | Origem | Interpretação |
| --- | --- | --- |
| `lpa_basico_<classe>` | Contas filhas de `3.99.01` na DRE do DFP ou ITR | Lucro ou prejuízo básico por ação declarado pela companhia. |
| `lpa_diluido_<classe>` | Contas filhas de `3.99.02` na DRE do DFP ou ITR | Resultado diluído declarado separadamente. |
| `vpa` | Balanço passivo e composição de capital do mesmo DFP ou ITR | Valor patrimonial agregado por ação em circulação no fechamento. |

As classes suportadas são `on`, `pn`, `pna`, `pnb`, `pnc`, `pnd` e `pne`. A identificação vem do rótulo da linha, pois o sufixo do código varia por emissor. O LPA usa o decimal original da linha, sem aplicar a escala da DRE. O DFP fornece o exercício anual. O ITR separa o trimestre e o acumulado pelas datas de início e fim do resultado. O LPA do quarto trimestre depende de uma linha explicitamente declarada.

No escopo consolidado, o VPA divide a diferença entre PL consolidado (`2.03`) e participação dos não controladores (`2.03.09`) pelas ações integralizadas menos as ações em tesouraria. No individual, o numerador é o PL individual (`2.03`). Ações e balanço precisam ter o mesmo CNPJ, formulário, data e versão. O fechamento intermediário usa ITR e o fechamento anual, inclusive a posição de Q4, usa DFP. O VPA é agregado sobre todas as ações e é igual entre recortes trimestral e acumulado que tenham o mesmo fechamento.

```http
GET /analise/companhias/9512/series?metricas=lpa_basico_on,vpa&periodicidade=annual&base_periodo=fy&escopo=consolidated&horizonte_anos=2
GET /analise/companhias/9512/series?metricas=lpa_basico_on&periodicidade=quarterly&base_periodo=quarter&escopo=consolidated&as_of=2026-09-01
GET /analise/companhias/9512/series?metricas=lpa_basico_on&periodicidade=quarterly&base_periodo=ytd&escopo=consolidated&as_of=2026-09-01
GET /analise/companhias/9512/fundamentalista?periodicidade=annual&base_periodo=fy&escopo=consolidated&horizonte_anos=2
GET /analise/companhias/9512/fundamentalista/periodos/FY2025?escopo=consolidated
```

Envie o Bearer token como nas demais consultas protegidas. A tabela mostra um recorte das observações da Petrobras. Os decimais chegam como strings e o VPA abaixo está arredondado apenas para apresentação.

| `period_id` | `metric_id` | Valor exibido | `value_source` |
| --- | --- | --- | --- |
| `FY2025` | `lpa_basico_on` | 8,54 | `reported` |
| `2026-Q2` | `lpa_basico_on` | 4,07 | `reported` |
| `2026-YTDQ2` | `lpa_basico_on` | 6,60 | `reported` |
| `FY2025` | `vpa` | 32,26 | `derived_from_formula` |

Quando faltar a composição de capital da versão elegível, a lista de indisponibilidades inclui, por exemplo:

```json
{
  "metric_id": "vpa",
  "period_id": "FY2025",
  "status": "unavailable",
  "reason_code": "MISSING_FORMULA_COMPONENT",
  "message": "Falta composição de capital na mesma versão do balanço.",
  "missing": ["composicao_capital"]
}
```

Outros motivos incluem LPA ausente ou conflitante na mesma classe e modalidade, moeda incompatível, balanço ambíguo ou quantidade de ações em circulação inválida. Um valor zero divulgado continua disponível. Para investigar um valor, use `provenance` e o detalhe do `evidence_id`. A evidência mantém conta, formulário, versão, data e, quando disponíveis, o rótulo original e o local no CSV.

## `GET /analise/companhias/{codigo_cvm}/series/matriz`

Retorna até 10 exercícios ou 12 trimestres isolados nos escopos consolidado e
individual, com valores, unidades, lacunas, referências e resumos.
O parâmetro `as_of` é obrigatório. A visão corrente usa o dia de São Paulo.

Em um miss do Redis, a leitura corrente pode usar a projeção PostgreSQL que
corresponde à geração e à vigência solicitadas. Nesse caso a origem é
`X-Analise-Source: db_projection`. A leitura canônica atende cortes históricos
e recortes sem projeção válida. Envie `If-None-Match` para revalidar.

## `GET /analise/companhias/{codigo_cvm}/series/diagnostico`

Usa os mesmos filtros de `/series`, mas retorna uma explicação operacional de lacunas.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `metricas` | string | Lista CSV de metricas estaveis |
| `periodicidade` | string | `annual` ou `quarterly` |
| `base_periodo` | string | `fy`, `quarter` ou `ytd` |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |
| `horizonte_anos` | integer | Horizonte anual maximo quando `periodicidade=annual` e `base_periodo=fy` |

```bash
curl -X GET "http://localhost:8007/analise/companhias/9512/series/diagnostico?metricas=receita_liquida&periodicidade=annual&base_periodo=fy&escopo=consolidated" \
  -H "Authorization: Bearer <token>"
```

Campos principais:

- `requested_metrics`: métricas solicitadas e reconhecidas
- `candidate_periods`: períodos candidatos encontrados no dado bruto para os filtros
- `returned_periods`: períodos que retornaram ao menos uma observação em `/series`
- `rejected_periods`: períodos com lacunas por métrica
- `unavailable_reasons`: indisponibilidades consolidadas do resolvedor

Cada item de `rejected_periods` informa:

- `returned_metrics`
- `rejected_metrics`
- `unavailable_reasons`
- `missing_accounts`
- `missing_forms`
- `scope_mismatch`
- `materialization_mismatch`
- `has_raw_data`
- `has_canonical_context`
- `has_canonical_facts`
- `has_materialized_metrics`
- `materialization_status`
- `materialization_execution_id`
- `latest_execution_id`
- `metrics_count`
- `unavailable_count`
- `metric_reasons`

Cada item de `metric_reasons` traz `metric_id`, `reason_code`, `reason_message`, `layer`, `remediation_code` e `remediation_message`.

`layer` indica onde a lacuna foi encontrada:

- `raw`
- `canonical_context`
- `canonical_fact`
- `metric_calculation`
- `materialization`
- `scope`
- `filter`

`reason_code` é estável para consumo da UI:

- `RAW_DATA_MISSING`
- `CANONICAL_CONTEXT_MISSING`
- `CANONICAL_FACTS_MISSING`
- `MATERIALIZATION_MISSING`
- `MATERIALIZATION_PENDING`
- `MATERIALIZATION_RUNNING`
- `MATERIALIZATION_FAILED`
- `SCOPE_MISMATCH`
- `PERIODICITY_MISMATCH`
- `BASE_PERIOD_MISMATCH`
- `METRIC_MAPPING_MISSING`
- `METRIC_INPUT_ACCOUNT_MISSING`
- `METRIC_CALCULATION_UNAVAILABLE`
- `INSUFFICIENT_SERIES_POINTS`

`remediation_code` informa a ação recomendada:

- `INGEST_SOURCE`
- `RUN_MATERIALIZATION`
- `WAIT_MATERIALIZATION`
- `REBUILD_CANONICAL_CONTEXT`
- `FIX_METRIC_MAPPING`
- `CHANGE_SCOPE`
- `CHANGE_PERIODICITY`
- `CHANGE_BASE_PERIOD`
- `SELECT_DIFFERENT_METRIC`

Exemplo de leitura para a UI: `FY2023` pode ter `has_raw_data=true`, `has_canonical_context=true`, `has_canonical_facts=false` e `metric_reasons[].reason_code=CANONICAL_FACTS_MISSING`. Nesse caso, a ação recomendada é executar repair/materialização para a companhia, escopo e período.

Quando o repair para o mesmo período, métrica e escopo retorna `NO_MISSING_METRICS`, o diagnóstico não recomenda `RUN_MATERIALIZATION`. Se uma observação materializada for excluída por filtros de consulta, o motivo aparece na camada `filter`.

Com isso, a UI pode explicar casos como: "o período existe no DFP bruto, mas a métrica não foi materializada" ou "há dado no escopo individual, mas não no consolidado solicitado".

## `GET /analise/companhias/{codigo_cvm}/comparacoes`

Retorna comparacoes analiticas prontas sobre as series resolvidas. O backend produz YoY, QoQ, CAGR, analise vertical e indice base 100 quando matematicamente definidos. Quando uma comparacao nao puder ser produzida, a resposta traz `status=unavailable` e `reason_code`.

As comparacoes reutilizam a mesma origem de resolucao declarada em `resolution`.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `metricas` | string | Lista CSV de metricas estaveis |
| `periodicidade` | string | `annual` ou `quarterly` |
| `base_periodo` | string | `fy`, `quarter` ou `ytd` |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |
| `horizonte_anos` | integer | Horizonte anual maximo quando `periodicidade=annual` e `base_periodo=fy` |

Cada comparacao expõe:

- `metric_unit`: unidade dos valores `current_value` e `comparable_value`
- `comparison_unit`: unidade do resultado comparativo, como `ratio`, `percentage_point` ou `index`
- `horizonte_anos`: horizonte anual efetivamente aplicado em consultas historicas FY

## `GET /analise/companhias/{codigo_cvm}/qualidade`

Executa verificacoes auditaveis de completude, comparabilidade, consistencia e reapresentacoes.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `periodicidade` | string | `annual` ou `quarterly` |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |

## `GET /analise/companhias/{codigo_cvm}/sinais`

Avalia regras deterministicas do backend e retorna o sinal com threshold, valor observado e evidencias.

Os sinais sao calculados sobre as series e comparaveis corretos para o `as_of` informado.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |

## `GET /analise/companhias/{codigo_cvm}/eventos`

Retorna a timeline analitica atual unificando IPE, reapresentacoes financeiras, alteracoes de capital e negociacoes relevantes.

Cada evento expoe `event_id`, identificador estavel adequado para chave de renderizacao, paginacao incremental e deep links.

## `GET /analise/companhias/{codigo_cvm}/restatements`

Compara versoes consecutivas de DFP e ITR no escopo solicitado e informa as contas alteradas, com valores antes/depois e impacto absoluto/relativo.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |

## `GET /analise/companhias/{codigo_cvm}/governanca`

Retorna observacoes temporais anuais de governanca, com corte `as_of` e horizonte historico explicito.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |
| `horizonte_anos` | integer | Horizonte anual maximo a retornar |

O contrato atual expõe, entre outras observacoes:

- `governanca_praticas_adotadas_ratio`
- `governanca_praticas_com_explicacao`

## `GET /analise/companhias/{codigo_cvm}/pessoas`

Retorna observacoes temporais anuais de pessoas e remuneracao, com corte `as_of` e horizonte historico explicito.

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |
| `horizonte_anos` | integer | Horizonte anual maximo a retornar |

O contrato atual expõe, entre outras observacoes:

- `pessoas_remuneracao_total_orgao`
- `pessoas_empregados_total`

## `GET /analise/companhias/{codigo_cvm}/brief`

Retorna um brief analitico com:

- trimestre corrente
- trimestre anterior
- mesmo trimestre do ano anterior
- exercicio corrente
- exercicio anterior
- metricas, comparacoes, sinais, qualidade e eventos recentes

Parametros:

| Nome | Tipo | Descricao |
| --- | --- | --- |
| `escopo` | string | `consolidated` ou `individual` |
| `as_of` | string | Data de corte informacional em `AAAA-MM-DD` |
| `metricas` | string | Lista CSV opcional de metricas a priorizar |
| `incluir_eventos` | boolean | Controla a inclusao dos eventos recentes |

## `GET /analise/companhias/{codigo_cvm}/fundamentalista`

Retorna um relatório analítico fundamentalista consolidado estruturado em quatro etapas (pilares) para subsidiar a jornada do usuário. Esse endpoint unifica dados de séries temporais, comparações prontas, qualidade de dados, sinais e eventos para o recorte solicitado em uma única chamada.

O relatório canônico é servido por um read model persistido no PostgreSQL. O recorte padrão `annual`, `fy`, cinco anos, último conhecimento e sem `evidence_graph` é pré-compilado ao final de cada materialização bem-sucedida. Um recorte canônico diferente é compilado e persistido na primeira leitura. Quando ainda não existe materialização canônica, a resposta mantém `resolution.mode=runtime_fallback` e não é persistida como read model.

Parâmetros:

| Nome | Tipo | Padrão | Descrição |
| --- | --- | --- | --- |
| `escopo` | string | `consolidated` | `consolidated` ou `individual` |
| `periodicidade` | string | `annual` | `annual` ou `quarterly` |
| `base_periodo` | string | `fy` | `fy`, `quarter` ou `ytd` |
| `horizonte_anos` | integer | `5` | Horizonte anual máximo de pontos a retornar |
| `as_of` | string | ausente | Data de corte informacional em `AAAA-MM-DD` |
| `include` | string | ausente | Informar `evidence_graph` para incluir o grafo de proveniência no payload |

O payload de resposta contém:
- `report_id`: identificador determinístico único para o recorte
- `report_version`: versão do layout do relatório; campos novos são aditivos
- `companhia`, `contexto`, `qualidade`, `resolution`
- `etapas`: objeto com `ponto_partida`, `resultado_eficiencia`, `caixa_solidez` e `governanca_conclusao`
- `evidence_index`: mapa chave-valor de referências compactas para todas as evidências acionadas no relatório
- `evidence_graph`: grafo estruturado de arestas e nós expressando relações factuais de dados e documentos (quando `include=evidence_graph`)
- `event_buckets`: agrupamentos de eventos por ano ou mês, com contadores por família e severidade
- `evidence_dossier`: dossiê factual priorizado pelo backend para orientar a UI sem inferência no frontend

O LPA aparece em `etapas.resultado_eficiencia.series` e o VPA em `etapas.caixa_solidez.series`. Cada etapa expõe as lacunas das novas métricas em `indisponibilidades`, limitadas aos períodos exibidos.

Métricas aditivas no contrato fundamentalista:

| `metric_id` | Unidade | Resolução / fórmula |
| --- | --- | --- |
| `lucro_liquido_controladora` | `BRL` | Conta CVM `3.11.01`; não é substituída pelo lucro líquido consolidado quando ausente |
| `lucro_liquido_nao_controladores` | `BRL` | Conta CVM `3.11.02`; disponibilidade depende da abertura divulgada |
| `margem_bruta` | `ratio` | `lucro_bruto / receita_liquida` |
| `margem_ebit` | `ratio` | `ebit / receita_liquida` |
| `margem_ebitda` | `ratio` | `ebitda / receita_liquida` |
| `margem_liquida_controladora` | `ratio` | `lucro_liquido_controladora / receita_liquida` |
| `giro_ativo` | `ratio` | `receita_liquida / média do ativo total de abertura e encerramento` |
| `capex_receita` | `ratio` | `CAPEX normalizado como desembolso positivo / receita_liquida` |
| `margem_caixa_livre` | `ratio` | `(caixa_operacional - CAPEX) / receita_liquida` |

Valores `unit=ratio` são decimais canônicos (por exemplo, `0.125` equivale a `12,5%`). `roe` e `roa` também passam a exigir saldo de abertura para usar, respectivamente, patrimônio líquido médio e ativo total médio. Quando esse saldo não estiver disponível, a métrica vem em `indisponibilidades`; o saldo final não é usado como aproximação silenciosa. As métricas e fórmulas também são publicadas em `GET /analise/metricas`.

Campos adicionais em `etapas.caixa_solidez`:

- `ponte_caixa`: lista por período com itens de ponte de caixa. Cada item traz `metric_id`, `label`, `value`, `unit`, `role` (`opening`, `operating_cash`, `capex`, `adjustment` ou `free_cash`) e `evidence_ids`. Quando a ponte não é compatível com os componentes disponíveis, o período retorna `unavailable_reason`.
- `painel_posicao_financeira`: separa `monetary_series` de `ratio_series`, preservando o contrato completo de `AnaliseSeriesObservation`.

As contas de `changed_accounts` em reapresentações incluem metadados de exibição e linhagem factual: `account_label`, `statement_label`, `unit`, `display_rank`, `is_focus`, `reason_if_available` e `evidence_id`.

### Cache HTTP e origem da resposta

A resposta preserva o mesmo schema e inclui os seguintes headers:

| Header | Descrição |
| --- | --- |
| `ETag` | Hash do payload serializado. Pode ser enviado no próximo request em `If-None-Match`. |
| `Cache-Control` | Política privada de cache; o relatório é autenticado e não deve ser armazenado como resposta pública compartilhada. |
| `X-Analise-Source` | `redis_cache`, `redis_cache_wait`, `db_snapshot`, `compiled_canonical` ou `compiled_runtime`. |
| `X-Analise-Generation` | UUID da execução canônica vigente; retorna `runtime` quando não há materialização bem-sucedida. |

Quando `If-None-Match` coincide com o `ETag` vigente, o endpoint responde `304 Not Modified` sem corpo. Redis mantém uma cópia descartável e versionada do payload; falha de Redis degrada para o read model persistido ou para compilação pelo service.

Exemplos de uso:

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "https://api.exemplo/analise/companhias/9512/fundamentalista?periodicidade=annual&base_periodo=fy&escopo=consolidated&horizonte_anos=5"

curl -H "Authorization: Bearer $TOKEN" \
  "https://api.exemplo/analise/companhias/9512/fundamentalista?periodicidade=quarterly&base_periodo=ytd&escopo=individual&as_of=2025-11-15"

curl -i -H "Authorization: Bearer $TOKEN" \
  -H 'If-None-Match: "ETAG_RECEBIDO"' \
  "https://api.exemplo/analise/companhias/9512/fundamentalista?periodicidade=annual&base_periodo=fy&escopo=consolidated&horizonte_anos=5"
```

## `GET /analise/companhias/{codigo_cvm}/fundamentalista/periodos/{period_id}`

Retorna os dados fundamentalistas de um único exercício fiscal, já resolvidos e comparados ao exercício imediatamente anterior. Por exemplo, `FY2020` solicita o exercício encerrado em 2020. O recurso é adequado para telas que navegam ano a ano e evitam carregar todo o histórico do relatório principal.

Parâmetros:

| Nome | Local | Tipo | Padrão | Descrição |
| --- | --- | --- | --- | --- |
| `codigo_cvm` | path | integer | — | Código CVM da companhia |
| `period_id` | path | string | — | Período anual no formato `FYAAAA`, como `FY2020` |
| `escopo` | query | string | `consolidated` | `consolidated` ou `individual` |
| `as_of` | query | string | ausente | Corte de conhecimento documental em `AAAA-MM-DD`; não muda o ano selecionado |

Exemplo:

```bash
curl -i -H "Authorization: Bearer $TOKEN" \
  "https://api.exemplo/analise/companhias/9512/fundamentalista/periodos/FY2020?escopo=consolidated"
```

### Contrato da resposta

O corpo usa `AnaliseFundamentalistaPeriodoResposta` e contém:

- `companhia`, `calculation_version`, `periodo`, `escopo` e `as_of` para identificar companhia, versão do cálculo, datas de referência e recorte informacional;
- `resolution.mode`: `canonical` quando há projeção canônica completa e `runtime_fallback` quando o serviço precisa resolver os dados a partir das demonstrações no request;
- `metricas`: IDs estáveis do conjunto de métricas avaliado;
- `observacoes`: métricas disponíveis no ano, com valor decimal, unidade, formulário, indicação de reapresentação e proveniência;
- `indisponibilidades`: métricas sem fato ou sem componentes suficientes, com `reason_code` e lista `missing`;
- `comparacoes`: comparação `YoY` com o ano anterior para cada observação disponível; razões informam variação em pontos percentuais quando aplicável;
- `issues`: alertas de contexto;
- `evidence_index`: referências compactas com IDs opacos para abrir evidências nos endpoints de detalhe existentes.

O serviço verifica a existência do exercício anual no contexto CVM antes de responder. A falta do ano solicitado retorna `404`; `period_id` fora do padrão `FYAAAA` ou anterior a `FY1900` retorna `422`. Exercícios com dados incompletos continuam retornando `200`, expondo os campos indisponíveis em vez de ocultar a lacuna.

### Caminho canônico e custo

O endpoint reutiliza `AnaliseContextoRevision` e `AnaliseFatoRevision`; não cria uma tabela ou um fluxo de materialização separado. Com a projeção canônica completa, a leitura dos fatos é limitada ao FY pedido e ao FY anterior necessário à comparação YoY. O estado de contexto é lido para confirmar que o exercício existe no corte `as_of` solicitado. Se faltar qualquer status canônico esperado para o período atual ou, quando existente no contexto, para o comparador, a resposta inteira é resolvida em `runtime_fallback` para evitar misturar origens. Esse fallback é mais caro porque carrega as demonstrações para recomputar o recorte.

O motor `2026.4` seleciona fatos materializados na mesma versão. Até uma materialização bem-sucedida nessa versão, a rota usa `runtime_fallback`. A regeneração segue as campanhas existentes, sujeitas à prioridade de ingestão. O relatório agregado usa `report_version=2.1.0`.

### Cache HTTP e respostas

A resposta `200` inclui `ETag`, `Cache-Control`, `Vary: Authorization`, `X-Analise-Source` e `X-Analise-Generation`. O consumidor pode reenviar `ETag` em `If-None-Match`; se o payload continuar idêntico, recebe `304 Not Modified` sem corpo. Para esta rota, `X-Analise-Source` é `canonical_facts` ou `compiled_runtime`, e a geração é o ID da execução canônica ou `runtime`.

| Status | Significado |
| --- | --- |
| `200` | Resumo anual retornado, mesmo quando há métricas listadas em `indisponibilidades` |
| `304` | O ETag enviado continua vigente |
| `404` | Companhia ou exercício anual não encontrado para escopo e corte informacional |
| `422` | Identificador anual ou parâmetro inválido |

Exemplo reduzido do corpo:

```json
{
  "companhia": {
    "codigo_cvm": 9512,
    "cnpj_companhia": "33000167000101",
    "denominacao_social": "Companhia Exemplo S.A.",
    "situacao_registro": "ATIVO"
  },
  "calculation_version": "2026.4",
  "periodo": {
    "period_id": "FY2020",
    "fiscal_year": 2020,
    "quarter": null,
    "periodicidade": "annual",
    "base_periodo": "fy",
    "period_nature": "duration",
    "start_date": "2020-01-01",
    "end_date": "2020-12-31",
    "form": "DFP",
    "scope": "consolidated",
    "restated": false
  },
  "escopo": "consolidated",
  "as_of": null,
  "resolution": { "mode": "canonical", "materialization_execution_id": "123", "as_of": null },
  "metricas": ["receita_liquida", "lucro_liquido_controladora", "margem_liquida_controladora"],
  "observacoes": [],
  "indisponibilidades": [],
  "comparacoes": [],
  "issues": [],
  "evidence_index": {}
}
```

## `GET /analise/companhias/{codigo_cvm}/fundamentalista/eventos`

Retorna a lista detalhada de eventos oficiais vinculados ao relatório fundamentalista. Use este endpoint para abrir um bucket retornado em `event_buckets` sem carregar todos os eventos no relatório principal.

Parâmetros:

| Nome | Tipo | Padrão | Descrição |
| --- | --- | --- | --- |
| `escopo` | string | `consolidated` | Mesmo recorte societário do relatório principal |
| `periodicidade` | string | `annual` | `annual` ou `quarterly` |
| `base_periodo` | string | `fy` | `fy`, `quarter` ou `ytd` |
| `horizonte_anos` | integer | `5` | Janela anual considerada |
| `as_of` | string | ausente | Data máxima de conhecimento informacional |
| `bucket` | string | ausente | Bucket específico em `YYYY` ou `YYYY-MM` |
| `familias` | array | ausente | Famílias de evento a retornar |
| `severidades` | array | ausente | Severidades a retornar |
| `cursor` | string | ausente | Cursor opaco de paginação |
| `limit` | integer | `25` | Tamanho da página, máximo 100 |

Resposta:

- `items`: lista de `AnaliseEvento`, ordenada do mais recente para o mais antigo e nunca após `as_of`
- `next_cursor`: cursor opaco para a próxima página, ou `null`

## `GET /analise/companhias/{codigo_cvm}/fundamentalista/evidencias/{evidence_id}/trilha`

Retorna uma trilha focal curta para uma evidência específica. O endpoint é recomendado para interações de drill-down na UI porque limita a profundidade e o volume da resposta.

Parâmetros:

| Nome | Tipo | Padrão | Descrição |
| --- | --- | --- | --- |
| `depth` | integer | `1` | Profundidade fixa do contrato atual |
| `limit` | integer | `12` | Limite máximo de nós |
| `types` | array | ausente | Filtra tipos: `observation`, `signal`, `event`, `document` ou `restatement` |

Resposta:

- `root_evidence_id`: evidência raiz solicitada
- `nodes`: nós factuais da trilha
- `edges`: relações factuais (`derivada_de`, `comparada_com`, `reportada_em`, `acionou_sinal`, `reapresentada_por`, `relacionada_a_evento`)
- `truncated`: indica se a resposta foi limitada por profundidade ou quantidade de nós

## `GET /analise/companhias/{codigo_cvm}/fundamentalista/evidencias/{evidence_id}`

Resolve os detalhes factuais sob demanda para uma determinada evidência da companhia. Permite fazer a rastreabilidade (audit trail) de qualquer dado exibido na tela, conectando o relatório aos arquivos e contas oficiais da CVM.

O endpoint valida se a evidência de fato pertence à companhia solicitada. Retorna:
- Métricas e fórmulas aplicadas (se aplicável)
- Contas CVM e demonstração de origem
- Metadados do documento/formulário entregue na CVM com link de download direto
- Relação com outras comparações, sinais ou reapresentações do relatório

## Obrigações contratuais e eventos de insolvência

As rotas FRE acima expõem os quadros agregados de dívida declarados pela companhia. Elas não
representam um contrato individual, uma parcela, um teste verificado ou a cobertura integral da
dívida. Para fatos contratuais revisados e replay temporal, use as rotas abaixo.

### `GET /analise/companhias/{codigo_cvm}/obrigacoes-contratuais`

Exige o mesmo bearer token dos demais endpoints protegidos. O corte padrão é a data corrente em
`America/Sao_Paulo`.

| Parâmetro | Tipo | Padrão | Semântica |
| --- | --- | --- | --- |
| `as_of` | `AAAA-MM-DD` | Hoje em São Paulo | Data de corte informacional. Registros com `disponivel_em` posterior são excluídos mesmo se tiverem efeito retroativo. |
| `tipo_registro` | lista repetível | Todos | `acordo`, `covenant`, `covenant_test`, `breach`, `waiver`, `cash_leg`, `maturity_change`, `cross_default`, `proceeding` ou `coverage`. |
| `acordo_id` | string | Todos | ID estável do acordo/instrumento relacionado. |
| `historico` | boolean | `false` | `false` seleciona a maior revisão de cada registro estável conhecida no corte; `true` inclui as revisões anteriores que já estavam disponíveis. |
| `pagina` | inteiro | `1` | Página, iniciando em 1. |
| `tamanho_pagina` | inteiro | `100` | Registros por página, máximo 500. |

A resposta contém `companhia_codigo_cvm`, `as_of`, `historico`, `dados` e `paginacao`. Cada registro
inclui `registro_id`, `revisao`, `acordo_id`, datas `disponivel_em` e `efetivo_em`, `payload`,
`evidencias`, `revisor_id`, `registrado_por`, `registrado_em` e `rationale`. A autoria da gravação é
metadado de auditoria separado da identidade do revisor.

O endpoint calcula `resultado_calculado` para um teste quando há `valor_aferido`, usando o comparador
e o limite da própria revisão. `resultado_verificado` dentro do payload é uma classificação distinta:
se não for `indisponivel`, a gravação exige revisor e evidência versionada. Para comparar máximo
inclusivo, use `comparador="lte"`; por exemplo, 3,2 contra 3,0 resulta em `falhou`, enquanto 3,0
resulta em `passou`.

`waiver_aplicavel` indica que um waiver publicado até o corte foi implementado, estava vigente na data
do teste e inclui aquele `registro_id` em `test_ids_cobertos`. Ele não remove nem reescreve o registro
`breach`. `vencimento_efetivo` em parcelas aplica a última mudança elegível publicada e efetiva no
corte. Uma mudança baseada em cross-default só é aplicada se o registro referenciado tiver gatilho e
condições confirmados, além de revisor e evidência versionada. `projecao_aplicada` informa quando a
mudança exibida foi aplicada à projeção da parcela.

Processos (`proceeding`) usam `event_id` (igual a `registro_id`) para identificar cada ato e `case_id`
para agrupar atos do mesmo processo. Assim, petições, decisões, intervenções e encerramentos no mesmo
processo conservam IDs próprios; `eventos_relacionados` aponta para outros `event_id` já registrados.
`etapa` separa `peticao`, `admissao_ou_decisao`, `intervencao_confirmada` e `encerramento`. A data de
publicação fica em `disponivel_em`; a data de eficácia fica em `efetivo_em`. Um ato posterior ao corte
não participa do replay, ainda que tenha sido publicado depois com efeito retroativo.

Registros `coverage` apontam o DFP ou ITR que forma a população comparável, os acordos divulgados e
revisados, exposições declaradas/reconciliadas, divergências de escopo e exposições omitidas. Quando
`clausulas_desconhecidas` estiver preenchido, `responsavel_lacuna` identifica quem pode esclarecer os
termos (companhia, agente fiduciário ou revisor autorizado). A lista vazia de acordos revisados não
prova cobertura nem conformidade.

### `POST /analise/companhias/{codigo_cvm}/obrigacoes-contratuais`

Exige token de sistema ou usuário administrador e aceita um lote atômico de até 500 registros. Cada
item precisa de uma evidência com localizador documental (documento e seção/página/linha) ou URL e
hash. A chave idempotente é companhia, `record_type`, `registro_id` e `revisao`: uma repetição de
conteúdo igual é idempotente; conteúdo divergente na mesma revisão retorna `409`. Para corrigir um
fato, acrescente uma nova revisão sem apagar a anterior. `revisor_id` deve identificar a revisão
analítica e não é inferido do usuário que autenticou a gravação.

Os payloads são discriminados por `record_type`:

| Tipo | Conteúdo principal |
| --- | --- |
| `acordo` | Instrumento/série, emissor, devedor, garantidores, moeda, escopo, responsável pelos testes, vigência e cláusula. `acordo_id` deve ser igual ao `registro_id`. |
| `covenant` | ID e definição financeira, escopo, contas e ajustes, unidade, janela, comparador, limite e datas de teste. |
| `covenant_test` | Covenant, data, comparador/limite, valor medido, resultado calculado e resultado verificado separados. |
| `breach` | Covenant e teste afetados, estado da violação, prazo de cura e retirada. A violação original permanece no histórico após waiver ou cura. |
| `waiver` | Covenant, IDs exatos dos testes cobertos, período de eficácia, condições, implementação e retirada. |
| `cash_leg` | ID estável da parcela, vencimento original, valor e moeda. |
| `maturity_change` | IDs das parcelas, datas/condições e base da alteração; aceleração por cross-default exige referência ao respectivo evento. |
| `cross_default` | Acordos de origem e afetado, cláusula e estado do gatilho/condições. Confirmar ambos requer revisor e evidência versionada. |
| `proceeding` | `event_id` do ato, `case_id` do processo, órgão, entidade afetada, etapa publicada, exposições, valor divulgado e relações com outros atos. |
| `coverage` | Documento DFP/ITR, contratos divulgados/revisados, valores reconciliados, diferenças e lacunas. |

Para termos materiais não publicados, registre a cláusula em aberto e o responsável por esclarecê-la.
Não use `false`, array vazia ou ausência de registro como prova de que não há descumprimento ou de que
todo o livro de dívida foi revisado.
