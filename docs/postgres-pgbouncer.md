# PostgreSQL e PgBouncer

## Estado entregue pelo chart

O chart suporta PgBouncer 1.26.1 com imagem CloudNativePG fixada por digest e um `Service` ClusterIP na porta 6432. O pooler e o uso pela aplicacao sao controles separados:

- `pgbouncer.enabled=false`: nao cria o Deployment nem o Service.
- `pgbouncer.clientEnabled=false`: API, workers e Beat continuam usando o `DATABASE_URL` direto.
- `postgresTls.enabled=false`: conexoes diretas e migracoes nao recebem parametros TLS pelo chart.
- `ENABLE_PROMETHEUS_METRICS=false`: permanece desligado.

O caminho para ativar o pooler exige que o PostgreSQL externo apresente um certificado valido para `ds.beakcloud.com` e que a CA correspondente esteja disponivel em um Secret. O chart nao altera a configuracao do servidor PostgreSQL. A imagem e publicada em [CloudNativePG PgBouncer](https://github.com/cloudnative-pg/pgbouncer-containers/pkgs/container/pgbouncer/versions).

## Topologia e limites

O PgBouncer abre dois aliases para o mesmo banco PostgreSQL:

| Alias no pooler | Consumidores | Conexoes PostgreSQL maximas |
| --- | --- | ---: |
| `cvm_api` | API | 4 |
| `cvm_workers` | workers e Beat | 6 |

O total inicial e de ate 10 conexoes servidor. Cada pod PgBouncer aplica esses limites localmente; replicas adicionais multiplicam o teto. Comece com uma replica e aumente os pools somente depois de conferir o limite do servidor.

O cliente usa SCRAM-SHA-256 e o pool funciona em `transaction`. `max_client_conn=100` limita clientes conectados e `query_wait_timeout=10` limita a espera por uma conexao PostgreSQL. O SQLAlchemy fica em `pool_size=2`, `max_overflow=1` e `pool_pre_ping=true` por processo. Em modo pooler, o Psycopg usa `prepare_threshold=None`; workers Celery descartam o pool herdado apos o fork. Alembic continua usando a URL direta com TLS.

O limite global de chunks de materializacao acompanha `replicas x concorrencia` do worker. No perfil atual do chart, `1 x 2` admite no maximo 2 chunks entre `queued` e `running`, com no maximo uma campanha ativa. `materializationWorker.maxActiveChunks` pode impor um teto global menor ou maior; `0` deriva a janela da capacidade. `ANALISE_MATERIALIZACAO_MAX_ACTIVE_CHUNKS_PER_CAMPAIGN` aplica o limite por campanha dentro da janela.

## Secrets e validacao antes da ativacao

Crie previamente, em `tucano-services`, os Secrets referenciados pelo chart:

- `postgres-ca`, com a chave `ca.crt` contendo a CA que valida o certificado apresentado por `ds.beakcloud.com`.
- `cvm-pgbouncer-auth`, com a chave `userlist.txt`. Cada linha usa o formato PgBouncer `"usuario" "senha-ou-verifier"`. A entrada da aplicacao pode guardar a senha em texto claro dentro desse Secret; `auth_type=scram-sha-256` ainda exige SCRAM entre o cliente e o pooler. Se for armazenado um verifier SCRAM, ele precisa ser identico ao do PostgreSQL, incluindo salt e iteracoes. Inclua tambem `pgbouncer_monitor` para consultar o console administrativo.

O `DATABASE_URL` continua guardado no Secret da aplicacao e deve apontar diretamente para `ds.beakcloud.com`, banco `cvm`. O codigo troca host, porta e nome do alias apenas no engine da aplicacao quando `DB_USE_PGBOUNCER=true`. Nao coloque senha ou verifier em `values.yaml` ou ConfigMap.

Primeiro valide a conexao direta com TLS, mantendo o uso do pooler desligado:

```bash
helm upgrade --install tucano-cvm deploy/helm/tucano-cvm \
  --namespace tucano-services \
  --set postgresTls.enabled=true \
  --set pgbouncer.enabled=false \
  --set pgbouncer.clientEnabled=false
```

Com a CA montada no pod, uma conexao direta autenticada precisa validar nome e cadeia:

```bash
psql "host=ds.beakcloud.com port=5432 dbname=cvm user=$PGUSER sslmode=verify-full sslrootcert=/etc/tucano/postgres-ca/ca.crt" \
  -c "SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid();"
```

Em seguida, crie o pooler sem mudar os clientes da aplicacao:

```bash
helm upgrade --install tucano-cvm deploy/helm/tucano-cvm \
  --namespace tucano-services \
  --set postgresTls.enabled=true \
  --set pgbouncer.enabled=true \
  --set pgbouncer.clientEnabled=false
```

Valide autenticacao pelo alias `cvm_api` antes de alterar `pgbouncer.clientEnabled`. Encaminhe a porta do Service para localhost e execute um `SELECT 1` autenticado com as credenciais da aplicacao:

```bash
kubectl port-forward -n tucano-services svc/tucano-cvm-pgbouncer 16432:6432
psql "host=127.0.0.1 port=16432 dbname=cvm_api user=$PGUSER sslmode=disable" -c "SELECT 1;"
```

O trafego do cliente ate o Service e interno ao cluster; `sslmode=disable` nesta verificacao evita tentar TLS cliente. A conexao do PgBouncer ate PostgreSQL permanece obrigatoriamente em `verify-full`. Nao prossiga se o comando nao autenticar e retornar `1`.

## Medicao de fila e consultas

Para separar espera pelo backend e tempo de execucao, conecte-se ao banco administrativo `pgbouncer` como `pgbouncer_monitor`:

```bash
psql "host=127.0.0.1 port=16432 dbname=pgbouncer user=pgbouncer_monitor sslmode=disable" \
  -c "SHOW POOLS; SHOW STATS;"
```

Em `SHOW POOLS`, acompanhe `cl_waiting`, `sv_active`, `sv_idle` e `maxwait`. Em `SHOW STATS`, compare `avg_wait_time` e `total_wait_time` entre janelas equivalentes; os tempos sao expressos em microssegundos. `cl_waiting` ou `maxwait` persistentemente crescentes indicam falta de conexoes servidor ou tempo excessivo nas transacoes.

As respostas HTTP mantem `X-Analise-Source` para distinguir `redis_cache`, `redis_cache_wait`, `db_snapshot`, `compiled_canonical` e `compiled_runtime`. Logs JSON incluem `request_id`, `x_analise_source` quando presente, quantidade e tempo total/maximo de aquisicao local, e aquisicoes acima de 100 ms. Requisicoes acima de 1 s sao destacadas. Timeout do pool local gera `evento=db_pool_timeout`, correlacionado pelo mesmo `request_id`. Essa medicao local cobre a aquisicao da conexao SQLAlchemy, incluindo espera, pre-ping e criacao quando necessaria; `SHOW POOLS`/`SHOW STATS` medem separadamente a espera no PgBouncer.

O endpoint `GET /analise/materializacoes/monitoramento` expoe `fila.materialization_queue_depth` para chunks e `fila.materialization_control_queue_depth` para orquestracao e varreduras. Ambos podem ser `null` se o Redis estiver indisponivel. Estados de campanhas, itens e chunks no PostgreSQL continuam autoritativos.

### `pg_stat_statements` e I/O

Confirme primeiro se a biblioteca esta carregada:

```sql
SHOW shared_preload_libraries;
SHOW track_io_timing;
```

Se `pg_stat_statements` ainda nao estiver em `shared_preload_libraries`, a conta administrativa deve adiciona-la preservando as outras bibliotecas e reiniciar o PostgreSQL. Depois, instale a extensao no banco `cvm` e habilite temporariamente a medicao de I/O:

```sql
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
ALTER SYSTEM SET track_io_timing = on;
SELECT pg_reload_conf();
```

Ordene por tempo total para priorizar consultas que mais consomem o banco; compare leituras compartilhadas e blocos temporarios antes de alterar memoria ou criar indices:

```sql
SELECT queryid, calls, mean_exec_time, total_exec_time,
       shared_blks_read, temp_blks_written, blk_read_time,
       temp_blk_read_time, temp_blk_write_time
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 20;
```

## Ativacao gradual e reversao

1. Registre a linha de base: p95 de login e fundamentalista com cache frio/quente, origem `X-Analise-Source`, aquisicao SQLAlchemy, `SHOW POOLS`, `SHOW STATS` e itens materializados por minuto sob carga equivalente.
2. Valide TLS direto e `SELECT 1` pelo pooler com `cvm_api`. Mantenha `pgbouncer.clientEnabled=false` ate ambas as verificacoes passarem.
3. Pare Beat e pause novas admissoes de materializacao pelo endpoint de controle. Deixe os consumidores processarem mensagens antigas; confirme profundidades das duas filas e estados persistidos antes da troca. Nao apague nem recrie filas Redis.
4. Ative `pgbouncer.clientEnabled=true` na mesma revisao Helm para API e workers. O alias da API e `cvm_api`; workers e Beat usam `cvm_workers`. Alembic permanece direto com TLS.
5. Confirme login, cache quente/frio, compilacao do fundamentalista, exportacoes, `COPY`, `SET LOCAL`, locks, perda de conexao e migracao direta. Verifique que Beat publica os tres sweeps em `analise_materializacao_control` com expiracao igual ao intervalo.
6. Compare as mesmas medidas da linha de base. Retome o gate e Beat somente apos confirmar os consumidores, filas e estados.

Se erros de compatibilidade aparecerem ou a espera piorar de forma sustentada, reverta apenas `pgbouncer.clientEnabled=false`, mantendo TLS direto, workers de controle e mensagens Redis. Depois compare a recuperacao e investigue os dados de `pg_stat_statements` e do console PgBouncer.
