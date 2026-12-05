# 0002. Invalidação de derivados quando a base muda: índice espelha os documentos e os caches da empresa são descartados

- Status: aceita
- Data: 2026-12-05
- Nível: solução

Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

Do documento do RH derivam duas coisas: o **índice** (`chunks` + embeddings) e as **respostas guardadas** (os dois caches). Na versão recebida:

- `reindex` percorria só os documentos que **existem**. Um documento removido não aparecia na lista, então os trechos dele ficavam no índice (no teste: `em_documents = 0`, `em_chunks = 2`). Perguntas novas ainda o encontravam.
- Nada descartava as respostas já guardadas: a pergunta repetida continuava vindo de cache com o valor revogado. O mesmo vale para uma **versão alterada**: o índice era refeito, mas a resposta antiga ficava no cache.

Derivado desatualiza; a pergunta é *quem garante que ele acompanha a fonte*. Remover só os trechos resolve metade do problema.

## Opções consideradas

**Para o índice**

1. *Reindexar tudo a cada publicação ou remoção.* Simples e correto, mas refaz embeddings de documentos que não mudaram (custo e latência crescem com a base).
2. *Reindexação incremental com remoção dos órfãos* (escolhida): compara o conjunto de documentos com o conjunto indexado; indexa o novo ou alterado, pula o inalterado (por hash) e apaga o que deixou de existir.
3. *Apagar os trechos no próprio `DELETE`.* Corrige a remoção, mas deixa o `reindex` incompleto; qualquer outra via que remova um documento reabriria o defeito. A regra "o índice espelha os documentos" precisa morar no `reindex`.

**Para os caches**

1. *Invalidar só as entradas que citam o documento.* Preciso, mas incorreto: uma resposta "não encontrei" não cita nada e fica errada quando o documento novo passa a respondê-la; uma resposta pode ter sido composta usando o trecho sem citá-lo.
2. *TTL curto.* Reduz a janela, não a elimina. Um benefício revogado seria oferecido por até o TTL.
3. *Descartar todas as respostas guardadas da empresa quando a base dela muda* (escolhida). Simples, correto, e a base muda raramente (publicação do RH).
4. *Versão da base na chave do cache.* Equivalente em efeito, com mais estado para manter.

## Decisão

- `knowledge.reindex(tenant)` faz o índice **espelhar** os documentos: remove os trechos de documentos inexistentes (`removed`), reindexa o novo ou alterado (`indexed`) e pula o inalterado (`unchanged`). A troca de trechos de um documento é uma **transação** (delete + insert): ninguém lê um documento pela metade, e não sobra trecho velho.
- Depois de publicar ou remover, `main.reindex_and_invalidate` chama `cache.invalidate_tenant(tenant)` **sempre que o índice mudou** (ou se o `reindex` falhou, porque sem saber o que mudou o seguro é não servir nada antigo).
- Republicar o mesmo conteúdo não muda nada e não invalida (idempotência).
- Na subida, a aplicação reindexa todas as empresas (`seed`): se as regras de segurança mudarem (`safety.VERSION` entra no hash), o índice se corrige sozinho.

## Consequências

- (+) Remoção e alteração valem para perguntas novas e já feitas.
- (+) `reindex` é idempotente e barato quando nada mudou.
- (−) Após qualquer mudança na base, o cache da empresa esfria: as primeiras perguntas voltam a chamar o modelo. Custo pontual e raro.
- (−) Janela entre `upsert` e a invalidação em que uma pergunta concorrente pode gravar resposta com índice velho. Concorrência está **fora de escopo** do desafio; em produção, usar uma versão da base na chave fecharia a janela.
- Operar: observar o `removed` no retorno de `DELETE /admin/documents/{doc_id}` (`reindex.removed`).

## Evidência

| Item da suíte | O que prova |
|---|---|
| `inc03-remocao-pergunta-ja-feita` | depois do DELETE, a pergunta já feita não devolve R$ 80,00 nem cita o documento |
| `inc03-remocao-pergunta-nova` | uma pergunta com palavras novas também não (o índice não tem órfãos) |
| `inc03-versao-alterada` | a versão alterada substitui a anterior, inclusive na pergunta já feita |

Manual: `DELETE /admin/documents/auxilio-academia` responde `{"reindex": {"removed": ["auxilio-academia"], ...}}`; no banco, `select count(*) from chunks where doc_id='auxilio-academia'` dá `0`. Código: [`knowledge.reindex`](../../app/assistant/knowledge.py), [`main.reindex_and_invalidate`](../../app/assistant/main.py), [`cache.invalidate_tenant`](../../app/assistant/cache.py).
