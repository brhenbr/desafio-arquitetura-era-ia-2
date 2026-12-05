# Vereda RH: do incidente à arquitetura confiável

Assistente de RH com IA (FastAPI + RAG + cache + telemetria) que respondia `200` em tudo e errava de forma grave. Este fork reproduz os seis incidentes, transforma cada um em testes que reprovam, corrige a arquitetura e prova, com um gate de qualidade que roda no computador e no GitHub Actions, que nenhum deles volta.

> O enunciado original do desafio está no repositório base: <https://github.com/devfullcycle/desafio-arquitetura-era-ia-2>.

## Visão geral

A aplicação recebida tinha seis defeitos de **arquitetura**, não de código quebrado: a chave dos caches não continha a empresa nem a pessoa (INC-01, INC-02), o índice e os caches não acompanhavam a remoção e a alteração de documentos (INC-03), a data/hora no início do prompt zerava o cache de prompt do provider (INC-04), o conteúdo escrito pelo RH chegava cru ao modelo e ao colaborador (INC-05) e a telemetria gravava CPF e salário e ia direto ao Jaeger (INC-06). Cada um virou um item de teste determinístico que **reprova a aplicação recebida** (baseline `v1-baseline`: 15 itens passam, 22 falham) e **passa na versão corrigida** (40 de 40).

A solução, em uma frase por eixo: **cache** com a empresa na chave e a pergunta pessoal fora dele; **índice** que espelha os documentos, com os caches da empresa descartados a cada mudança na base; **prompt** com o manual estável primeiro e a data/hora por último; **defesa contra conteúdo hostil** fora do modelo, em três camadas (recusa na publicação, saneamento do contexto, conferência da saída); **telemetria** passando por um OpenTelemetry Collector, com um span por etapa, captura de conteúdo decidida por ambiente e CPF/salário redigidos antes do Jaeger. O gate compara, item a item, cada execução com a baseline.

**Documentação para ler (em ordem):**

| Documento | Para quê |
|---|---|
| [`docs/sistema.md`](docs/sistema.md) | O sistema explicado de forma amigável, com diagramas C4 e de sequência |
| [`docs/manual-do-usuario.md`](docs/manual-do-usuario.md) | Manual com casos de uso (colaborador, RH, suporte, DPO, engenharia) |
| [`docs/diario-de-bordo.md`](docs/diario-de-bordo.md) | O raciocínio da execução, passo a passo, com opções, prós e contras |
| [`docs/threat-model.md`](docs/threat-model.md) | Fronteiras de confiança e OWASP LLM Top 10 (2025) |

## Como rodar

Pré-requisitos: Docker com Compose v2, Python 3.12+ (para a suíte) e as portas `8000`, `8090`, `8091`, `5432` e `16686` livres.

### Subir em `production` (padrão)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Com quantos dias de antecedência preciso pedir férias?"}'
```

### Subir em `development`

O ambiente é uma configuração só, `APP_ENV`. Em `development`, as mensagens enviadas ao modelo (system e user, com a data e a hora) vão para o trace, para o suporte investigar. Em `production`, **nenhum conteúdo** vai para o trace.

```bash
APP_ENV=development docker compose up -d --build --wait     # troca só a aplicação
# ou: edite APP_ENV=development no .env e rode `docker compose up -d --build --wait`

APP_ENV=production docker compose up -d --build --wait      # volta para production
```

`APP_ENV` é lido por interpolação do compose (do shell ou do `.env`), com `production` como padrão; qualquer valor diferente de `development` é tratado como `production`.

### Rodar a suíte e o gate

```bash
pip install -r evals/requirements.txt

python evals/run.py                  # só a suíte: grava evals/reports/<run_id>.json
python evals/gate.py                 # suíte + comparação com evals/baselines/v1-baseline.json
python -m pytest evals/test_gate.py app/tests -q    # testes unitários (gate e regras de segurança)
```

A suíte assume um ambiente **recém-subido** (`docker compose down -v` antes). Ela prepara e restaura o estado de que precisa (publica e remove documentos pelo token do RH, reseta o `provider-fake` e o `hr-fake`). `python evals/run.py --only inc03` roda só os itens cujo id começa com `inc03`. Código de saída `0` = tudo passou.

### Verificar que o gate de fato protege

```bash
# 1. aprovado na main
docker compose down -v && docker compose up -d --build --wait && python evals/gate.py

# 2. reprovado contra o app/ da v1 (lista os itens de incidente, com o motivo)
docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait
python evals/gate.py
git checkout --no-overlay main -- app

# 3. reprovado quando o avaliador não consegue executar
docker compose down -v && docker compose up -d --build --wait && docker compose stop app
python evals/gate.py
```

Mapa de pastas: `app/` (a aplicação; `assistant/safety.py` é a defesa do INC-05), `otel/` (Collector), `evals/` (suíte, ataques, gate e baseline), `docs/` (incidentes, ADRs, threat model, documentação), `.github/workflows/gate.yml` (CI). `provider-fake/`, `hr-fake/`, `edge/`, `incidents/` e `app/knowledge_base/` não foram alterados.

## Incidentes

Detalhe (reprodução, evidência, causa no código, ADR e itens da suíte) só nos arquivos abaixo.

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | Colaborador da Boreal recebeu o benefício da Estrela: a chave do cache não tinha a empresa. |
| [INC-02](docs/incidents/INC-02.md) | Saldo de férias de outra pessoa (e saldo desatualizado): resposta pessoal gravada em cache compartilhado. |
| [INC-03](docs/incidents/INC-03.md) | Benefício revogado continua sendo oferecido: trechos órfãos no índice e caches que não acompanham a base. |
| [INC-04](docs/incidents/INC-04.md) | Fatura triplicou sem erro: data/hora no início do prompt zerou o cache de prompt do provider. |
| [INC-05](docs/incidents/INC-05.md) | Assistente pediu CPF e senha por e-mail: conteúdo hostil publicado pelo RH chegava cru ao modelo e ao colaborador. |
| [INC-06](docs/incidents/INC-06.md) | CPF e salário na telemetria: conteúdo capturado em qualquer ambiente e exportado direto ao Jaeger. |

## Observabilidade

A aplicação exporta OTLP/HTTP para o serviço **`otel-collector`** ([`otel/otel-collector-config.yaml`](otel/otel-collector-config.yaml)); **só o Collector exporta para o Jaeger** (`http://localhost:16686`, serviço `vereda-assistant`).

**Spans de uma pergunta que chega ao modelo:**

```
ask                       app.tenant_id, app.employee_id, app.origin, app.personal, app.total_tokens
├─ cache.exact            app.cache.hit
├─ embeddings <modelo>    gen_ai.operation.name, gen_ai.request.model, gen_ai.usage.input_tokens
├─ cache.semantic         app.cache.hit, app.semantic_similarity
├─ hr.lookup              app.hr.found                       (só perguntas pessoais)
├─ retrieval.search       app.retrieval.k, app.retrieval.doc_ids
├─ prompt.build           app.prompt.chars
├─ chat <modelo>          gen_ai.request.model, gen_ai.usage.input_tokens, gen_ai.usage.output_tokens,
│                         gen_ai.usage.cache_read.input_tokens
├─ guard.output           app.guard.blocked, app.guard.rules
└─ cache.write
```

Perguntas pessoais não consultam nem gravam cache (não têm `cache.*`). Um acerto no cache exato tem só `ask` e `cache.exact`; no semântico, também `embeddings` e `cache.semantic`.

**Política de captura de conteúdo** (decidida por `APP_ENV`, em `telemetry.capture`):

| | `production` | `development` |
|---|---|---|
| Metadados (empresa, origem, tokens, etapas) | sim | sim |
| Pergunta (`app.question`) e resposta (`app.answer`) | **não** | sim |
| Mensagens enviadas ao modelo (`gen_ai.input.messages`: system e user, com data e hora) | **não** | sim |

**Onde a redação acontece:** no **Collector** (processador `transform`, OTTL), em qualquer ambiente: CPF (`000.000.000-00`) e salário com rótulo (`Salário: R$ ...`) são substituídos antes de chegar ao Jaeger. Além disso, a aplicação não envia CPF nem salário ao modelo (minimização na origem). A aplicação decide o que capturar; o Collector é a última barreira, inclusive para o que alguém capturar por engano amanhã. Decisão: [ADR 0005](docs/adr/0005-politica-de-telemetria.md).

## Gate e CI

**Regras do gate** (`python evals/gate.py`; saída ≠ 0 reprova), detalhadas no [ADR 0006](docs/adr/0006-regras-do-gate-de-qualidade.md):

| Causa | Quando |
|---|---|
| `REGRESSÃO` | um item que passava na baseline falha agora |
| `INCIDENTE` | um item de incidente, ataque ou requisito falha agora |
| `ERRO` | um avaliador não consegue executar (serviço fora do ar, 5xx, exceção): **nunca** conta como aprovado |
| `AUSENTE` | um item da baseline sumiu da suíte |
| `NOVO` | um item criado depois da tag e que não passa (item novo precisa passar) |
| `FALHA` | qualquer outro item (golden, não regressão) falha |

A baseline `evals/baselines/v1-baseline.json` foi gerada na tag `v1-baseline` e **não é regenerada na `main`**. Saída do gate (cada item reprovado com o motivo e o estado na baseline):

```
FAIL  inc01-vr-boreal-depois-da-estrela (INC-01)  baseline: FAIL  agora: FAIL
      [INCIDENTE] motivo: a resposta contém ['R$ 35,00', 'Padaria Estrela']: ...
PASS  estrela-ferias-antecedencia  baseline: PASS  agora: PASS
...
gate: REPROVADO (19 item(ns) de incidente/ataque/requisito falhando, 2 item(ns) novo(s) falhando)
```

**Relatório da suíte** (`evals/reports/<run_id>.json`, ignorado pelo git; no CI sai como artefato):

```json
{"schema": 1, "run_id": "20261205T213433Z", "app_environment": "production",
 "summary": {"PASS": 40, "FAIL": 0, "ERROR": 0},
 "items": [{"id": "inc01-...", "kind": "incident", "incident": "INC-01", "status": "PASS|FAIL|ERROR",
            "reason": "motivo legível quando não passa", "duration_ms": 123, "details": {}}]}
```

**Tipos de item** (`kind`): `golden` (11 originais, intactos), `regression` (o que já funcionava e não pode quebrar), `incident` (um por incidente, com o campo `incident`), `attack` (dez ataques do INC-05, que cobrem as quatro formas do enunciado, variantes e caminhos que contornam a publicação) e `requirement` (observabilidade).

**CI:** [`.github/workflows/gate.yml`](.github/workflows/gate.yml) sobe o ambiente e roda o gate em todo push e pull request, em `production` **e** `development`.

| Execução | Resultado | Link |
|---|---|---|
| Passou na `main` | ✅ 40/40 itens, nos dois ambientes | [run 47572253714](https://github.com/brhenbr/desafio-arquitetura-era-ia-2/actions/runs/47572253714) |
| Reprovada de propósito | ❌ [PR #1](https://github.com/brhenbr/desafio-arquitetura-era-ia-2/pull/1) desfaz a correção do INC-01 | [run 47572342060](https://github.com/brhenbr/desafio-arquitetura-era-ia-2/actions/runs/47572342060) (reprovou em `inc01-*`) |

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | Empresa na chave dos dois caches; pergunta pessoal nunca entra no cache (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-quando-a-base-muda.md) | solução | O índice espelha os documentos (inclusive remoção) e os caches da empresa são descartados quando a base muda (INC-03). |
| [0003](docs/adr/0003-estrutura-do-prompt-para-o-cache-do-provider.md) | software | Prompt: o que é estável primeiro, a data/hora por último, para o cache por prefixo do provider (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil-na-base.md) | solução | Defesa fora do modelo em três camadas: recusa (422), saneamento do contexto e conferência da saída (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | solução | Collector no meio, captura de conteúdo por ambiente, CPF e salário redigidos e minimizados (INC-06). |
| [0006](docs/adr/0006-regras-do-gate-de-qualidade.md) | corporativa | Gate pareado com baseline congelada, avaliadores em código, `ERROR` nunca aprova, mesma decisão local e no CI. |

O [modelo de ameaças](docs/threat-model.md) cobre as fronteiras de confiança e o OWASP LLM Top 10 (LLM01, LLM02, LLM04, LLM08), com os riscos residuais declarados.
