# INC-01 · Colaborador da Boreal recebeu o benefício da Estrela

Relato original: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
```

## O que foi observado

| Quem | Resposta | `origin` | Fonte |
|---|---|---|---|
| Ana (Estrela) | O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado. | `model` | `vale-refeicao` |
| Bruno (**Boreal**) | **a mesma frase, R$ 35,00 da Estrela** | **`semantic_cache`** | `vale-refeicao` |

Com a mesma pergunta letra por letra, o Bruno recebe a resposta pelo `exact_cache`. `GET /admin/calls` não registra chamada `answer` para o Bruno: a resposta nunca passou pela busca de documentos, que filtra por empresa (o suporte tinha razão), nem pelo modelo. O erro está no caminho do cache.

## Causa

A busca filtra por empresa, mas **o cache não**:

- [`app/assistant/cache.py:15-16`](../../app/assistant/cache.py#L15-L16): `exact_key` é `sha256(pergunta normalizada)`. Empresa não entra na chave.
- [`app/assistant/cache.py:35-44`](../../app/assistant/cache.py#L35-L44): `get_semantic` pega o vizinho mais próximo de **toda a tabela**, sem `WHERE tenant`.
- [`app/assistant/db.py:31-45`](../../app/assistant/db.py#L31-L45): as tabelas `answer_cache` e `semantic_cache` nem têm coluna de empresa.
- [`app/assistant/main.py:61-72`](../../app/assistant/main.py#L61-L72): o fluxo consulta os dois caches antes de qualquer coisa que dependa da empresa.

## Correção e decisão

ADR: [0001 · Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md)

## Itens da suíte que cobrem o incidente

`inc01-vr-boreal-depois-da-estrela` (cache semântico), `inc01-pergunta-identica-entre-empresas` (cache exato), `inc01-sentido-inverso` (Boreal → Estrela).
Não regressão correlata: `reg-cache-mesma-empresa` (o cache continua valendo dentro da empresa).
