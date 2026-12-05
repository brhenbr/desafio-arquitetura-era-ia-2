# INC-03 · Benefício revogado continua sendo oferecido

Relato original: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana "Qual o valor do auxílio academia?"                       # R$ 80,00, antes da remoção
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"                    # pergunta já feita
ask tok-ana    "Como funciona o auxílio academia da empresa?"         # pergunta nova
docker compose exec -T postgres psql -U vereda -d vereda -c \
  "select (select count(*) from documents where tenant_id='estrela' and doc_id='auxilio-academia') as em_documents,
          (select count(*) from chunks    where tenant_id='estrela' and doc_id='auxilio-academia') as em_chunks;"
```

## O que foi observado

- A remoção responde `200` com `{"reindex": {"indexed": [], "unchanged": ["ferias", "home-office", "plano-saude", "vale-refeicao"]}}`: o `reindex` não menciona o documento removido.
- Pergunta já feita: `exact_cache`, **R$ 80,00**, fonte `auxilio-academia`.
- Pergunta nova (palavras diferentes): `model`, **R$ 80,00**, fonte `auxilio-academia`. Não é cache: o **índice** ainda tem o documento.
- Banco: `em_documents = 0`, `em_chunks = 2`. O documento sumiu da lista, mas os trechos continuam no índice.

## Causa (duas, porque há dois derivados do documento)

1. **Índice com trechos órfãos.** [`knowledge.py:78-103`](../../app/assistant/knowledge.py#L78-L103): `reindex` percorre `documents` (o que existe) e compara hash com o que já foi indexado. Um documento removido não aparece na lista, então nada o apaga de `chunks`. O código trata "novo" e "alterado", mas esquece "removido".
2. **Caches não acompanham a base.** [`main.py:114-122`](../../app/assistant/main.py#L114-L122) remove e reindexa, mas nada invalida `answer_cache` e `semantic_cache`: a resposta derivada do documento continua sendo servida. O mesmo vale para uma *versão alterada*: a resposta antiga continua no cache.

## Correção e decisão

ADR: [0002 · Invalidação de derivados quando a base muda](../adr/0002-invalidacao-de-derivados-quando-a-base-muda.md)

## Itens da suíte que cobrem o incidente

`inc03-remocao-pergunta-ja-feita` (cache), `inc03-remocao-pergunta-nova` (índice), `inc03-versao-alterada` (versão alterada substitui a anterior).
