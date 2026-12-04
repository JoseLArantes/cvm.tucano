# ADR 0009: Identidade e cobertura do historico de ingestao

## Status

Aceito.

## Contexto

O historico precisa explicar mudancas de valores sem depender da ordem de linhas, preservar registros retirados e continuar util para membros sem chave de negocio comprovada. Um SHA do arquivo identifica bytes de uma aquisicao, mas nao identifica uma linha; chaves relacionais usadas para promover dados tambem nao sao automaticamente identidades seguras para comparar versoes.

## Decisao

Cada dataset do `source_registry` declara uma politica de comparacao ou recebe o fallback tipado do catalogo. A politica fixa a projecao de valores, estrategia e contrato da identidade, tratamento de variantes, evidencia de cobertura completa, regra de ausencia, comportamento para arquivo vazio e versao do contrato. A evidencia de cobertura e derivada explicitamente da representacao registrada: `all_source_rows_valid` exige que todas as linhas da fonte sejam aceitas pela normalizacao; `all_source_rows_decoded` exige que todo o conteudo bruto seja decodificado. A obrigatoriedade do membro, registrada por dataset, continua definindo o efeito de sua ausencia no pacote. Membros desconhecidos recebem o fallback generico de valores tabulares e ocorrencias; os dois TXT de ISIN sao registrados como entradas auxiliares do mesmo catalogo de historico, sem transforma-los em fontes CVM agendaveis.

Usar chave natural somente quando os campos forem estaveis para a identidade do registro naquele dataset. A chave e independente do hash semantico dos valores. Quando nao houver chave segura, comparar o multiconjunto de registros por hash semantico e ocorrencia: duplicatas preservam multiplicidade, reordenacao nao muda o resultado e variantes ambiguas nao sao pareadas por posicao. Metadados de processamento e proveniencia nao entram na projecao comparavel. Campos ausentes, nulos e vazios permanecem distintos; listas conservam ordem e colecoes declaradas como conjuntos sao canonizadas sem ordem.

Inferir retirada exige cobertura completa do escopo segundo a evidencia declarada para aquele dataset. Rejeicao em representacao normalizada, truncamento, membro obrigatorio ausente ou arquivo vazio nao autorizado produzem captura parcial e nao avancam a base completa. Uma mudanca de contrato encerra a comparabilidade com a versao anterior, mas preserva a linhagem e a leitura das duas versoes. Testes percorrem cada dataset CVM e cada entrada auxiliar e validam que estrategia, projecao e evidencia de cobertura estao declaradas de forma coerente.

## Consequencias

- O conteudo historico pode ser consultado mesmo depois de reconciliacao ou retirada do estado canonico.
- A politica de cada dataset e auditavel no catalogo; uma nova entrada sem mapeamento continua capturavel pelo fallback generico, sem afirmar identidade de dominio.
- Mudar uma chave, projecao ou regra de cobertura exige revisar e versionar o contrato antes de comparar novas capturas com a cadeia anterior.
- O `source_registry` continua catalogando fontes de ingestao; entradas auxiliares como ISIN nao passam a participar da distribuicao remota ou do agendamento das fontes CVM.

## Relacao com ADRs existentes

- Complementa o ADR 0003: artefatos historicos preservam valores fora do modelo canonico, enquanto o PostgreSQL mantem metadados, estado operacional e dados promovidos.
- Complementa o ADR 0004: a comparacao financeira reutiliza a normalizacao do direct path e nao transforma staging valido em historico relacional linha a linha.
- Complementa o ADR 0007: uma referencia remota reconhecida nao e uma versao ingerida; uma versao so existe apos captura pelo pipeline.
- Complementa o ADR 0008: o historico estruturado de ingestao nao se confunde com observacoes e publicacoes do Radar.
