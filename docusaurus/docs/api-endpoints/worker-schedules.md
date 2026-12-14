---
title: Agendamentos de workers
sidebar_position: 17
---

# Agendamentos de workers

A API de agendamentos permite administrar tarefas recorrentes sem reiniciar os workers. Nesta versão, o catálogo oferece o job `updates` (Atualizações), que verifica mudanças publicadas pela CVM e pode, opcionalmente, encaminhar alterações confirmadas para ingestão.

Todos os horários de configuração usam `America/Sao_Paulo`. Os campos de execução (`next_run_at`, `scheduled_for`, `started_at` e similares) são instantes ISO 8601 retornados pela API.

## Acesso

Envie um token bearer em todas as rotas. Consumidores autenticados podem consultar o catálogo, configurações e histórico. Criar, editar, remover, pausar, retomar ou executar agendamentos exige usuário administrador ou token de sistema.

## Job e modos

| Campo | Valores | Comportamento |
| --- | --- | --- |
| `job_type` | `updates` | Verifica artefatos e conteúdo de fontes CVM suportadas. |
| `mode` | `check_only` | Confirma mudanças de conteúdo e deixa os itens prontos para aprovação manual. |
| `mode` | `auto_ingest` | Só enfileira itens com mudança de conteúdo confirmada, baseline bem-sucedido e arquivos obrigatórios presentes. Usa a fila persistente de ingestão existente. |

O resultado `queued` significa que a ingestão foi aceita pela fila; consulte `ingestion_outcomes` no detalhe da execução para acompanhar o resultado real. Um arquivo remoto que mudou, mas tem conteúdo equivalente, continua exigindo reconhecimento manual. Versões descartadas ou que falharam permanecem para revisão manual até uma nova versão ser detectada. Falhas de uma fonte não impedem o processamento das demais.

Cadastro é global e não aceita anos. FII não aparece neste job, pois tem fluxo separado. Sem `scopes`, são usadas todas as fontes suportadas e todos os anos com ingestão bem-sucedida. Em uma fonte anual, omitir `anos` seleciona todos os anos mantidos para ela. Anos sem baseline bem-sucedido são registrados como ignorados e nunca são ingeridos automaticamente.

## Recorrências

```json
{ "type": "daily", "time": "06:00" }
```

```json
{
  "type": "weekly",
  "weekdays": ["monday", "wednesday", "friday"],
  "time": "06:00"
}
```

```json
{ "type": "interval", "interval_minutes": 60 }
```

O menor intervalo aceito é de 15 minutos. `weekdays` aceita `monday`, `tuesday`, `wednesday`, `thursday`, `friday`, `saturday` e `sunday`. A configuração de recorrência não aceita campos adicionais.

## Exemplo: criar verificação automática

```http
POST /workers/schedules
Authorization: Bearer <token-administrativo>
Content-Type: application/json
```

```json
{
  "name": "Atualizações financeiras",
  "job_type": "updates",
  "enabled": true,
  "mode": "auto_ingest",
  "schedule": {
    "type": "weekly",
    "weekdays": ["monday", "wednesday", "friday"],
    "time": "06:00"
  },
  "scopes": [
    { "fonte": "dfp", "anos": [2025, 2026] },
    { "fonte": "itr", "anos": [2026] }
  ]
}
```

O corpo de criação exige `name` e `schedule`; `job_type` assume `updates`, `enabled` assume `true`, `mode` assume `check_only` e `scopes` assume todas as fontes suportadas. A resposta é `201 Created` e inclui o UUID, timezone, estado, próxima execução, últimas execuções e erro mais recente.

## Rotas

| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `GET` | `/workers/schedules/catalog` | Autenticado | Jobs, modos, recorrências, fontes e anos mantidos. |
| `POST` | `/workers/schedules/preview` | Autenticado | Calcula de 1 a 20 horários futuros sem salvar. Corpo: `schedule` e `count` opcional (padrão 5). |
| `GET` | `/workers/schedules` | Autenticado | Lista com `page` (padrão 1), `page_size` (padrão 100, máximo 500), `enabled` e `job_type`. |
| `POST` | `/workers/schedules` | Admin/sistema | Cria uma configuração. |
| `GET` | `/workers/schedules/{schedule_id}` | Autenticado | Consulta configuração e estado operacional. |
| `PATCH` | `/workers/schedules/{schedule_id}` | Admin/sistema | Edita `name`, `enabled`, `mode`, `schedule` ou `scopes`. Recalcula a próxima ocorrência quando `enabled` ou `schedule` muda. Enviar `scopes: null` restaura o escopo padrão global. |
| `DELETE` | `/workers/schedules/{schedule_id}` | Admin/sistema | Desativa a configuração; mantém o histórico consultável pelo UUID. Retorna `204`. |
| `POST` | `/workers/schedules/{schedule_id}/pause` | Admin/sistema | Pausa novas ocorrências e cancela execuções recorrentes ainda enfileiradas; não interrompe uma execução iniciada. |
| `POST` | `/workers/schedules/{schedule_id}/resume` | Admin/sistema | Retoma a partir de uma ocorrência futura, sem reproduzir as pausadas. |
| `POST` | `/workers/schedules/{schedule_id}/run` | Admin/sistema | Enfileira execução imediata com modo e filtros salvos. Retorna `202` com `run_id`. |
| `GET` | `/workers/schedules/{schedule_id}/runs` | Autenticado | Histórico paginado com `page` e `page_size`. Continua acessível após remoção lógica. |
| `GET` | `/workers/schedules/{schedule_id}/runs/{run_id}` | Autenticado | Resultado completo, decisões por fonte/ano, vínculos e situação real das ingestões. |

As listas usam o envelope `{ "dados": [], "pagina": 1, "tamanho_pagina": 100, "total": 0 }`.

## Estado e resultado de execução

O agendamento expõe `status` (`scheduled`, `paused`, `pending` ou `deleted`), `next_run_at`, `last_run_at`, `last_successful_run_at` e `latest_error`. `next_run_at` é nulo quando pausado.

Cada execução informa `trigger` (`scheduled` ou `manual`), `scheduled_for`, horário real, duração, snapshot imutável da configuração, `scan_run_id` e resumo. Execuções recorrentes canceladas pela pausa ou remoção ficam no histórico com status `cancelled`. O resumo inclui escopos verificados, contagens de mudanças/itens sem alteração/inconclusivos/falhas, decisões de ingestão e `ingestion_outcomes`. Execuções manuais não renovam a saúde do agendamento recorrente em `/updates/scanner/status`.

## Consulta de horários antes de salvar

```http
POST /workers/schedules/preview
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{
  "schedule": { "type": "daily", "time": "06:00" },
  "count": 3
}
```

```json
{
  "timezone": "America/Sao_Paulo",
  "next_runs": [
    "2026-12-14T09:00:00Z",
    "2026-12-15T09:00:00Z",
    "2026-12-16T09:00:00Z"
  ]
}
```

Os instantes de resposta são ISO 8601 e podem ser convertidos para a zona indicada pelo campo `timezone`.
