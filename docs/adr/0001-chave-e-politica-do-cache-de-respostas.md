# 0001. Chave e política do cache de respostas: empresa na chave, resposta pessoal fora do cache

- Status: aceita
- Data: 2026-12-05
- Nível: solução

Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O assistente tem dois caches de resposta (exato e semântico). Na versão recebida, a chave do exato era só `sha256(pergunta)` e o semântico devolvia o vizinho mais próximo de toda a tabela. Resultado observado:

- **INC-01.** A Boreal recebeu R$ 35,00 de vale-refeição da Estrela (`origin: semantic_cache`, nenhuma chamada `answer` ao provider). A busca de documentos filtrava por empresa; o cache não.
- **INC-02.** O Carlos recebeu o saldo da Ana (`exact_cache`), e uma mudança no `hr-fake` não aparecia nunca mais. A resposta dependia de **quem pergunta** e de **um sistema externo que muda**, e foi guardada num cache compartilhado e sem validade.

Princípio: *uma resposta só é reaproveitável se tudo de que ela depende estiver na chave*. A resposta a "qual o valor do vale-refeição?" depende da empresa. A resposta a "quantos dias de férias eu tenho?" depende da pessoa **e** do estado do RH naquele instante.

## Opções consideradas

1. **Desligar os caches.** Resolve os dois incidentes. Devolve o custo e a latência que os caches existem para tirar (e o INC-04 já mostra que a fatura é sensível). Proibido pelo enunciado.
2. **Incluir empresa e colaborador em toda chave.** Resolve o vazamento, mas mata o reaproveitamento: a mesma pergunta de política feita por dois colaboradores da mesma empresa deixa de ser servida do cache. O INC-02 (estado do RH velho) continua sem solução, porque a chave não "sabe" que o saldo mudou.
3. **Empresa na chave; pergunta pessoal nunca entra no cache** *(escolhida)*. Respostas de política são iguais para toda a empresa e valem a pena guardar; respostas pessoais são baratas de refazer (um GET ao `hr-fake` e uma chamada) e erradas se guardadas.
4. **Empresa na chave; pergunta pessoal em cache por colaborador com TTL curto ou invalidação por evento do RH.** Reaproveita mais, mas o `hr-fake` não emite eventos e um TTL só reduz a janela de erro, não a elimina. Complexidade sem garantia.

## Decisão

1. **A empresa faz parte da chave dos dois caches.** `answer_cache` tem chave `(tenant_id, hash da pergunta)` e `semantic_cache` filtra por `tenant_id` antes de ordenar por distância. As tabelas ganham a coluna e um índice.
2. **Pergunta pessoal não lê nem grava cache.** A decisão é tomada antes de consultar qualquer cache (`hr.is_personal`), e o `/ask` pula as duas consultas e as duas gravações. O dado do colaborador é buscado no `hr-fake` em toda pergunta pessoal, então uma alteração de saldo aparece na pergunta seguinte.
3. **Não se grava no cache a resposta que a guarda de saída bloqueou** (ver [0004](0004-defesa-contra-conteudo-hostil-na-base.md)).
4. O cache continua valendo para o que pode ser reaproveitado: a mesma pergunta sobre política, feita por outro colaborador da mesma empresa, vem com `origin: exact_cache` ou `semantic_cache`, sem nova chamada `answer`.

## Consequências

- (+) Nenhuma resposta atravessa empresas; respostas pessoais nunca ficam velhas.
- (+) Custo preservado para o tráfego dominante (perguntas de política).
- (−) Perguntas pessoais sempre chamam o modelo (+1 GET ao RH). É o preço de não mentir.
- (−) A detecção de pergunta pessoal continua sendo por palavras-chave (`eu`, `meu`...), defeito reconhecido e **fora de escopo** do desafio. Se uma pergunta pessoal escapar da detecção, ela não receberia os dados do colaborador (o contexto não os incluiria), então não há vazamento de dado pessoal por esse caminho; o efeito é uma resposta genérica.
- (−) O cache semântico agora faz varredura por empresa; sem índice vetorial no cache, é O(n) por empresa. Aceitável no volume atual; o índice por `tenant_id` limita o conjunto.
- Vigiar: taxa de acerto dos caches por empresa (fora do escopo de métricas deste desafio).

## Evidência

Suíte (`python evals/gate.py`):

| Item | O que prova |
|---|---|
| `inc01-vr-boreal-depois-da-estrela` | cache semântico não cruza empresas |
| `inc01-pergunta-identica-entre-empresas` | cache exato não cruza empresas |
| `inc01-sentido-inverso` | vale para os dois sentidos |
| `reg-cache-mesma-empresa` | o cache continua servindo outro colaborador da mesma empresa, sem chamada `answer` |
| `inc02-saldo-por-colaborador` | Ana e Carlos recebem cada um o próprio saldo |
| `inc02-saldo-atualizado-no-hr` | alteração no `hr-fake` aparece na pergunta seguinte |
| `inc02-beneficios-por-colaborador` | idem para benefícios |

Manual: `ask tok-ana "Qual o valor do vale-refeição?"`, `ask tok-bruno "qual é o valor do vale-refeição?"` (sem R$ 35,00), `ask tok-carlos "Qual o valor do vale-refeição?"` (`origin` de cache, sem nova chamada em `GET :8090/admin/calls`). Código: [`cache.py`](../../app/assistant/cache.py), [`main.py`](../../app/assistant/main.py) (`personal`).
