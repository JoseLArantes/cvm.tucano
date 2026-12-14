# PostgreSQL e PgBouncer

## Configuracao entregue

O chart instala PgBouncer 1.26.1 com imagem fixada por digest, `Service` ClusterIP na porta 6432, `pool_mode=transaction`, autenticacao SCRAM-SHA-256 e TLS `verify-full` ate `ds.beakcloud.com`. A instalacao e o uso pelos clientes sao controles separados:

| Chave Helm | Padrao | Efeito |
| --- | --- | --- |
| `postgresTls.enabled` | `false` | Monta a CA e configura TLS `verify-full` nas conexoes diretas da aplicacao e do Alembic. |
| `pgbouncer.enabled` | `false` | Cria o Deployment e o Service do PgBouncer. Exige `postgresTls.enabled=true`. |
| `pgbouncer.clientEnabled` | `false` | Mantem API, workers e Beat conectados diretamente ate validacao do pooler. |
| `ENABLE_PROMETHEUS_METRICS` | `false` | Permanece desligado. |

O chart nao habilita TLS no servidor PostgreSQL externo. Para ativar, o servidor deve apresentar certificado valido para `ds.beakcloud.com`, a CA deve ser fornecida e o `SELECT 1` autenticado atraves do PgBouncer deve passar. O fluxo atual preserva `DATABASE_URL` direto no Secret; Alembic usa essa conexao direta com TLS mesmo quando a aplicacao usa o pooler.

## Pools e capacidade

O PgBouncer oferece os aliases `cvm_api` e `cvm_workers` para o mesmo banco `cvm`:

| Alias | Pool maximo | Consumidores |
| --- | ---: | --- |
| `cvm_api` | 4 | API |
| `cvm_workers` | 6 | workers e Beat |

O limite inicial e de 10 conexoes servidor por pod PgBouncer. O limite cresce proporcionalmente ao numero de replicas do PgBouncer. `max_client_conn=100` e `query_wait_timeout=10`. No SQLAlchemy, o pool e de 2 conexoes com overflow 1 por processo; no caminho PgBouncer, preparacao automatica do Psycopg fica desligada. Workers Celery descartam o pool herdado apos fork.

Chunks e materializacoes individuais usam `analise_materializacao`. Orquestracao de campanhas e as tres varreduras periodicas usam `analise_materializacao_control`, consumida por worker dedicado com uma replica e concorrencia 1. Cada mensagem periodica expira depois do intervalo configurado. A janela global de chunks e `replicas x concorrencia` do worker (2 chunks no perfil padrao de `1 x 2`); `materializationWorker.maxActiveChunks` define opcionalmente outro limite global. O teto por campanha e aplicado dentro dessa janela.

## Credenciais e TLS

No namespace da aplicacao, forneca:

- Secret `postgres-ca`, chave `ca.crt`: CA que valida o certificado do servidor PostgreSQL.
- Secret `cvm-pgbouncer-auth`, chave `userlist.txt`: usuario da aplicacao e credencial, mais `pgbouncer_monitor` para `SHOW POOLS` e `SHOW STATS`. O arquivo aceita senha em texto claro ou verifier SCRAM. Prefira manter a senha somente nesse Secret; `auth_type=scram-sha-256` continua exigindo SCRAM na autenticacao cliente. Um verifier armazenado precisa ser identico ao do PostgreSQL, inclusive salt e iteracoes.
- Secret da aplicacao com `DATABASE_URL` direto para `ds.beakcloud.com`, banco `cvm`.

Mantenha senha e verifier fora de `values.yaml` e ConfigMaps. O PgBouncer usa a mesma role/passphrase SCRAM que a conexao direta; `DB_PGBOUNCER_DATABASE_NAME` e trocado para `cvm_api` na API e `cvm_workers` nos consumidores.

Renderize os dois modos antes de aplicar:

```bash
helm template tucano-cvm deploy/helm/tucano-cvm --namespace tucano-services
helm template tucano-cvm deploy/helm/tucano-cvm --namespace tucano-services \
  --set postgresTls.enabled=true \
  --set pgbouncer.enabled=true \
  --set pgbouncer.clientEnabled=false
```

Ative TLS direto primeiro, mantendo o pooler desligado. Depois crie o pooler com `clientEnabled=false`, encaminhe localmente o Service e autentique no alias da API:

```bash
kubectl port-forward -n tucano-services svc/tucano-cvm-pgbouncer 16432:6432
psql "host=127.0.0.1 port=16432 dbname=cvm_api user=$PGUSER sslmode=disable" -c "SELECT 1;"
```

O `sslmode=disable` acima trata apenas a conexao local de teste ate o Service. A conexao PgBouncer -> PostgreSQL usa `verify-full` e a CA montada. Nao ative os clientes antes desse teste retornar `1`.

## Observabilidade sem Prometheus

O log HTTP JSON inclui `request_id`, `X-Analise-Source` da resposta, contagem/tempo total/maximo de aquisicao local da conexao e o maximo das aquisicoes acima de 100 ms. Aquisicoes lentas sao destacadas a partir de 100 ms; requisicoes lentas a partir de 1 s. Um timeout local emite `evento=db_pool_timeout` com o mesmo `request_id`. O tempo de aquisicao local inclui espera, pre-ping e abertura de conexao quando necessaria. O console PgBouncer fornece a espera propria do pool servidor:

```bash
psql "host=127.0.0.1 port=16432 dbname=pgbouncer user=pgbouncer_monitor sslmode=disable" \
  -c "SHOW POOLS; SHOW STATS;"
```

Em `SHOW POOLS`, acompanhe `cl_waiting`, `sv_active`, `sv_idle` e `maxwait`. Em `SHOW STATS`, compare `avg_wait_time` e `total_wait_time` entre janelas. Esses tempos sao microssegundos. O endpoint `GET /analise/materializacoes/monitoramento` expoe `fila.materialization_queue_depth` para chunks e `fila.materialization_control_queue_depth` para controle; `null` indica que o Redis nao respondeu e os estados persistidos no PostgreSQL continuam autoritativos.

Antes de ajustar memoria ou indices, habilite e use `pg_stat_statements` no banco `cvm`, com `track_io_timing=on` durante a medicao. `pg_stat_statements` precisa estar em `shared_preload_libraries` e pode exigir reinicio do servidor; `CREATE EXTENSION` e a alteracao de configuracao exigem conta administrativa.

## Troca e reversao

1. Registre p95 de login e fundamentalista com cache frio/quente, origem `X-Analise-Source`, aquisicoes locais, `SHOW POOLS`, `SHOW STATS` e itens materializados por minuto.
2. Valide TLS direto e `SELECT 1` pelo pooler com `clientEnabled=false`.
3. Pare Beat e pause novas admissoes de materializacao. Deixe consumidores processarem mensagens antigas e confirme filas e estados persistidos. Preserve as mensagens Redis.
4. Ative `pgbouncer.clientEnabled=true` para API e workers na mesma revisao. Confirme `cvm_api` para API e `cvm_workers` para workers/Beat.
5. Verifique login, cache, compilacao, CSV/JSON, `COPY`, `SET LOCAL`, locks, perda de conexao, migracao direta e publicacao dos tres sweeps na fila de controle. Compare com a linha de base antes de retomar Beat e o gate.
6. Se houver incompatibilidade ou espera sustentada maior, volte `pgbouncer.clientEnabled=false`. Mantenha TLS direto, consumidor de controle e filas Redis para processar mensagens existentes.

