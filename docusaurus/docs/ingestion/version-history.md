---
title: Histórico consultável de arquivos ingeridos
sidebar_position: 7
---

# Histórico consultável de arquivos ingeridos

O histórico versionado conserva os valores capturados em cada ingestão e permite consultar uma versão ou comparar duas publicações por identidade de registro. Ele complementa o histórico operacional de runs, o inventário de members e os eventos antigos de alteração de campos do domínio.

## O que é armazenado

Cada versão pertence à combinação de fonte, ano, arquivo lógico, member e `row_kind`. Ela registra o SHA-256 do conteúdo recebido, a versão do contrato, `identity_strategy`, a linhagem, a cobertura, as contagens e a referência para um artefato JSONL comprimido. `identity_strategy` informa se o adapter declarou uma chave natural ou se a comparação usa conteúdo e multiplicidade de ocorrências. O artefato contém os valores capturados, não apenas um diff.

Os adapters mantêm registros normalizados para CADASTRO, ISIN, DFP, ITR, FRE, FCA, IPE, VLMO, FII e CGVN. Os pacotes processados também mantêm `row_kind=raw_csv`, inclusive para members com adapter especializado e para members sem adapter. O ISIN conserva as linhas lidas dos arquivos TXT como `raw_text`. Assim, é possível consultar os valores recebidos e, quando houver adapter, os campos normalizados com a chave natural do domínio.

Em projeções normalizadas, `values` contém apenas os valores comparáveis. Metadados de captura e campos internos (`arquivo_origem`, `ano_origem`, `linha_origem`, `companhia_id`, `hash_origem`, `normalized_hash`, `natural_key` e `row_kind`) ficam fora dessa projeção e não geram alterações de negócio. `raw_csv` e `raw_text` preservam os valores recebidos.

Nos registros normalizados, a chave natural é usada somente quando o adapter declara uma identidade estável para aquele dataset. Nos demais casos, a identidade deriva do conteúdo canônico e da quantidade de ocorrências idênticas. Posição da linha não define identidade. Reordenar linhas não gera mudanças. Quando um valor muda sem uma chave estável, o diff mostra a ocorrência anterior como retirada e a nova como inclusão, pois não há evidência para afirmar que são o mesmo registro.

## Contrato de identidade por dataset

Cada entrada de `source_registry` resolve uma política de histórico com estratégia de identidade, campos ou conteúdo usados como chave, projeção comparável, tratamento de variantes, evidência de cobertura completa, regra de retirada, regra para arquivo vazio e versão do contrato. `all_source_rows_valid` exige que todas as linhas passem pela normalização; `all_source_rows_decoded` é usado quando a representação histórica é bruta e exige que todo o conteúdo seja decodificado. A obrigatoriedade do membro continua declarada no dataset e determina se sua ausência invalida a cobertura do pacote. Os testes percorrem todas as entradas CVM e auxiliares do catálogo; um novo dataset recebe o fallback declarado até que uma chave natural seja revisada.

O fallback de conteúdo compara ocorrências de valores canônicos e preserva duplicatas sem pareá-las por posição. A ausência de registro só significa retirada quando a captura tem cobertura completa. O fallback de arquivo vazio é parcial e não pode avançar o head nem autorizar retirada. Membros desconhecidos encontrados no inventário são capturados como CSV genérico, sem receber uma identidade de negócio inventada.

Alguns adapters declaram `natural_key_or_content_hash_multiset`: no IPE, a identidade é `protocolo_entrega + tipo + versao`; no VLMO documental, é `protocolo_entrega + versao`. O protocolo é usado somente quando está presente. Sem ele, a linha recebe identidade por conteúdo e ocorrências, em um namespace separado da chave natural. Assunto, link, posição da linha e `row_fingerprint` não compõem essas identidades.

As decisões de identidade específicas das famílias ainda sem chave estável estão resumidas abaixo. Os adapters executam a normalização normal do pipeline antes de persistir os valores; a tabela descreve a comparação histórica, que pode diferir das chaves usadas para reconcile e promoção.

| Fonte e representação | Identidade histórica | Como interpretar uma mudança |
|---|---|---|
| FRE: cabeçalho de documento | `id_documento + versao` | Link, categoria e outros campos editáveis do mesmo documento são atualizações. |
| FRE: quadros normalizados sem identificador estável | Hash semântico + ocorrências | Uma edição sem chave comprovada aparece como retirada e inclusão. Reordenação e deslocamento de linha não mudam o resultado; duplicatas preservam multiplicidade. |
| FCA: cabeçalho de documento | `id_documento + versao` | Alterações de metadados do mesmo documento são atualizações. |
| FCA: datasets filhos | Hash semântico + ocorrências | Não pareia linhas pela ordem nem pelas chaves relacionais usadas na promoção. Edição aparece como retirada e inclusão. |
| IPE: documento | `protocolo_entrega + tipo + versao`; sem protocolo, hash semântico + ocorrências | Assunto e link são valores, não identidade, quando há protocolo. Sem protocolo não se presume que duas linhas parecidas sejam o mesmo documento. |
| VLMO: documento | `protocolo_entrega + versao`; sem protocolo, hash semântico + ocorrências | O protocolo da entrega ancora atualizações documentais. |
| VLMO: consolidado | Hash semântico + ocorrências | `linha_origem` é proveniência e não identidade; valores editados aparecem como retirada e inclusão. |
| CGVN: documento | `id_documento + versao` | Correções de campos do documento permanecem comparáveis sob a identidade documental. |
| CGVN: prática | `cnpj_companhia + data_referencia + id_documento + versao + id_item` | O ID oficial do item é usado como identidade; `linha_origem` continua apenas como proveniência, mesmo que participe de chaves operacionais de promoção. |
| Membro tabular sem mapeamento | Células decodificadas, hash semântico + ocorrências | O histórico registra conteúdo genérico sem inventar uma identidade de domínio. |

FRE, FCA e VLMO consolidado dependem de comparação por ocorrências para representações sem chave segura. Isso evita pareamento especulativo: quando um valor muda, a API apresenta a ocorrência anterior como retirada e a nova como inclusão. A política e a cobertura de cada dataset continuam auditáveis em `source_registry`.

As duas entregas globais do CADASTRO (`cad_cia_aberta.csv` e `cad_cia_estrang.csv`) fazem parte do catálogo sem ano. `EMISSOR.txt` e `NUMERACA.TXT` do ISIN são entradas auxiliares do catálogo histórico, com versões brutas e projeções normalizadas; elas não são fontes CVM agendáveis.

Campos ausentes são diferentes de campos presentes com `null`. Em `changed_fields`, a ausência aparece como `{"$missing": true}` no lado que não tinha o campo. Valores decimais preservam sua representação textual e a ordem de listas é significativa; valores de coleções `set` são ordenados para produzir uma representação determinística.

Em `raw_csv`, o cabeçalho é preservado como um registro estrutural (`values.record_type=header`). Linhas com cabeçalhos únicos e largura compatível usam um mapa de coluna para valor em `values.fields`; cabeçalhos duplicados ou linhas com largura diferente preservam as células em lista. Por isso, `total_records` e as contagens desse `row_kind` incluem o cabeçalho. Se a CVM reordenar as colunas, as linhas continuam comparáveis pelos nomes das colunas; o próprio registro estrutural do cabeçalho registra a alteração de ordem. Os adapters normalizados expõem campos nomeados em `values`.

## Cobertura e publicação

Uma versão `complete` prova que o escopo foi capturado integralmente e pode servir para inferir retiradas. Uma versão `partial` permanece consultável, com o motivo de cobertura, mas não avança o head comparável e não serve para concluir que uma linha desapareceu. O reconciliador financeiro também não remove linhas canônicas quando o membro não tem cobertura completa.

Cada versão é imutável. O head é um ponteiro atualizado na mesma transação SQL que publica a versão. Uma mudança de contrato começa uma nova base comparável quando o arquivo é reprocessado; como os bytes do arquivo podem continuar iguais, solicite uma reimportação forçada para aplicar um novo contrato a um arquivo que seria ignorado pela deduplicação. Versões de contratos ou estratégias de identidade diferentes não podem ser comparadas automaticamente. Artefatos são comprimidos e endereçados por SHA-256, permitindo reutilizar o mesmo objeto quando o conteúdo é idêntico.

O pipeline grava linhas em lotes e usa SQLite temporário em disco para preparar e ordenar snapshots, reduzindo o uso de memória proporcional ao tamanho do arquivo. No backend S3, cada camada e manifesto é lido de volta após o upload e validado por SHA-256 e tamanho antes da transação que publica a referência. Uma falha posterior de transação pode deixar um objeto sem referência, embora uma repetição do mesmo conteúdo reutilize o mesmo endereço. O coletor automático desses objetos ainda não faz parte do fluxo.

## Primeira captura após ativação

O histórico começa quando um escopo é capturado pela primeira vez. Runs antigas, sem artefato histórico, continuam disponíveis para auditoria operacional, mas a API não consegue reconstruir retroativamente os valores removidos do banco.

Se o conteúdo atual da CVM tiver o mesmo SHA de uma execução antiga, o pipeline detecta que faltam versões completas e processa novamente o arquivo para estabelecer o baseline. Depois de capturar todos os members obrigatórios, futuras verificações sem mudança voltam a ser ignoradas normalmente. A captura inicial representa o conteúdo atual na CVM; ela não reconstitui versões intermediárias que nunca foram preservadas.

## Artifact Store e configuração

No Docker Compose, use armazenamento local compartilhado entre API e workers:

```dotenv
INGESTION_HISTORY_STORAGE_BACKEND=local
INGESTION_HISTORY_ENABLED_SOURCES=cadastro,isin,dfp,itr,fre,fca,ipe,vlmo,cgvn,fii
INGESTION_HISTORY_STORAGE_PREFIX=ingestion-history/
```

O padrão grava em `STORAGE_DIR/ingestion-history`. No Compose do projeto, os containers montam o workspace em `/app`, portanto compartilham esse diretório. Em outros ambientes com mais de um pod, armazenamento local só é válido se todos os pods enxergarem o mesmo volume persistente.

No S3, a publicação usa `If-None-Match: *` quando o modelo do cliente oferece escrita condicional, evitando criar outra versão física para uma chave SHA-256 já existente. Se o endpoint não aceitar essa condição ou a versão do cliente não a conhecer, o backend tenta localizar a chave com `HEAD` e só a reutiliza depois de validar tamanho e checksum. Se não puder confirmar que a chave está ausente ou íntegra, a publicação falha sem sobrescrever o objeto. Sem suporte a escrita condicional, duas publicações simultâneas ainda podem gravar cópias físicas iguais; isso não muda a referência lógica e deve ser verificado no provedor da implantação.

### Coleta controlada de objetos órfãos

Uploads interrompidos antes do commit podem deixar objetos sem referência. A coleta é manual e começa em modo de relatório, sem excluir nada:

```bash
docker compose run --rm cvm_api python -m app.services.ingestion.history_artifact_gc
```

O relatório mostra objetos examinados, referenciados, órfãos, elegíveis e bytes recuperáveis. A janela padrão é de 14 dias e o mínimo é de um dia. Para executar a exclusão, use PostgreSQL e passe `--apply` após revisar o dry-run:

```bash
docker compose run --rm cvm_api python -m app.services.ingestion.history_artifact_gc --grace-days 14 --apply
```

O coletor marca os objetos alcançáveis por todos os manifests de membros e pacotes. Se um manifest referenciado estiver indisponível, corrompido ou incompatível, ou se a paginação do inventário falhar, a operação aborta antes da primeira exclusão. Durante a aplicação, um lock advisory exclusivo bloqueia novas publicações históricas; os workers atuais adquirem o lock compartilhado antes de gravar objetos. Antes de executar em produção, confirme que todas as réplicas API e workers foram atualizadas para essa versão. A coleta não é periódica e nunca remove uma versão ainda referenciada. Para S3 com versionamento, conceda `ListBucket`, `ListBucketVersions`, `DeleteObject` e `DeleteObjectVersion` no prefixo histórico. Se o endpoint responder explicitamente que `ListObjectVersions` não é implementado (como o Cloudflare R2), o coletor usa `DeleteObject` e confirma a ausência do objeto com `HeadObject`; conceda também `GetObject`, exigido por essa verificação. Esse fallback remove o objeto visível pela chave e não afirma apagar versões históricas que o provedor não permite enumerar. Falhas de permissão, rede ou paginação continuam abortando a coleta. `eligible_bytes` informa o tamanho dos objetos visíveis listados, não a soma de cópias não correntes. O modo de relatório não reserva objetos; repita-o antes de cada aplicação.

Uma exclusão S3 não é transacional: se o serviço falhar no meio da fase de remoção, alguns objetos órfãos elegíveis já podem ter sido removidos e os demais permanecerão para uma nova execução. A falha não autoriza excluir chaves marcadas como referenciadas. O inventário usa `ListObjectsV2`, portanto uma chave escondida por um delete marker atual não aparece entre os objetos candidatos; audite o versionamento do bucket separadamente se houve exclusão manual ou histórica fora deste backend.

### Backup e restauração

Os manifests, heads e metadados no PostgreSQL e os objetos endereçados por SHA-256 compõem um único conjunto de recuperação. Para restaurar um backup PostgreSQL, o Artifact Store precisa reter todos os objetos alcançáveis pelos manifests daquele ponto e seus bytes devem passar pela verificação de tamanho e SHA-256. Objetos adicionais são inofensivos; referências sem objeto íntegro não podem ser reconstruídas pelo banco.

Restaure os objetos e depois o banco; mantenha API, workers e coletor parados até os dois lados estarem restaurados. As leituras falham fechadas com `503` se um manifesto, camada ou checksum estiver ausente ou inválido. O coletor considera as referências do banco ativo, não as referências exclusivas de backups antigos. Enquanto um backup PostgreSQL antigo continuar sendo um ponto de recuperação suportado, retenha também os objetos que ele referencia ou não execute a coleta com `--apply`. A restauração integrada com o Artifact Store de produção e a política de retenção dos pontos de recuperação ainda precisam de validação operacional na issue de rollout.

### Benchmark de snapshots e diffs

O harness `tests/scripts/benchmark_history_artifacts_postgres.py` mede baseline, delta com alteração/retirada, primeira página de registros e diff, pico de memória Python, WAL e bytes/objetos locais. Ele usa linhas sintéticas, sem depender dos arquivos da CVM. A execução cria e remove um schema aleatório e aceita apenas host local e banco dedicado chamado `cvm_benchmark_test`:

```bash
export CVM_TEST_POSTGRES_URL='postgresql+psycopg://<usuario>:<senha>@host.docker.internal:5432/cvm_benchmark_test'
docker compose run --rm -e CVM_TEST_POSTGRES_URL cvm_api \
  python -m tests.scripts.benchmark_history_artifacts_postgres --rows 100000 \
  --change-percent 1 --remove-percent 1
```

O resultado é sintético e usa Artifact Store local; não representa latência/custo de S3 nem substitui uma medição com um ZIP CVM autorizado. O guard de host e banco impede que o script aplique DDL em uma conexão remota ou em um banco com outro nome.

Em 04/12/2026, o ensaio com PostgreSQL 17.12, 100.000 linhas na base, 1% de conteúdo alterado e 1% de linhas removidas registrou pico de memória Python de 2,04 MiB e 1,14 MB de WAL; `ingestion_rows` permaneceu vazio. A primeira página de registros levou 55 ms e a primeira página do diff, 674 ms. O baseline gerou 9,61 MB em 257 objetos; após o delta, as duas versões somavam 10,09 MB em 514 objetos. Como as mudanças sintéticas foram distribuídas por chaves hash, elas tocaram as 256 partições; o delta escreveu uma camada por partição e o manifesto. As fases SQLite/publish levaram 22,33/16,32 s no baseline e 20,03/21,25 s no delta. Foi uma execução local, sem leitores ou escritores concorrentes; os tempos não são uma meta de produção e não estimam S3.

No Helm, o histórico fica inicialmente desabilitado: `INGESTION_HISTORY_ENABLED_SOURCES` é vazio até que o backend durável tenha sido validado. O chart usa S3 compatível e exige o nome do bucket quando alguma fonte estiver habilitada. Um bucket já usado pelo Radar pode ser compartilhado desde que o prefixo do histórico seja separado; neste cluster usamos `tucano-cvm` com `ingestion-history/`, enquanto o Radar grava sob `radar-cvm/`. É possível apontar `secretEnv` para as chaves R2 já existentes; para novos ambientes, prefira credenciais com permissões limitadas ao prefixo histórico. As fontes podem ser ativadas por grupos ou todas juntas após validar as permissões do backend:

```yaml
env:
  INGESTION_HISTORY_STORAGE_BACKEND: s3
  INGESTION_HISTORY_ENABLED_SOURCES: cadastro,isin,dfp,itr,fre,fca,ipe,vlmo,cgvn,fii
  INGESTION_HISTORY_STORAGE_PREFIX: ingestion-history/
  INGESTION_HISTORY_S3_ENDPOINT_URL: https://<account-id>.r2.cloudflarestorage.com
  INGESTION_HISTORY_S3_BUCKET: tucano-cvm
  INGESTION_HISTORY_S3_REGION: auto
secretEnv:
  INGESTION_HISTORY_S3_ACCESS_KEY_ID:
    secretName: cvm-secret
    secretKey: RADAR_CVM_R2_ACCESS_KEY_ID
  INGESTION_HISTORY_S3_SECRET_ACCESS_KEY:
    secretName: cvm-secret
    secretKey: RADAR_CVM_R2_SECRET_ACCESS_KEY
```

O arquivo `deploy/helm/tucano-cvm/values-production-history-r2.yaml` guarda este overlay sem valores secretos. API, workers, scheduler e job de migração recebem a mesma configuração e aliases das credenciais. Nunca coloque valores de credenciais em `values.yaml` ou ConfigMap. Para uma ativação com migrações pendentes, habilite o job de migration durante o upgrade e volte `migration.enabled` para `false` depois do sucesso. O chart rejeita a ativação S3 sem bucket e o modo local sem PVC compartilhado. O container também precisa de espaço temporário local para gerar o SQLite e JSONL antes do upload.

Para ativar o próximo grupo, altere somente a lista de fontes, preservando backend, bucket e Secret. O valor vazio desliga a captura sem apagar as versões já publicadas; APIs continuam permitindo consulta a versões existentes. O código local usa todas as fontes por padrão, e Compose permite limitar a mesma lista para reproduzir o rollout. Habilite os dois valores `cadastro,isin` no primeiro grupo, pois ISIN possui uma execução própria embora pertença ao mesmo grupo operacional.

Antes do deploy, aplique as migrations atuais com `alembic upgrade head` (ou habilite o Job de migration do chart). Para reversão da aplicação, mantenha as tabelas e os objetos históricos; as migrations são aditivas e os dados capturados não devem ser removidos.

## Endpoints

Todos os endpoints abaixo exigem token administrativo. `GET /ingestion/historico/versoes` lista versões de membro e pacote, discriminadas por `resource_type`, e aceita `file_id`, `run_id`, `sha256`, `cursor` e `limit` (máximo 200). Para pacotes, a listagem contém contagens e `inventory_included=false`; `GET /ingestion/historico/versoes/{version_id}` retorna o manifesto detalhado. Use o `row_kind` do manifesto de membro para distinguir uma representação normalizada de `raw_csv` ou `raw_text`.

`GET /ingestion/historico/versoes/{version_id}/registros` consulta os valores de uma projeção de membro, com `cursor`, `limit` (máximo 500) e filtro JSON `key`. O ID pode identificar uma versão `member` ou um manifesto `package`. Para pacote, `member_name` é obrigatório; se houver mais de um `row_kind` para esse membro, informe também `row_kind`. O corpo retorna o ID do pacote em `version_id` e a projeção selecionada em `history_version_id`.

`GET /ingestion/historico/versoes/{version_id}/alteracoes` compara uma versão de membro com a base completa adjacente. Para um manifesto `package`, sem `member_name` compara a estrutura do inventário; com `member_name` compara os registros e pode exigir `row_kind`. `base_version_id` permite selecionar uma base ancestral do mesmo escopo e contrato. `change_type` aceita `added`, `removed`, `updated` e `variants_changed` para registros; comparações estruturais aceitam `added`, `removed` e `updated`. `key` filtra por chave natural. A resposta é paginada. `changed_fields` só aparece quando o pareamento por identidade é inequívoco.

`GET /ingestion/historico/pacotes` lista manifestos de pacote e aceita os mesmos filtros de escopo. A listagem informa contagens e traz `inventory_included=false`; `GET /ingestion/historico/pacotes/{package_version_id}` retorna o inventário completo, cobertura, resumo estrutural adjacente e os links `history_version_ids` de cada membro (`inventory_included=true`). `GET /ingestion/historico/pacotes/{package_version_id}/alteracoes` compara a estrutura de dois inventários: inclusão, retirada autorizada por cobertura completa ou alteração de hash/cabeçalho/estado. Essa comparação não abre nem percorre os artefatos de linhas.

As respostas operacionais de `/ingestion/runs`, `/ingestion/runs/{run_id}/members`, `/ingestion/files`, `/ingestion/files/{file_id}`, `/ingestion/members` e timelines de membro incluem `history_references`. Cada referência informa `resource_type`, `id`, `href`, `file_id`, SHA-256 e `coverage_status`, `coverage_complete` e `coverage_reason`. Arquivos compactados e runs de pacote apontam para manifestos; arquivos simples e membros apontam para as projeções normalizadas ou brutas vigentes. A lista vazia indica que não há uma captura publicada correspondente. As referências não mudam a semântica de `change_summary` operacional nem de `/ingestion/alteracoes`.

Exemplo para consultar a estrutura de um pacote:

```bash
curl -H 'Authorization: Bearer <token-admin>' \
  'https://cvm.tucano.beakcloud.com/ingestion/historico/versoes/<package_version_id>'
```

Use um `history_version_id` do manifesto ou informe o `package_version_id` junto do membro para recuperar valores:

```bash
curl -G 'https://cvm.tucano.beakcloud.com/ingestion/historico/versoes/<package_version_id>/registros' \
  -H 'Authorization: Bearer <token-admin>' \
  --data-urlencode 'member_name=dfp_cia_aberta_BPA_con_2024.csv' \
  --data-urlencode 'row_kind=dfp_demonstracao' \
  --data-urlencode 'limit=100'
```

Uma versão ou base inexistente retorna `404`; ausência de base, incompatibilidade de contrato ou cobertura parcial retorna `409`; parâmetros inválidos retornam `422`. Uma falha temporária de acesso ao Artifact Store retorna `503` com `detail=artifact_store_indisponivel`; manifesto ou camada ausente/corrompida, ou checksum inválido, retorna `503` com `detail=artifact_historico_invalido`.

`GET /ingestion/alteracoes` mantém o contrato legado de eventos de campos do domínio. Para recuperar valores completos de uma publicação ou comparar membros, use `/ingestion/historico/versoes`.
