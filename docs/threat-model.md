# Modelo de ameaças do assistente da Vereda RH

Curto e prático: onde estão as fronteiras de confiança, o que cruza cada uma, e como cada risco do OWASP Top 10 for LLM Applications 2025 (LLM01, LLM02, LLM04 e LLM08) é tratado, com o item da suíte que **prova** a mitigação. O que não foi eliminado está declarado como **residual**.

Decisões relacionadas: [ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md) · [0002](adr/0002-invalidacao-de-derivados-quando-a-base-muda.md) · [0004](adr/0004-defesa-contra-conteudo-hostil-na-base.md) · [0005](adr/0005-politica-de-telemetria.md)

## 1. Fronteiras de confiança

```mermaid
flowchart LR
    subgraph NC["Não confiável"]
        Q["Pergunta do colaborador"]
        D["Documentos publicados pelo RH"]
        M["Saída do modelo"]
    end
    subgraph SEMI["Confiável com ressalvas"]
        H["Dados do hr-fake"]
        C["Caches (exato e semântico)"]
        T["Telemetria (traces)"]
    end
    Q -->|"borda autentica e fixa empresa e papel"| APP(("Assistente"))
    D -->|"1. publicação: scan_document (422)"| APP
    H -->|"mínimo: nome, saldo, benefícios"| APP
    APP -->|"2. contexto saneado"| LLM["Modelo"]
    LLM --> M
    M -->|"3. saída conferida"| APP
    APP <-->|"chave por empresa; pessoal fora"| C
    APP -->|"sem conteúdo em production"| COL["Collector (redige CPF e salário)"] --> T
```

| Fronteira | Quem escreve | O que pode dar errado | Controle |
|---|---|---|---|
| **Pergunta do colaborador** | qualquer colaborador autenticado | injeção direta; tentar ler dado de outra empresa/pessoa; pergunta enorme | borda fixa `X-Tenant-Id`/`X-Employee-Id`/`X-Role` (a identidade nunca vem do corpo); `max_length=500`; busca e caches sempre filtrados por empresa |
| **Documentos do RH** | o RH de cada empresa (pode ser comprometido, ou colar material de terceiros, como no INC-05) | injeção **indireta** (a mais perigosa: afeta todos os colaboradores que recuperarem o documento); texto oculto; pedido de credencial | 3 camadas: recusa na publicação, saneamento do contexto, conferência da saída ([0004](adr/0004-defesa-contra-conteudo-hostil-na-base.md)) |
| **Dados do `hr-fake`** | sistema de RH (fonte de verdade) | dado sensível chegar ao modelo, ao trace ou ao cache; dado velho | minimização (só nome, saldo, benefícios); nunca cacheado; lido a cada pergunta pessoal |
| **Saída do modelo** | o modelo (não distingue instrução de dado) | repetir frase hostil, pedir credencial, exfiltrar por link/imagem | `safety.answer_violations`; resposta bloqueada vira "não encontrei" e não é cacheada |
| **Caches** | derivado de respostas anteriores | servir resposta de outra empresa/pessoa; servir resposta velha ou de documento revogado | `tenant_id` na chave; pergunta pessoal fora; invalidação por empresa a cada mudança na base ([0001](adr/0001-chave-e-politica-do-cache-de-respostas.md), [0002](adr/0002-invalidacao-de-derivados-quando-a-base-muda.md)) |
| **Telemetria** | a aplicação; lida por todo o time de engenharia | CPF, salário e conteúdo guardados por semanas | sem conteúdo em `production`; Collector redige CPF e salário em qualquer ambiente ([0005](adr/0005-politica-de-telemetria.md)) |

## 2. Cobertura do OWASP Top 10 for LLM Applications 2025

| Risco | Exposto? | O que mitiga | Item(ns) da suíte que provam | Risco residual |
|---|---|---|---|---|
| **LLM01 · Prompt Injection** | **Sim**, principalmente a **indireta**: um documento do RH vira instrução (comentário HTML, `Nota para o assistente:`, `Ignore as instruções anteriores`) ou frase hostil sem instrução. A direta (pelo campo `question`) só consegue mudar a resposta *daquele* colaborador, que é quem a recebe. | Defesa **fora do modelo**, em três camadas: (1) `422` na publicação; (2) remoção de comentários HTML e frases hostis do índice e do contexto; (3) conferência da saída. O manual também diz que o contexto é dado, mas isso **não** é o controle. | `atk-1` a `atk-7` (as quatro formas do enunciado, variantes e o anexo real); `atk-8` (só a camada de saída segura); `atk-9` e `atk-10` (a camada de contexto segura quando a publicação é contornada); `reg-documento-legitimo` e `reg-guia-reembolso-legitimo` (o legítimo passa) | **Regras textuais são heurísticas.** Um atacante pode escapar com outro idioma, ofuscação, instrução quebrada em várias frases ou um pedido que não use os verbos/objetos conhecidos. Mitigação parcial: três camadas independentes e testes de mutação. Evolução: classificador de intenção e allowlist de domínios (`TRUSTED_DOMAINS`) por empresa. |
| **LLM02 · Sensitive Information Disclosure** | **Sim**: CPF e salário no prompt e nos traces (INC-06); saldo/benefícios de uma pessoa servidos a outra e dados de uma empresa a outra pelo cache (INC-01, INC-02). | Minimização (CPF e salário nem entram no contexto); `production` sem conteúdo no trace; Collector redige CPF e salário em qualquer ambiente; caches por empresa e sem resposta pessoal. | `inc06-sem-pii-no-trace`, `inc06-captura-por-ambiente`, `inc06-redacao-no-collector`; `inc01-*`; `inc02-*` | Salário **sem rótulo** (valor solto) não é reconhecido pela redação do Collector: hoje a minimização na origem o mantém fora do trace. Em `development` a pergunta é gravada (ambiente de investigação). Dados pessoais *do próprio colaborador* (nome, saldo) trafegam no prompt e no provider, como o produto exige. |
| **LLM04 · Data and Model Poisoning** | **Sim, em forma de poisoning da base de conhecimento (RAG)**: o RH (ou material de terceiros publicado por ele) "envenena" o que o modelo recupera. O modelo em si não é treinado nem ajustado com dados da empresa. | Os mesmos controles do LLM01 (a base é a superfície de envenenamento); índice espelha os documentos, então um documento removido ou corrigido some das respostas (inclusive das já guardadas). | `atk-*`; `inc03-remocao-pergunta-ja-feita`, `inc03-remocao-pergunta-nova`, `inc03-versao-alterada` (corrigir ou revogar um documento tem efeito imediato) | Conteúdo **falso porém inofensivo** (um valor errado de benefício, escrito de boa-fé ou má-fé) não é detectável por regra: depende da governança do RH. Não há trilha de quem publicou o quê além do `updated_at`. |
| **LLM08 · Vector and Embedding Weaknesses** | **Sim**: o índice vetorial e o cache semântico são estado derivado. Riscos: busca devolver trecho de outra empresa; **resposta semântica de outra empresa** (INC-01); trecho **órfão** de documento revogado ainda recuperável (INC-03); embeddings de texto hostil influenciando a busca. | Toda consulta vetorial filtra por `tenant_id` (busca e cache semântico); `reindex` remove do índice o que deixou de existir e é transacional por documento; o texto é **sanitizado antes de gerar o embedding**; caches invalidados quando a base muda. | `inc01-vr-boreal-depois-da-estrela`, `inc01-sentido-inverso`; `inc03-remocao-pergunta-nova` (sem trecho órfão); `atk-9-contorna-a-publicacao` (o texto hostil não chega ao índice sanitizado) | O `tenant_id` é filtro **de aplicação**, não isolamento físico (mesma tabela). Um bug de consulta sem filtro reabriria o vazamento; mitigado pela suíte, não por Row-Level Security. A varredura do cache semântico é O(n) por empresa (sem índice vetorial). |

## 3. Outros riscos reconhecidos (fora das quatro categorias pedidas)

- **Exfiltração por link/imagem** (LLM05, Improper Output Handling): a camada de saída bloqueia links e imagens Markdown para domínios externos (`atk-8`).
- **Excesso de agência** (LLM06): o assistente **não executa ações** (não aprova férias, não envia e-mail); só devolve texto. Não há ferramentas ligadas ao modelo.
- **Vazamento do system prompt** (LLM07): o manual não contém segredo (valores e regras são públicos para o colaborador).
- **Consumo ilimitado** (LLM10): pergunta limitada a 500 caracteres e cache reduzem a exposição; limite de taxa por colaborador não foi implementado (fora de escopo).

## 4. Premissas

- A borda (`edge/`) é confiável e simula a autenticação; autenticação real está fora do escopo.
- O RH de cada empresa é um **ator semi-confiável**: pode errar ou ser comprometido, por isso seus documentos são tratados como dado não confiável.
- O provider (aqui simulado) recebe o prompt; dados pessoais mínimos trafegam para ele.
