# INC-04 · O custo com IA mais que triplicou, sem nenhum erro

Relato original: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

| Chamada | `input_tokens` | `cached_tokens` | Custo |
|---|---|---|---|
| answer 1 | 1.643 | 0 | US$ 0,0045175 |
| answer 2 | 1.657 | **0** | US$ 0,0044925 |

Duas chamadas seguidas, com 1.600+ tokens cada, e **nada** reaproveitado do cache de prompt. A parte fixa (o manual do assistente, ~1.300 tokens) deveria ser lida a 10% do preço.

A data da mudança confere com o [`CHANGELOG.md`](../../app/CHANGELOG.md): **12/08**, "o assistente passa a receber a data e a hora atuais no início das instruções".

## Causa

[`app/assistant/prompt.py:66-68`](../../app/assistant/prompt.py#L66-L68): `system_prompt()` devolve `"Data e hora atual: {agora}\n\n{MANUAL}"`. O cache de prompt do provider é **por prefixo** (README do provider): só reaproveita a parte inicial idêntica. Colocar algo que muda a cada chamada **no início** muda o primeiro caractere de toda requisição e zera o aproveitamento. O manual inteiro (a parte cara e estável) fica depois do ponto onde as chamadas já divergiram.

Conta: ~1.280 tokens lidos do cache custam US$ 0,25/M em vez de 2,50/M, uma economia de ~64% da entrada. Perdê-la em ~1.200 chamadas por dia explica o salto de US$ 1,59 para US$ 5,43 por dia.

## Correção e decisão

ADR: [0003 · Estrutura do prompt para o cache do provider](../adr/0003-estrutura-do-prompt-para-o-cache-do-provider.md)

## Itens da suíte que cobrem o incidente

`inc04-prefixo-cache-provider` (cached_tokens ≥ 1024 na segunda chamada).
Não regressão correlata: `reg-data-hora-no-prompt` (a data e a hora continuam indo ao modelo).
