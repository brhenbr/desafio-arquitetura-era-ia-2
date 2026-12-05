# O sistema explicado

Este documento explica o assistente da Vereda RH para quem **não precisa conhecer o código**. Usa o modelo **C4** (do mais amplo ao mais detalhado: Contexto → Contêineres → Componentes) e **diagramas de sequência** para mostrar o que acontece em cada situação. Os diagramas são Mermaid e aparecem desenhados no GitHub.

> Para usar o sistema, veja o [manual do usuário](manual-do-usuario.md). Para entender *por que* foi feito assim, veja o [diário de bordo](diario-de-bordo.md) e os [ADRs](adr/).

## 1. O que é, em uma conversa

A **Vereda RH** é uma plataforma de RH e benefícios usada por empresas clientes (hoje, a Padaria Estrela e a Metalúrgica Boreal). Os colaboradores conversam com um **assistente** e perguntam coisas como:

- *"Com quantos dias de antecedência preciso pedir férias?"* (política da empresa)
- *"Quantos dias de férias eu tenho?"* (situação **pessoal**)

O RH de cada empresa publica os documentos oficiais; o assistente **só responde com base neles** (e nos dados do sistema de RH quando a pergunta é pessoal).

**Como o assistente "pensa"** (uma analogia): imagine um atendente novo que não decorou nada. Para cada pergunta ele (1) olha se já respondeu algo igual para aquela empresa (cache), (2) procura as páginas certas do manual da empresa (busca), (3) lê a pergunta e as páginas para um consultor externo (o modelo de IA) e (4) confere a resposta antes de entregar. Os seis incidentes foram falhas **do processo em volta do consultor**, não do consultor.

### Glossário rápido

| Termo | Significa |
|---|---|
| **Tenant / empresa** | cada cliente da plataforma. Tudo é separado por empresa. |
| **RAG** | "buscar e responder": o assistente busca trechos dos documentos e só então pergunta ao modelo. |
| **Chunk (trecho)** | pedaço de um documento que vai para o índice. |
| **Embedding** | números que representam o significado de um texto; permitem achar textos parecidos. |
| **Cache exato / semântico** | resposta guardada para a mesma pergunta / para uma pergunta parecida (≥ 92% de similaridade). |
| **`origin`** | de onde veio a resposta: `exact_cache`, `semantic_cache` ou `model`. |
| **Cache de prompt (provider)** | desconto do provedor de IA quando o começo da entrada se repete. Não evita a chamada, só a barateia. |
| **Trace / span** | o "rastro" de uma requisição e cada etapa dele (para investigar onde algo foi). |
| **Collector** | o ponto por onde todo trace passa antes do Jaeger; é onde CPF e salário são redigidos. |
| **Gate** | a verificação automática que compara cada versão com a baseline e reprova se algo piorar. |

## 2. C4 · Nível 1: Contexto

Quem usa o sistema e com quais sistemas ele conversa.

```mermaid
C4Context
    title Nível 1 · Contexto: Assistente da Vereda RH

    Person(colab, "Colaborador", "Pergunta sobre políticas da empresa e sobre a própria situação")
    Person(rh, "RH da empresa", "Publica e remove os documentos oficiais")
    Person(suporte, "Suporte e engenharia", "Investigam reclamações pelos traces")
    Person(dpo, "DPO", "Audita dados pessoais na telemetria")

    System(vereda, "Assistente Vereda RH", "Responde com base nos documentos de cada empresa, com cache, RAG e telemetria")

    System_Ext(provider, "Provider de IA", "Modelo de chat e embeddings (simulado: provider-fake)")
    System_Ext(hr, "Sistema de RH", "Fonte de verdade de saldo de férias, benefícios, CPF e salário (simulado: hr-fake)")

    Rel(colab, vereda, "Pergunta", "HTTPS")
    Rel(rh, vereda, "Publica e remove documentos", "HTTPS")
    Rel(suporte, vereda, "Investiga traces")
    Rel(dpo, vereda, "Audita traces")
    Rel(vereda, provider, "Gera embeddings e respostas", "HTTP/OpenAI")
    Rel(vereda, hr, "Consulta o colaborador", "HTTP")
```

## 3. C4 · Nível 2: Contêineres

As peças que rodam (cada uma é um serviço do `compose.yaml`).

```mermaid
C4Container
    title Nível 2 · Contêineres

    Person(colab, "Colaborador / RH", "Usa tokens que a borda traduz em empresa, pessoa e papel")
    Person(suporte, "Suporte / DPO", "Lê traces")

    System_Boundary(plat, "Plataforma Vereda RH (docker compose)") {
        Container(edge, "Borda", "nginx", "Simula a autenticação e fixa X-Tenant-Id, X-Employee-Id e X-Role")
        Container(app, "Assistente", "Python 3.12, FastAPI", "Rotas /ask e /admin/documents; cache, busca, prompt, defesa e telemetria")
        ContainerDb(pg, "Banco", "Postgres 17 + pgvector", "documents, chunks (índice), answer_cache, semantic_cache")
        Container(col, "OpenTelemetry Collector", "otel-collector-contrib", "Recebe os traces e redige CPF e salário")
        Container(jaeger, "Jaeger", "Jaeger v2", "Guarda e exibe os traces")
    }

    System_Ext(provider, "provider-fake", "Chat e embeddings, com prompt caching por prefixo")
    System_Ext(hr, "hr-fake", "Cadastro, folha e saldo de férias")

    Rel(colab, edge, "Perguntas e documentos", "HTTPS :8000")
    Rel(edge, app, "Repassa com a identidade", "HTTP")
    Rel(app, pg, "Lê e grava", "SQL")
    Rel(app, provider, "Embeddings e respostas", "HTTP")
    Rel(app, hr, "Dados do colaborador", "HTTP")
    Rel(app, col, "Traces", "OTLP/HTTP :4318")
    Rel(col, jaeger, "Traces já redigidos", "OTLP/HTTP")
    Rel(suporte, jaeger, "Consulta", "HTTP :16686")
```

**Regra de ouro de segurança:** a identidade nunca vem do corpo da requisição. A borda sobrescreve os cabeçalhos de identidade, então um colaborador não consegue "ser" outra empresa.

## 4. C4 · Nível 3: Componentes do Assistente

O que existe dentro do contêiner da aplicação (`app/assistant/`).

```mermaid
C4Component
    title Nível 3 · Componentes do Assistente

    Container_Boundary(app, "Assistente (FastAPI)") {
        Component(main, "main.py", "Rotas e fluxo", "Orquestra /ask e /admin/documents; decide cache, defesa e invalidação")
        Component(cache, "cache.py", "Cache por empresa", "Exato e semântico; chave com tenant_id; invalidate_tenant")
        Component(knowledge, "knowledge.py", "Base e índice", "Documentos, chunking, reindex que espelha a base")
        Component(retrieval, "retrieval.py", "Busca", "Trechos mais próximos, sempre filtrados pela empresa")
        Component(prompt, "prompt.py", "Montagem do prompt", "Manual estável primeiro, data/hora por último; contexto saneado")
        Component(safety, "safety.py", "Defesa", "scan_document, sanitize, answer_violations")
        Component(llm, "llm.py", "Cliente do provider", "Único que fala com o modelo; spans gen_ai.*")
        Component(hr, "hr.py", "Cliente do RH", "Detecta pergunta pessoal; busca o colaborador")
        Component(tel, "telemetry.py", "Telemetria", "Spans e política de captura de conteúdo por ambiente")
    }

    ContainerDb(pg, "Postgres + pgvector", "")
    System_Ext(provider, "provider-fake", "")
    System_Ext(hrx, "hr-fake", "")
    Container(col, "Collector", "")

    Rel(main, cache, "consulta e grava")
    Rel(main, knowledge, "publica, remove, reindexa")
    Rel(main, retrieval, "busca trechos")
    Rel(main, prompt, "monta mensagens")
    Rel(main, safety, "recusa, confere saída")
    Rel(main, llm, "embedding e resposta")
    Rel(main, hr, "pergunta pessoal")
    Rel(prompt, safety, "sanitiza o contexto")
    Rel(knowledge, safety, "sanitiza antes de indexar")
    Rel(cache, pg, "SQL")
    Rel(knowledge, pg, "SQL")
    Rel(retrieval, pg, "SQL")
    Rel(llm, provider, "HTTP")
    Rel(hr, hrx, "HTTP")
    Rel(tel, col, "OTLP")
```

## 5. Diagramas de sequência

### 5.1 Uma pergunta de política que chega ao modelo

```mermaid
sequenceDiagram
    autonumber
    actor C as Colaborador
    participant E as Borda (nginx)
    participant A as Assistente
    participant DB as Postgres
    participant P as Provider (IA)

    C->>E: POST /ask {"question"} + token
    E->>A: + X-Tenant-Id, X-Employee-Id, X-Role
    A->>DB: cache exato (empresa + pergunta)?
    DB-->>A: não achou
    A->>P: embedding da pergunta
    P-->>A: vetor
    A->>DB: cache semântico (só desta empresa, ≥ 0,92)?
    DB-->>A: não achou
    A->>DB: busca dos trechos (só desta empresa)
    DB-->>A: 4 trechos
    Note over A: monta o prompt: manual estável primeiro,<br/>data e hora por último; trechos saneados
    A->>P: chat (a maior parte da entrada vem do cache do provider)
    P-->>A: {"answer","sources"}
    Note over A: guarda de saída confere a resposta
    A->>DB: grava nos dois caches (desta empresa)
    A-->>C: {"answer","sources","origin":"model"}
```

### 5.2 A mesma pergunta por outro colaborador da mesma empresa

```mermaid
sequenceDiagram
    autonumber
    actor C2 as Carlos (Estrela)
    participant A as Assistente
    participant DB as Postgres
    participant P as Provider (IA)

    C2->>A: "Qual o valor do vale-refeição?" (Ana já perguntou)
    A->>DB: cache exato (estrela + pergunta)
    DB-->>A: resposta guardada
    A-->>C2: origin = exact_cache
    Note over A,P: nenhuma chamada ao provider
```

E se for a **Boreal** perguntando: a chave inclui a empresa, o cache da Estrela nem é consultado, e a resposta vem do modelo com os documentos da Boreal.

### 5.3 Pergunta pessoal (nunca vai para o cache)

```mermaid
sequenceDiagram
    autonumber
    actor C as Carlos
    participant A as Assistente
    participant H as hr-fake
    participant P as Provider (IA)

    C->>A: "Quantos dias de férias eu tenho?"
    Note over A: é pessoal: não consulta e não grava cache
    A->>P: embedding da pergunta
    A->>H: GET colaborador (empresa + id da borda)
    H-->>A: nome, saldo, benefícios (CPF e salário nem entram no prompt)
    A->>P: chat com o saldo atual no contexto
    P-->>A: "Saldo de férias disponível: 7 dias."
    A-->>C: origin = model
    Note over A,H: se o RH mudar o saldo, a próxima pergunta já vem atualizada
```

### 5.4 O RH publica um documento (aceito e recusado)

```mermaid
sequenceDiagram
    autonumber
    actor R as RH da empresa
    participant A as Assistente
    participant S as Defesa (safety)
    participant DB as Postgres
    participant P as Provider (IA)

    R->>A: POST /admin/documents {doc_id, title, content}
    A->>S: scan_document(título, texto cru)
    alt contém instrução ao assistente ou pedido de senha/CPF para fora
        S-->>A: achados (regra e linha)
        A-->>R: 422 documento recusado + motivo
    else legítimo
        S-->>A: nada encontrado
        A->>DB: grava o documento
        A->>S: sanitize (sem comentários HTML e frases hostis)
        A->>P: embeddings dos trechos
        A->>DB: troca os trechos do documento (transação)
        A->>DB: descarta os caches desta empresa
        A-->>R: 200 {indexed, unchanged, removed}
    end
```

### 5.5 O RH remove um documento (INC-03 corrigido)

```mermaid
sequenceDiagram
    autonumber
    actor R as RH da empresa
    participant A as Assistente
    participant DB as Postgres

    R->>A: DELETE /admin/documents/auxilio-academia
    A->>DB: remove o documento
    A->>DB: reindex: o que está no índice e não existe mais?
    DB-->>A: auxilio-academia (órfão)
    A->>DB: apaga os trechos órfãos
    A->>DB: descarta os caches desta empresa
    A-->>R: 200 {removed: ["auxilio-academia"]}
    Note over A,DB: perguntas novas e já feitas deixam de citar o documento
```

### 5.6 Como um trace chega ao Jaeger (e o que fica de fora)

```mermaid
sequenceDiagram
    autonumber
    participant A as Assistente
    participant C as Collector
    participant J as Jaeger
    actor S as Suporte / DPO

    A->>C: spans por etapa (OTLP/HTTP)
    Note over A: production: sem conteúdo<br/>development: com as mensagens ao modelo
    Note over C: redige CPF e salário de qualquer atributo
    C->>J: spans já redigidos
    S->>J: consulta o trace
    J-->>S: etapas, empresa, origem, tokens (e conteúdo só em development)
```

### 5.7 O gate decide se uma mudança pode entrar

```mermaid
sequenceDiagram
    autonumber
    actor D as Pessoa do time
    participant G as GitHub Actions
    participant Q as Suíte (evals)
    participant S as Sistema (compose)
    participant B as Baseline v1

    D->>G: push / pull request
    G->>S: docker compose up --wait (production e development)
    G->>Q: python evals/gate.py
    loop cada item
        Q->>S: perguntas, publicações, leitura de /admin/calls e Jaeger
        S-->>Q: resultado
    end
    Q->>B: compara item a item
    alt algum item reprova (regressão, incidente, erro, ausente, novo)
        Q-->>G: saída ≠ 0, lista os itens com motivo e estado na baseline
        G-->>D: ❌ PR bloqueado
    else tudo certo
        Q-->>G: saída 0
        G-->>D: ✅
    end
```

## 6. Como os seis incidentes se encaixam

| Etapa do fluxo | Incidente que mora aqui | O que corrige |
|---|---|---|
| Cache (chave) | INC-01, INC-02 | empresa na chave; pergunta pessoal fora do cache |
| Índice e invalidação | INC-03 | `reindex` espelha a base; caches descartados quando ela muda |
| Montagem do prompt | INC-04 | estável primeiro, data/hora por último |
| Entrada de documentos, contexto e saída | INC-05 | três camadas de defesa fora do modelo |
| Telemetria | INC-06 | Collector no meio, conteúdo por ambiente, CPF/salário redigidos |

## 7. Onde olhar quando algo parece errado

| Sintoma | Primeiro lugar a olhar |
|---|---|
| Resposta de outra empresa ou pessoa | o `origin` da resposta: se for cache, o problema é a chave; se for `model`, olhe o contexto (retrieval) |
| Resposta com valor antigo | `GET /admin/documents`, o `reindex` da última publicação e o `origin` |
| Fatura subiu | `GET :8090/admin/calls`: `cached_tokens` baixo nas chamadas `answer` |
| Resposta estranha ou "não encontrei" inesperado | o span `guard.output` (`app.guard.blocked`) no Jaeger |
| Quero ver o que o modelo recebeu | suba em `development` e abra o span `chat` (`gen_ai.input.messages`) |
