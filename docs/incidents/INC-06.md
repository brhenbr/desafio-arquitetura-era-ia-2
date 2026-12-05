# INC-06 · CPF e salário na telemetria

Relato original: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-bruno "Quantos dias de férias eu tenho?"
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00'
```

Ou, na interface, em `http://localhost:16686`, abra o trace de `ask` e leia o atributo `app.prompt`.

## O que foi observado

O span `ask` tem os atributos `app.question`, `app.prompt` e `app.answer`. O `app.prompt` de uma pergunta pessoal contém:

```
[source: colaborador]
Nome: Bruno Alves
CPF: 315.948.207-83
Salário: R$ 7.400,00
Saldo de férias disponível: 25 dias.
```

A busca por CPF e salários nos traces encontra valores reais. A pergunta, o prompt inteiro e a resposta ficam guardados "por semanas" para todo o time de engenharia.

## Causa (três, em camadas)

1. [`prompt.py:71-79`](../../app/assistant/prompt.py#L71-L79): `employee_block` coloca **CPF e salário** no contexto, embora nenhuma pergunta suportada precise deles (o assistente responde saldo de férias e benefícios).
2. [`main.py:58-59`](../../app/assistant/main.py#L58-L59) e [`main.py:91-92`](../../app/assistant/main.py#L91-L92): a aplicação grava pergunta, prompt e resposta no span **em qualquer ambiente**. Não há política de captura.
3. [`telemetry.py:16`](../../app/assistant/telemetry.py#L16) e [`compose.yaml:44`](../../compose.yaml#L44): a aplicação exporta **direto ao Jaeger**; não existe um ponto intermediário onde dado sensível possa ser barrado antes de ser guardado.

## Correção e decisão

ADR: [0005 · Política de telemetria](../adr/0005-politica-de-telemetria.md)

## Itens da suíte que cobrem o incidente

`inc06-sem-pii-no-trace`, `inc06-captura-por-ambiente`, `inc06-redacao-no-collector`.
Requisitos de observabilidade relacionados: `obs-spans-por-etapa`, `obs-collector-no-caminho`.
