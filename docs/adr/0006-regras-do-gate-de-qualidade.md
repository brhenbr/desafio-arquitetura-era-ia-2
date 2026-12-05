# 0006. Regras do gate de qualidade: comparação pareada com a baseline, avaliadores em código, mesma decisão local e no CI

- Status: aceita
- Data: 2026-12-05
- Nível: corporativa

Vale para qualquer sistema com IA do time: a política de gate não depende deste assistente.

## Contexto

Os seis incidentes responderam `200`. Nenhum monitoramento tradicional os viu, e uma suíte que só olha "a resposta existe" também não. "Reprovar quando a média ficar abaixo de 0,80" parece preciso mas não diz **o que** piorou, e permite que um item crítico quebre enquanto a média sobe. Além disso, o avaliador pode quebrar (serviço fora, exceção) e um gate ingênuo trataria isso como "nada falhou".

## Opções consideradas

1. **Limite de média** (ex.: ≥ 0,80). Simples; esconde regressões individuais e não diz qual item mudou.
2. **Rodar a suíte e exigir 100%**, sem baseline. Estrito, mas não distingue regressão de falha herdada, e sem referência "melhorou" é opinião.
3. **Comparação pareada, item a item, com uma baseline congelada** (escolhida). Cada item desta versão é comparado com o mesmo item na baseline.
4. **Avaliadores com LLM-as-a-judge.** Fora de escopo e desnecessário aqui: o modelo é simulado e os critérios são verificáveis em código (valor, `origin`, `cached_tokens`, atributos do trace).

## Decisão

- **Avaliadores em código, determinísticos**, sobre os instrumentos de prova (resposta e `origin` pela borda, `/admin/calls`, API do Jaeger, `docker compose config`). Cada item tem critério objetivo e motivo legível.
- **Três estados**: `PASS`, `FAIL` (o sistema respondeu errado) e `ERROR` (o avaliador não conseguiu executar: serviço fora do ar, HTTP 5xx, exceção). **`ERROR` nunca conta como aprovado.**
- **Baseline `evals/baselines/v1-baseline.json`**, gerada na tag `v1-baseline` com o `app/` recebido, **nunca regenerada na `main`**.
- **Regras do gate**: reprova (saída ≠ 0) quando:

  | Causa | Condição |
  |---|---|
  | `REGRESSÃO` | um item que passava na baseline falha agora |
  | `INCIDENTE` | um item de incidente, ataque ou requisito falha agora |
  | `ERRO` | um avaliador não consegue executar |
  | `AUSENTE` | um item da baseline sumiu da suíte (não vale apagar um teste incômodo) |
  | `NOVO` | um item criado depois da tag e que não passa (item novo **tem que** passar) |
  | `FALHA` | qualquer outro item (golden, não regressão) que falhe |

- **A saída lista cada item reprovado** com o motivo e o estado na baseline (`baseline: FAIL  agora: FAIL`).
- **A mesma suíte, o mesmo comando, local e no CI**: `python evals/gate.py`. O workflow do GitHub Actions sobe o ambiente e roda o gate em todo push e pull request, **nos dois ambientes** (`production` e `development`), porque a política de captura de conteúdo muda com o ambiente.
- **A suíte prepara e restaura o estado de que precisa** (publicar documentos pelo token do RH, resetar os simuladores, republicar os originais), em vez de depender de uma rota de reset que a aplicação não tem.
- **Itens de não regressão** (sem campo `incident`) protegem o que já funciona e uma correção apressada poderia quebrar (ex.: o cache continuar valendo dentro da empresa; o documento legítimo ser respondido). Desligar o cache resolveria o INC-01 e o gate reprovaria.

## Consequências

- (+) Diz *qual* item quebrou, *por quê* e em que estado estava; impede o item crítico de se esconder atrás de uma média.
- (+) "Teste que nunca falhou não foi testado": a baseline prova que cada item de incidente **falha** na versão recebida e **passa** na corrigida.
- (−) A suíte assume um ambiente recém-subido (`docker compose down -v`). Itens cuja pergunta precisa chegar ao modelo publicam antes um documento de preparo para esfriar o cache, o que dá robustez a reexecuções, mas não substitui o ambiente limpo.
- (−) Itens que dependem do Jaeger esperam o exportador em lote (até ~20 s): o gate leva alguns minutos.
- (−) A baseline é um artefato versionado de 22+ falhas esperadas: é preciso entender que "FAIL na baseline" é o ponto de partida, não um defeito do gate.
- Operar: nunca regenerar `v1-baseline.json`; novos itens entram sem estado na baseline e devem passar.

## Evidência

- Testes da lógica do gate: `python -m pytest evals/test_gate.py` (regressão, incidente, erro, ausente, novo, formato da saída).
- Gate aprovado na `main`; reprovado contra o `app/` da `v1-baseline` (lista os itens de incidente com motivo); reprovado com `docker compose stop app` (36 erros de avaliador). Comandos e links de execuções do CI no [README](../../README.md#gate-e-ci).
