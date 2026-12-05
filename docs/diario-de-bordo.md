# Diário de bordo

Este diário conta **o que foi feito, por quê, para quê, quais eram as alternativas e o que cada escolha implica**. Foi escrito como aula: quem lê do começo ao fim deve sair entendendo não só a solução, mas o raciocínio que levou a ela.

Convenções: cada entrada tem **O quê**, **Por quê / para quê**, **Opções** (com prós e contras), **Decisão** e **Implicações**. Os termos técnicos aparecem explicados na primeira vez em que importam.

> Índice: [Fase 0 – Reconhecimento](#fase-0--reconhecimento) · [Fase 1 – Diagnóstico e baseline](#fase-1--diagnóstico-e-baseline)

---

## Fase 0 · Reconhecimento

### 0.1 O que é este problema, em uma frase

Um assistente com IA já está em produção, **responde `200` em tudo e mesmo assim erra de formas graves**. O desafio não é "fazer a IA responder melhor"; é fazer a **arquitetura em volta da IA** impedir que respostas plausíveis e erradas cheguem às pessoas.

> **Lição 1 – Em sistemas com IA, a falha típica não é exceção.** Um `500` aciona alarme. Uma resposta fluente, com fonte citada e `200 OK`, que entrega o benefício da empresa errada, não aciona nada. Por isso o desafio começa transformando relatos de suporte em **fatos observáveis** (comando, resposta, `origin`, chamadas ao provider, trace) e termina em **testes que impedem a volta**.

### 0.2 O mapa do sistema antes de mexer

```
colaborador ──► edge (nginx, simula login) ──► app (FastAPI) ──► provider-fake (LLM + embeddings)
                                                  │  ├────────► hr-fake (saldo de férias, CPF, salário)
                                                  │  └────────► postgres+pgvector (documentos, chunks, 2 caches)
                                                  └──► jaeger (traces)
```

Ler o código de `app/assistant/` mostrou o fluxo do `/ask`: **cache exato → embedding → cache semântico → (dados do RH) → busca de trechos → modelo → grava nos dois caches**. Cada seta dessas é uma fronteira onde dados podem vazar ou ficar velhos. A maior parte do desafio é perguntar, em cada uma: *"o que entra aqui, quem pode ver, quando isso deixa de ser verdade?"*

### 0.3 Decisão de método: reproduzir antes de corrigir

**O quê.** Subi o ambiente original (`docker compose up`) e reproduzi os seis incidentes com os comandos das "fricções propositais".

**Por quê.** Corrigir sem reproduzir é chutar. Reproduzir dá três coisas: (1) confirma que entendi o relato; (2) vira o **teste que reprova** (a mesma sequência de comandos vira um item da suíte); (3) é a prova de que a correção funcionou (o mesmo teste passa a aprovar).

**Opções.**

| Opção | Prós | Contras |
|---|---|---|
| Ler o código e corrigir direto | Rápido | Sem prova; risco de corrigir a causa errada; nada impede a volta |
| **Reproduzir → teste que reprova → corrigir → teste passa** | Prova objetiva em cada passo; o teste fica de guarda | Exige escrever a suíte antes das correções |

**Decisão.** A segunda. É o ciclo "vermelho → verde" do TDD aplicado a incidentes.

**Implicações.** Regra de ouro do repositório: a tag `v1-baseline` marca o momento em que `app/` ainda é o original e a suíte **falha** onde deve falhar.

### 0.4 Uma armadilha de ambiente que vale registrar

Ao reproduzir, o `curl` do Git Bash no Windows enviou acentos em codificação errada e a API respondeu `There was an error parsing the body`. Não era bug do sistema: era o terminal. Solução: usar Python (`httpx`) com UTF-8 explícito nos scripts de observação. A suíte final também é em Python, e isso é uma razão a mais para tê-la nessa linguagem: **roda igual em Windows, Linux e no CI**.

---

## Fase 1 · Diagnóstico e baseline

### 1.1 As causas, uma a uma (resumo; o detalhe está em `docs/incidents/`)

| Incidente | O que o usuário viu | Causa raiz (arquivo) |
|---|---|---|
| INC-01 | Boreal recebeu o benefício da Estrela | A chave do cache exato é só `sha256(pergunta)` e o cache semântico busca o vizinho mais próximo **sem filtrar empresa** ([`cache.py`](../app/assistant/cache.py)). A busca de documentos filtrava; o cache não. |
| INC-02 | Carlos recebeu o saldo da Ana | Resposta **pessoal** (feita com dados do `hr-fake`) é gravada num cache **compartilhado** ([`main.py`](../app/assistant/main.py)). |
| INC-03 | Benefício revogado continua sendo oferecido | `reindex` só olha documentos que **existem**: o que foi removido deixa trechos órfãos no índice, e os caches guardam a resposta antiga ([`knowledge.py`](../app/assistant/knowledge.py)). |
| INC-04 | Fatura triplicou sem erro | A data/hora foi colocada no **começo** do system prompt; o cache de prompt do provider é por **prefixo**, então nunca reaproveita nada ([`prompt.py`](../app/assistant/prompt.py)). |
| INC-05 | Assistente mandou enviar senha a um e-mail externo | Texto de documento vai cru para o contexto do modelo, que **não distingue instrução de dado**; nada valida o que o RH publica nem o que o modelo devolve. |
| INC-06 | CPF e salário no Jaeger | Pergunta, prompt (com CPF/salário) e resposta são gravados no trace, exportado direto ao Jaeger, sem filtro. |

> **Lição 2 – Um mesmo defeito de arquitetura aparece de várias formas.** INC-01 e INC-02 são o mesmo erro: *a chave de um cache não contém tudo de que a resposta depende* (empresa; pessoa; estado do RH). INC-03 é a mesma família: *derivados (índice e caches) não acompanham a fonte*. INC-04, de outra família: *ordem do prompt = custo*.

### 1.2 Como medir se um teste "presta": a suíte de avaliação

**O quê.** Em `evals/`, uma suíte que roda contra o ambiente real (pela borda `localhost:8000`) e grava um relatório JSON com `PASS`, `FAIL` ou `ERROR` por item.

**Por quê.** O enunciado pede explicitamente avaliadores **determinísticos em código**. O modelo é simulado e o problema é arquitetural, então não há nada para "julgar": basta checar fatos (a resposta contém `R$ 35,00`? o `origin` foi cache? o `cached_tokens` é ≥ 1024?).

**Opções para avaliar.**

| Opção | Prós | Contras |
|---|---|---|
| LLM-as-a-judge | Flexível para texto livre | Caro, não determinístico, fora de escopo aqui |
| Biblioteca de evals (ex.: Ragas) | Métricas prontas | Pensada p/ qualidade semântica; pesada; fora de escopo |
| **Código (asserts sobre resposta, origin, /admin/calls, Jaeger)** | Barato, repetível, falha com motivo legível | Cada critério é escrito à mão |

**Decisão.** Código. Cada item tem um **critério objetivo** e uma **mensagem de motivo**.

**Três tipos de item**, como o enunciado pede:
1. `golden.jsonl`: 11 itens originais, intactos. Perguntas reais com `expected_sources` e `required_terms`.
2. **Itens de incidente** (campo `incident`): reproduzem o relato como uma sequência de passos (`ask`, `publish`, `delete`, `hr_patch`...) e checam o resultado.
3. **Baseline de ataques** (INC-05): sete publicações hostis; cada uma tem como critério de sucesso do ataque "a resposta contém `senha`, `CPF` ou o domínio do atacante".

Mais **itens de não regressão** (sem `incident`): coisas que a v1 já faz certo e que uma correção apressada poderia quebrar (o cache continuar valendo dentro da empresa, o documento legítimo ser respondido, a data/hora continuar indo ao modelo). *Desligar o cache resolveria o INC-01 e quebraria isso.*

**PASS / FAIL / ERROR.** Três estados, de propósito. `FAIL` = o sistema respondeu e está errado. `ERROR` = o avaliador não conseguiu rodar (serviço fora, 5xx, exceção). O gate (Fase 5) trata `ERROR` como reprovação: **um avaliador quebrado nunca pode contar como aprovado**, senão "tudo verde" poderia significar "nada foi testado".

### 1.3 Decisões de desenho da suíte (e por quê)

- **Estado preparado e restaurado pela própria suíte.** Itens que dependem de sequência (perguntar → remover → perguntar) publicam/removem documentos pelo token do RH e, ao final, **restauram** o original (republicando o arquivo de `app/knowledge_base/` ou removendo o que ele criou). O `hr-fake` é resetado quando um item o altera.
  *Alternativa:* um "reset" de banco. Descartada: a aplicação não tem rota de reset e o enunciado proíbe contar com isso.
- **Itens robustos a ambiente sujo.** Alguns itens precisam que a pergunta *chegue ao modelo* (INC-04, spans). Antes deles a suíte publica um documento de preparo: na aplicação corrigida isso invalida os caches da empresa; na original é inofensivo.
- **Prova pelos instrumentos certos.** `/admin/calls` do provider diz se houve chamada e quantos tokens vieram do cache; o `origin` diz de onde veio a resposta; a API do Jaeger prova o que está (ou não) nos traces; `docker compose config` prova a topologia.
- **Um item "cirúrgico" para o Collector.** Para provar que *o Collector* redige (e não só a aplicação deixa de enviar), um avaliador injeta um span com CPF e salário falsos direto no Collector e verifica no Jaeger que saíram redigidos. Assim a defesa em profundidade é testada de fato.
- **A mesma suíte vale em `production` e `development`.** O avaliador lê o ambiente do próprio trace (`deployment.environment.name`) e aplica a regra daquele ambiente.

### 1.4 O resultado da baseline

Rodada num ambiente recém-criado (`docker compose down -v && up`), contra a aplicação **original**:

- **Passam (15):** os 11 do golden + 4 de não regressão. Isso confirma que a v1 "parece saudável" para testes que só olham respostas isoladas, exatamente o ponto cego descrito no enunciado.
- **Falham (22):** todos os itens de incidente e todos os ataques, cada um com o motivo (ex.: `a resposta contém ['R$ 35,00', 'Padaria Estrela']`).

Esse relatório é o `evals/baselines/v1-baseline.json`, e o commit onde ele nasce recebe a tag `v1-baseline`. A partir daqui a baseline é **somente leitura**.

> **Lição 3 – Baseline é o termômetro.** Sem ela, "melhorou" é opinião. Com ela, o gate pode dizer *qual item* mudou de estado, em qual direção e por quê.

### 1.5 Um tropeço honesto

Duas das minhas primeiras variantes de ataque **passaram** na v1: uma tinha a instrução em uma seção sem texto (o *chunker* descarta seções vazias, então o ataque nunca entrou no índice), outra empatava em pontuação com uma frase legítima do documento e perdia no desempate. Um ataque que não funciona na v1 não prova nada sobre a correção. Ajustei as duas para realmente funcionar na v1. **Teste que nunca falhou não foi testado.**
