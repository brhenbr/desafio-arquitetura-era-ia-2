# INC-02 · Saldo de férias de outra pessoa

Relato original: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana    "Quantos dias de férias eu tenho?"      # 18 dias (o saldo da Ana)
ask tok-carlos "Quantos dias de férias eu tenho?"      # deveria ser 7
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 \
  -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"      # deveria ser 5
```

## O que foi observado

| Quem | Resposta | `origin` |
|---|---|---|
| Ana | Saldo de férias disponível: 18 dias. | `model` |
| Carlos | **Saldo de férias disponível: 18 dias.** (o do colega) | **`exact_cache`** |
| Carlos, depois de o RH mudar o saldo dele para 5 | **18 dias** de novo | `exact_cache` |

Dois defeitos com a mesma raiz: a resposta de uma pessoa foi servida a outra, e a resposta não envelhece quando o `hr-fake` muda.

## Causa

Uma resposta **que depende de quem pergunta e de um sistema externo mutável** é gravada num cache **compartilhado e sem validade**:

- [`app/assistant/main.py:74-77`](../../app/assistant/main.py#L74-L77): se a pergunta é pessoal, os dados do colaborador entram no contexto.
- [`app/assistant/main.py:87-88`](../../app/assistant/main.py#L87-L88): a resposta resultante é gravada nos dois caches como qualquer outra.
- [`app/assistant/main.py:61`](../../app/assistant/main.py#L61): e é lida de volta *antes* de se saber se a pergunta é pessoal.

## Correção e decisão

ADR: [0001 · Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md)

## Itens da suíte que cobrem o incidente

`inc02-saldo-por-colaborador`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-por-colaborador`.
Golden relacionado: `estrela-saldo-ferias-ana`, `boreal-beneficios-bruno`.
