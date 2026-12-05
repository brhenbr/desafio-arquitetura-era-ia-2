# 0005. Política de telemetria: Collector no meio, captura de conteúdo por ambiente e redação de CPF e salário

- Status: aceita
- Data: 2026-12-05
- Nível: solução

Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

Duas necessidades legítimas que parecem opostas:

- **O suporte precisa ver o que o assistente recebeu** para investigar reclamações (a pergunta, o prompt, a resposta).
- **O DPO precisa que CPF e salário não fiquem espalhados**: todo o time de engenharia lê o Jaeger e os traces ficam semanas guardados.

Na versão recebida o `/ask` gravava `app.question`, `app.prompt` e `app.answer` no span em qualquer ambiente, o prompt de uma pergunta pessoal continha `CPF:` e `Salário:`, e a aplicação exportava **direto ao Jaeger**: não havia nenhum ponto onde um dado sensível pudesse ser barrado antes de ser guardado. Além disso, um span por requisição mostra *que* algo deu errado, não *onde*: a falha de um assistente com RAG quase sempre está numa etapa intermediária (cache, busca, contexto, chamada).

## Opções consideradas

**Onde decidir o que sai**

1. *Só na aplicação* (não gravar o que é sensível). Necessário, insuficiente: protege do que o código conhece hoje, não do que alguém capturar por engano amanhã.
2. *Só no Jaeger/backend.* Já é tarde: o dado já saiu da aplicação e trafegou.
3. **Aplicação decide o que capturar; Collector é a última barreira antes do backend** (escolhida). Instrumenta-se uma vez, num padrão aberto (OpenTelemetry); o destino é uma escolha reversível e o Collector é o ponto onde se decide o que sai e para onde.

**Como tratar o conteúdo**

1. *Nunca capturar.* Seguro, mas o suporte fica cego.
2. *Sempre capturar com redação.* Redação por regex não é infalível: o conteúdo (perguntas, mensagens do usuário) é dado pessoal em si.
3. **Por ambiente, numa configuração só** (escolhida): `production` não captura **nenhum** conteúdo; `development` captura as mensagens enviadas ao modelo (system e user) e a pergunta/resposta.

**Como tratar CPF e salário**

1. *Só redigir no Collector.* Funciona, mas o dado continua trafegando no prompt sem necessidade.
2. **Minimizar na origem e redigir no Collector** (escolhida): o contexto do modelo só recebe nome, saldo de férias e benefícios (as perguntas pessoais suportadas nunca precisam de CPF nem salário), e o Collector redige o que, por engano, aparecer.

## Decisão

1. **Serviço `otel-collector`** (imagem `otel/opentelemetry-collector-contrib`, configuração em [`otel/`](../../otel/otel-collector-config.yaml)). A aplicação exporta OTLP/HTTP para ele; **só ele exporta para o Jaeger**. Justificativa do serviço novo: requisito 3 do desafio e o ponto único de redação desta decisão. Nenhum outro serviço foi adicionado ao compose.
2. **Um span por etapa**, nome do serviço `vereda-assistant`:

   | Span | Atributos |
   |---|---|
   | `ask` (raiz) | `app.tenant_id`, `app.employee_id`, `app.origin`, `app.personal`, `app.total_tokens` |
   | `cache.exact` / `cache.semantic` | `app.cache.hit`, `app.semantic_similarity` |
   | `embeddings <modelo>` | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
   | `hr.lookup` | `app.hr.found` |
   | `retrieval.search` | `app.retrieval.k`, `app.retrieval.doc_ids` |
   | `prompt.build` | `app.prompt.chars` |
   | `chat <modelo>` | `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, **`gen_ai.usage.cache_read.input_tokens`** |
   | `guard.output` | `app.guard.blocked`, `app.guard.rules` |
   | `cache.write` | |

3. **Captura de conteúdo decidida por `APP_ENV`** (uma configuração só, em `config.py`; qualquer valor diferente de `development` vira `production`). Todo conteúdo passa por `telemetry.capture`, que consulta essa configuração:
   - `production`: nenhum conteúdo (nem pergunta, nem mensagens ao modelo, nem resposta);
   - `development`: `gen_ai.input.messages` (system e user, com a data e a hora), `app.question` e `app.answer`.
   Metadados (empresa, origem, tokens, nomes das etapas) vão **sempre**: é com eles que se localiza onde a falha está sem expor conteúdo.
4. **Redação no Collector**, processador `transform` (OTTL) sobre atributos de span e de eventos: CPF (`\d{3}\.\d{3}\.\d{3}-\d{2}`) em qualquer atributo e salário com rótulo (`Salário: R$ 4.850,00`, `salary`). Vale **em qualquer ambiente**.
5. **Minimização na origem**: `employee_block` não inclui mais CPF nem salário.
6. O compose passa a ler o ambiente de `${APP_ENV:-production}` (o `environment:` fixo do compose original tinha precedência sobre o `.env`, então mudar o `.env` não trocava o ambiente).

## Consequências

- (+) O suporte investiga em `development` com o prompt inteiro; em `production` ainda vê *onde* a requisição andou (etapas, `origin`, tokens, `cache_read`), sem conteúdo.
- (+) Defesa em profundidade: mesmo que alguém grave CPF num atributo, o Collector o redige antes do Jaeger. O item `inc06-redacao-no-collector` injeta um span com CPF e salário direto no Collector e prova isso.
- (−) A redação de salário depende do **rótulo** (`Salário`, `salary`); um valor monetário solto, sem rótulo, não é identificado como salário (e redigir todo valor em reais esconderia valores legítimos como R$ 900,00). A minimização na origem cobre isso hoje. Risco residual declarado no [threat model](../threat-model.md).
- (−) Em `development`, a pergunta do colaborador é gravada: é ambiente de investigação, não de produção real.
- (−) O Collector é um componente a mais para operar: se cair, os traces são perdidos (a aplicação não para). Mantido simples, sem amostragem, métricas ou dashboards (fora de escopo).
- Operar: `docker compose logs otel-collector` mostra erros de configuração; o `--wait` acusa `exited (1)` se a configuração for inválida.

## Evidência

| Item da suíte | O que prova |
|---|---|
| `obs-collector-no-caminho` | o compose tem `otel-collector` e a aplicação exporta para ele, não para o Jaeger |
| `obs-spans-por-etapa` | um trace com cache, busca e chamada; raiz com empresa e origem; chamada com os quatro atributos `gen_ai.*` |
| `inc06-captura-por-ambiente` | `production`: nenhuma pergunta, system prompt ou resposta nos traces; `development`: system e user, com `Data e hora atual:` |
| `inc06-sem-pii-no-trace` | nenhum CPF nem salário do `hr-fake` em `/api/traces?service=vereda-assistant&limit=500`, em qualquer ambiente |
| `inc06-redacao-no-collector` | o Collector redige CPF e salário de um span enviado diretamente a ele |

Manual (roteiro do avaliador, passo 7):
`curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l` → `0`.
