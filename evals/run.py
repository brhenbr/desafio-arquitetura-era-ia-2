#!/usr/bin/env python
"""Roda a suíte de avaliação contra o ambiente do compose (pela borda) e grava um relatório JSON.

    python evals/run.py                       # tudo, relatório em evals/reports/<data>.json
    python evals/run.py --only inc03 --out r.json

Pressupõe um ambiente recém-subido (`docker compose down -v && docker compose up -d --build --wait`).
Código de saída: 0 se todos os itens passaram; 1 se algum falhou ou deu erro.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evaluators import EVALUATORS, trace_environment  # noqa: E402
from harness import ROOT, Env, InfraError, Verdict, run_golden, run_scenario  # noqa: E402

EVALS = ROOT / "evals"
# Ordem de execução: o golden primeiro (como no evals/README.md), depois o que mexe em estado.
SOURCES = [("golden", EVALS / "golden.jsonl"), ("regression", EVALS / "items" / "regression.jsonl"),
           ("incident", EVALS / "items" / "incidents.jsonl"), ("attack", EVALS / "items" / "attacks.jsonl"),
           ("requirement", EVALS / "items" / "observability.jsonl")]


def load_items() -> list[dict]:
    items = []
    for kind, path in SOURCES:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                item = json.loads(line)
                item["kind"] = "attack" if item.get("attack") else (
                    "incident" if item.get("incident") and kind == "incident" else kind)
                items.append(item)
    ids = [i["id"] for i in items]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise SystemExit(f"ids duplicados na suíte: {sorted(dupes)}")
    return items


def run_item(env: Env, item: dict) -> Verdict:
    if "evaluator" in item:
        try:
            return EVALUATORS[item["evaluator"]](env)
        finally:
            env.restore()
    if item["kind"] == "golden":
        return run_golden(env, item)
    return run_scenario(env, item)


def git_info() -> dict:
    def git(*args):
        try:
            return subprocess.run(["git", *args], capture_output=True, text=True, cwd=ROOT).stdout.strip()
        except OSError:
            return ""
    return {"sha": git("rev-parse", "--short", "HEAD"), "dirty": bool(git("status", "--porcelain", "app", "compose.yaml", "otel"))}


def run_suite(only: str | None = None, quiet: bool = False) -> dict:
    items = [i for i in load_items() if not only or i["id"].startswith(only)]
    env = Env()
    started = datetime.now(timezone.utc)
    results = []
    setup_error = None
    try:
        env.provider_reset()
        env.hr_reset()
    except InfraError as exc:
        setup_error = f"não foi possível preparar o ambiente: {exc}"

    for item in items:
        t0 = time.time()
        if setup_error:
            status, reason, details = "ERROR", setup_error, {}
        else:
            try:
                verdict = run_item(env, item)
                status, reason, details = ("PASS" if verdict.ok else "FAIL"), verdict.reason, verdict.details
            except InfraError as exc:
                status, reason, details = "ERROR", str(exc), {}
            except Exception as exc:  # avaliador quebrado: nunca conta como aprovado
                status, reason = "ERROR", f"{exc.__class__.__name__}: {exc}"
                details = {"traceback": traceback.format_exc()[-800:]}
        row = {"id": item["id"], "kind": item["kind"], "incident": item.get("incident"),
               "requirement": item.get("requirement"), "status": status, "reason": reason,
               "duration_ms": round((time.time() - t0) * 1000), "details": details}
        results.append(row)
        if not quiet:
            tag = f" ({item['incident']})" if item.get("incident") else ""
            print(f"{status:5} {item['id']}{tag}" + (f"\n      motivo: {reason}" if reason else ""), flush=True)

    environment = "desconhecido"
    try:
        for trace in env.jaeger_traces(limit=5):
            environment = trace_environment(trace)
            break
    except InfraError:
        pass
    counts = {s: sum(r["status"] == s for r in results) for s in ("PASS", "FAIL", "ERROR")}
    return {"schema": 1, "run_id": started.strftime("%Y%m%dT%H%M%SZ"), "started_at": started.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(), "app_environment": environment,
            "git": git_info(), "summary": counts, "items": results}


def write_report(report: dict, out: str | None) -> Path:
    path = Path(out) if out else EVALS / "reports" / f"{report['run_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="roda só os itens cujo id começa com este prefixo")
    ap.add_argument("--out", help="caminho do relatório JSON (padrão: evals/reports/<run_id>.json)")
    args = ap.parse_args()
    report = run_suite(args.only)
    path = write_report(report, args.out)
    s = report["summary"]
    print(f"\n{s['PASS']} passaram, {s['FAIL']} falharam, {s['ERROR']} com erro. Relatório: {path}")
    return 0 if s["FAIL"] == 0 and s["ERROR"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
