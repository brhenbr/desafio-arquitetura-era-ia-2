# Changelog do assistente

## 2026-12-05
- Resposta a incidentes (INC-01 a INC-06). Detalhes em `docs/incidents/` e `docs/adr/`.
- Caches de resposta (exato e semântico) separados por empresa. Pergunta pessoal (saldo, benefícios) não entra mais nos caches.
- Publicar ou remover documento invalida as respostas guardadas da empresa; `reindex` remove do índice o que deixou de existir.
- A data e a hora atuais continuam indo ao modelo, mas no fim do system prompt, para o cache de prompt do provider reaproveitar o prefixo.
- Defesa contra conteúdo hostil na base: recusa na publicação (422), saneamento do contexto e conferência da saída.
- Traces passam pelo OpenTelemetry Collector, com spans por etapa e atributos GenAI. Conteúdo só é capturado em `APP_ENV=development`; CPF e salário não entram mais no prompt e são redigidos no Collector.

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
