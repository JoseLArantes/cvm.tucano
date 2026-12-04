---
title: Benchmark financeiro sintético
---

# Benchmark financeiro sintético

Este roteiro mede o caminho PostgreSQL de um membro financeiro em duas capturas: artefato normalizado tipado, COPY para staging, promoção e reconcile. O segundo snapshot altera uma pequena parte das contas e remove outra parte para exercitar o reconcile por escopo.

## Limite da evidência

Não foi encontrado no workspace um ZIP ou CSV real autorizado de ITR 2024. Portanto, este benchmark gera linhas sintéticas com o formato normalizado de uma demonstração ITR 2024. Ele é útil para comparar alterações no caminho de staging e reconcile, mas não comprova desempenho com o layout, volume, cardinalidade ou distribuição de dados do arquivo real da CVM. A issue #16 continua aberta até haver uma medição com um artefato real autorizado e carga concorrente representativa.

O script não baixa arquivos, não usa `DATABASE_URL` e recusa qualquer banco cujo nome não seja exatamente `cvm_benchmark_test`. Ele cria um schema temporário com nome aleatório, executa o benchmark nesse schema e o remove ao terminar. Use uma instância PostgreSQL isolada para esse nome de banco.

## Execução

Suba uma instância PostgreSQL 17 descartável com o banco `cvm_benchmark_test`. Configure `CVM_TEST_POSTGRES_URL` apontando para ela, por exemplo:

```bash
export CVM_TEST_POSTGRES_URL='postgresql+psycopg://cvm:<senha>@host.docker.internal:55452/cvm_benchmark_test'
docker compose run --rm \
  -e CVM_TEST_POSTGRES_URL="$CVM_TEST_POSTGRES_URL" \
  cvm_api python tests/scripts/benchmark_financeiro_typed_staging_postgres.py \
  --rows 100000 \
  --change-percent 1 \
  --remove-percent 5 \
  --concurrent-read-workers 2
```

Use `--concurrent-read-workers 0` para medir sem consultas concorrentes. O limite do script é quatro leitores para manter o ensaio pequeno e reproduzível.

## Campos do relatório

- Cada snapshot mostra tempo e pico de memória Python por fase: metadados, escrita do artefato normalizado, COPY, promoção, reconcile e commit.
- `artifact_bytes` mede o tamanho dos artefatos locais gerados nos dois snapshots. Não mede upload ou latência do Artifact Store S3.
- `wal_bytes` é a diferença de LSN observada no banco isolado durante cada snapshot. O valor fica nulo se a conta não puder consultar os LSNs.
- `promotion`, `removed_rows` e `canonical_rows` registram atualizações, remoções e o tamanho final do escopo.
- Quando habilitados, os leitores concorrentes fazem contagens no escopo canonico e o relatorio apresenta p50/p95 das consultas e erros.
- O caminho PostgreSQL com staging tipado executa `ANALYZE` nas colunas de escopo do destino e do staging imediatamente antes do `DELETE` de reconcile. O tempo dessa atualização de estatísticas está incluído em `reconcile`.
- `ANALYZE` examina as relações inteiras e pode serializar com outro `ANALYZE` da mesma tabela. O ensaio de 10 mil linhas não mediu escritores concorrentes. Antes de aumentar a concorrência em produção, meça o custo dessa etapa com mais de um membro/worker e observe a espera entre workers; o lock permite consultas comuns, mas disputa manutenção concorrente.
- `--explain-reconcile` coleta o plano estimado depois do reconcile cronometrado, sem `EXPLAIN ANALYZE`; assim, essa inspeção não aquece nem muda o plano medido.

## Ensaio sintético de 10 mil linhas

No PostgreSQL 17 descartável, com 10.000 linhas no snapshot inicial e 9.500 no segundo, 1% de alteração e 5% de remoção, o reconcile com `ANALYZE` no fluxo levou 55 ms no snapshot inicial e 93 ms no delta. O relatório registrou 95 atualizações, 500 remoções, 18,3 MB de artefatos locais, 77,3 MB de WAL e pico de memória Python por fase de 2,35 MB. A captura pós-medição mostrou `Hash Anti Join` no plano do snapshot inicial e `Hash Right Anti Join` no delta.

No diagnóstico sintético anterior, sem atualizar as estatísticas antes do reconcile, o plano escolheu `Nested Loop Anti Join`; o reconcile levou 9,2 s no snapshot inicial e 14,4 s no delta. Os dois ensaios usaram zero leitores concorrentes. A comparação aponta estatísticas desatualizadas como causa do plano caro nesse volume sintético; ela não permite extrapolar latência para o ITR real ou para tabelas maiores.

Em 04/12/2026, uma execução com PostgreSQL 17.12, 100.000 linhas iniciais, 1% de conteúdo alterado, 5% de retirada e dois leitores concorrentes terminou sem erros de leitura. O probe obteve 1.093 amostras, com p50 de 37 ms e p95 de 188 ms; o pico de memória Python foi 2,35 MiB, o volume total de artefatos locais foi 183,2 MB e o WAL observado foi 875,8 MB. O payload e as consultas leitoras são sintéticos, e não houve escritores concorrentes. Esses números demonstram o comportamento desse ensaio isolado, não representam um ZIP de ITR ou uma carga de produção.

Guarde o JSON completo junto ao hash do código, configuração de PostgreSQL e recursos concedidos. Compare execuções com o mesmo número de linhas, chunking, imagem, parâmetros do banco e concorrência. Não use esse resultado sintético como baseline de produção nem para afirmar throughput de ITR 2024 real.
