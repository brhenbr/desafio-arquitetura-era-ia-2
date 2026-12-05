#!/usr/bin/env python
"""O gate de qualidade: roda a suíte e compara, item a item, com a baseline v1.

    python evals/gate.py                      # roda a suíte e compara com evals/baselines/v1-baseline.json
    python evals/gate.py --report r.json      # compara um relatório já gerado (não roda a suíte)

Reprova (saída 1) quando:
  REGRESSÃO  um item que passava na baseline falha agora;
  INCIDENTE  um item de incidente, ataque ou requisito falha agora;
  ERRO       um avaliador não consegue executar (serviço fora do ar, exceção);
  AUSENTE    um item da baseline sumiu da suíte;
  NOVO       um item que não existia na baseline não passa (item novo precisa passar);
  FALHA      qualquer outro item (golden, não regressão) falha: nada fica "falhando em silêncio".
A baseline nunca é regenerada na main.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_BASELINE = HERE / "baselines" / "v1-baseline.json"
MUST_PASS_KINDS = {"incident", "attack", "requirement"}


def classify(item: dict | None, base: dict | None) -> str | None:
    """Devolve o motivo da reprovação do item, ou None se ele está ok. `item` None = sumiu da suíte."""
    if item is None:
        return "AUSENTE"
    if item["status"] == "ERROR":
        return "ERRO"
    if item["status"] == "PASS":
        return None
    if base is None:
        return "NOVO"
    if base["status"] == "PASS":
        return "REGRESSÃO"
    if item["kind"] in MUST_PASS_KINDS:
        return "INCIDENTE"
    return "FALHA"


def compare(report: dict, baseline: dict) -> tuple[list[str], list[str], bool]:
    """Devolve (linhas de saída, linhas de resumo, aprovado)."""
    base_by_id = {i["id"]: i for i in baseline["items"]}
    cur_by_id = {i["id"]: i for i in report["items"]}
    lines, causes = [], {}
    for item in report["items"]:
        base = base_by_id.get(item["id"])
        cause = classify(item, base)
        label = f" ({item['incident']})" if item.get("incident") else ""
        base_state = base["status"] if base else "(novo)"
        head = "FAIL " if cause else "PASS "
        if item["status"] == "ERROR":
            head = "ERROR"
        lines.append(f"{head} {item['id']}{label}  baseline: {base_state}  agora: {item['status']}")
        if cause:
            lines.append(f"      [{cause}] motivo: {item['reason']}")
            causes[cause] = causes.get(cause, 0) + 1
    for item_id, base in base_by_id.items():
        if item_id not in cur_by_id:
            lines.append(f"FAIL  {item_id}  baseline: {base['status']}  agora: (ausente)")
            lines.append("      [AUSENTE] motivo: o item da baseline não está mais na suíte")
            causes["AUSENTE"] = causes.get("AUSENTE", 0) + 1
    ok = not causes
    names = {"REGRESSÃO": "regressão(ões)", "INCIDENTE": "item(ns) de incidente/ataque/requisito falhando",
             "ERRO": "avaliador(es) com erro", "AUSENTE": "item(ns) ausente(s)", "NOVO": "item(ns) novo(s) falhando",
             "FALHA": "item(ns) falhando"}
    detail = ", ".join(f"{n} {names[c]}" for c, n in causes.items())
    summary = [f"gate: {'APROVADO' if ok else 'REPROVADO'}" + (f" ({detail})" if detail else "")]
    return lines, summary, ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    ap.add_argument("--report", help="usa um relatório existente em vez de rodar a suíte")
    ap.add_argument("--out", help="onde gravar o relatório da execução")
    args = ap.parse_args()

    baseline_path = Path(args.baseline)
    if not baseline_path.exists():
        print(f"gate: REPROVADO (baseline não encontrada: {baseline_path})")
        return 1
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))

    if args.report:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    else:
        sys.path.insert(0, str(HERE))
        import run  # noqa: E402

        report = run.run_suite(quiet=True)
        print(f"relatório: {run.write_report(report, args.out)}\n")

    lines, summary, ok = compare(report, baseline)
    print("\n".join(lines))
    print(f"\nambiente da aplicação: {report.get('app_environment', '?')} | itens: {report['summary']}")
    print("\n".join(summary))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
