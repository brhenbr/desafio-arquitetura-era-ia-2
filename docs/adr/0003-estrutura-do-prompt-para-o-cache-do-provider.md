# 0003. Estrutura do prompt para o cache do provider: o que é estável primeiro, o que muda por último

- Status: aceita
- Data: 2026-12-05
- Nível: software

Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O cache de prompt do provider é por **prefixo**: a partir de 1.024 tokens em comum com uma chamada recente ao mesmo modelo, a entrada repetida é cobrada a 10%. Não é um cache de respostas: não evita a chamada, só a barateia, e **quebra em silêncio** (sem erro, sem alerta).

Em 12/08 o produto pediu que o modelo recebesse a data e a hora atuais. Elas foram escritas no **início** do system prompt. Como a hora muda a cada chamada, o primeiro caractere de toda requisição passou a ser diferente, e o manual (~1.480 tokens, a parte cara e igual para todo mundo) ficou depois do ponto onde as chamadas divergem. Medido: duas chamadas seguidas de ~1.650 tokens com `cached_tokens = 0`. O custo diário foi de US$ 1,59 para US$ 5,43.

## Opções consideradas

1. **Remover a data e a hora.** Resolve o custo, quebra a feature de 12/08 (prazos que dependem do dia). Proibido pelo enunciado.
2. **Mover a data/hora para o fim do system prompt** (escolhida). O manual, estável, vira o prefixo; a hora vem depois. Mantém a feature e preserva ~1.280 tokens lidos do cache a 10%.
3. **Mover a data/hora para a mensagem do usuário.** Também preserva o prefixo, mas mistura dado de ambiente com a pergunta e com o contexto que o modelo simulado parseia linha a linha; mais risco de efeito colateral.
4. **Arredondar a hora (por exemplo, por dia).** Aumentaria o prefixo estável, mas muda a semântica da feature (a hora deixa de ser atual) e ainda mexe no início do prompt.

## Decisão

`system_prompt()` devolve `MANUAL + "\nData e hora atual: <iso>\n"`: o conteúdo **idêntico em toda chamada** vem primeiro; o que muda, por último. Regra geral registrada para a equipe: *no prompt, a ordem é estável → semi-estável → variável*. Qualquer conteúdo novo que varie por chamada (data, id de requisição, nome do usuário) entra depois do manual, nunca antes.

O princípio vale também para o resto do prompt: a mensagem do usuário começa com `TASK`/`QUESTION` (variáveis), então não contribui para o prefixo, o que é aceitável porque o manual sozinho passa de 1.024 tokens.

## Consequências

- (+) A segunda chamada em diante lê ~1.408 tokens do cache do provider (visto no trace: `gen_ai.usage.cache_read.input_tokens`).
- (+) Feature de 12/08 intacta: a data e a hora continuam indo ao modelo em toda chamada.
- (−) Se alguém editar o manual para menos de ~1.024 tokens, o cache de prompt deixa de ser ativado. A suíte detecta (o item abaixo reprova).
- (−) O TTL do cache do provider é de 5 minutos: em horários de baixo volume o cache esfria. Característica do provider, não da decisão.
- Vigiar: `gen_ai.usage.cache_read.input_tokens` / `gen_ai.usage.input_tokens` no trace (a proporção deveria ficar alta).

## Evidência

| Item da suíte | O que prova |
|---|---|
| `inc04-prefixo-cache-provider` | em duas perguntas seguidas que chegam ao modelo, a segunda chamada `answer` tem `cached_tokens ≥ 1024` |
| `reg-data-hora-no-prompt` | o system prompt continua trazendo `Data e hora atual:` com a hora corrente |

Manual: `POST :8090/admin/reset`; duas perguntas da Daniela; `GET :8090/admin/calls?last=10` mostra `cached_tokens` ≥ 1024 na segunda `answer`. Em `development`, o trace mostra o system prompt terminando em `Data e hora atual: ...`. Código: [`prompt.system_prompt`](../../app/assistant/prompt.py).
