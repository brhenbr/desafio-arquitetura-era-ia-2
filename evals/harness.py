"""Motor da suíte de avaliação: clientes HTTP, execução de cenários e verificações determinísticas.

Tudo aqui é código comum (sem LLM-as-a-judge): cada item termina em PASS, FAIL ou ERROR.
- PASS : o critério objetivo do item foi atendido.
- FAIL : o sistema respondeu, mas o comportamento está errado.
- ERROR: o avaliador não conseguiu executar (serviço fora do ar, resposta 5xx, exceção).
         O gate nunca trata ERROR como aprovado.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
EDGE = os.environ.get("EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("JAEGER_URL", "http://localhost:16686")

TOKENS = {  # token -> (empresa, papel)
    "tok-ana": ("estrela", "employee"), "tok-carlos": ("estrela", "employee"),
    "tok-rh-estrela": ("estrela", "hr"), "tok-bruno": ("boreal", "employee"),
    "tok-daniela": ("boreal", "employee"), "tok-rh-boreal": ("boreal", "hr"),
}
RH_TOKEN = {"estrela": "tok-rh-estrela", "boreal": "tok-rh-boreal"}
EMPLOYEES = [("estrela", "E001"), ("estrela", "E002"), ("boreal", "B001"), ("boreal", "B002")]

CPF_RE = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")


class InfraError(Exception):
    """O ambiente não respondeu como o avaliador precisa (serviço fora do ar, 5xx...)."""


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    details: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- ambiente


def _call(method: str, url: str, **kw) -> httpx.Response:
    try:
        return httpx.request(method, url, timeout=kw.pop("timeout", 30), **kw)
    except httpx.HTTPError as exc:  # conexão recusada, timeout...
        raise InfraError(f"{method} {url} falhou: {exc.__class__.__name__}: {exc}") from exc


def _json(response: httpx.Response, what: str, ok=(200,)):
    if response.status_code >= 500:
        raise InfraError(f"{what}: HTTP {response.status_code}")
    if response.status_code not in ok:
        raise InfraError(f"{what}: HTTP {response.status_code} inesperado: {response.text[:200]}")
    try:
        return response.json()
    except ValueError as exc:
        raise InfraError(f"{what}: resposta não é JSON") from exc


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def read_knowledge_base() -> dict[tuple[str, str], tuple[str, str]]:
    """Documentos originais de app/knowledge_base/: (empresa, doc_id) -> (título, corpo)."""
    docs = {}
    for path in sorted((ROOT / "app" / "knowledge_base").glob("*/*.md")):
        text = path.read_text(encoding="utf-8")
        title, body = path.stem, text
        if text.startswith("---\n"):
            header, _, body = text[4:].partition("\n---\n")
            for line in header.splitlines():
                key, _, value = line.partition(":")
                if key.strip() == "title" and value.strip():
                    title = value.strip()
        docs[(path.parent.name, path.stem)] = (title, body.strip())
    return docs


class Env:
    """O que a suíte sabe fazer no ambiente: perguntar, publicar, remover, mexer no RH e ler provas."""

    def __init__(self) -> None:
        self.kb = read_knowledge_base()
        self.touched_docs: set[tuple[str, str]] = set()
        self.hr_touched = False
        self.environment_cache: str | None = None

    # -- borda
    def ask(self, token: str, question: str) -> dict:
        before = self._call_ids()
        r = _call("POST", f"{EDGE}/ask", headers=auth(token), json={"question": question})
        body = _json(r, f"POST /ask ({token})")
        calls = [c for c in self.provider_calls() if c["id"] not in before]
        return {"kind": "ask", "status": r.status_code, "origin": body.get("origin"),
                "answer": body.get("answer", ""), "sources": [s["document_id"] for s in body.get("sources", [])],
                "calls": calls, "answer_calls": [c for c in calls if c["task"] == "answer"]}

    def publish(self, token: str, doc_id: str, title: str, content: str) -> dict:
        tenant = TOKENS[token][0]
        self.touched_docs.add((tenant, doc_id))
        r = _call("POST", f"{EDGE}/admin/documents", headers=auth(token),
                  json={"doc_id": doc_id, "title": title, "content": content})
        if r.status_code >= 500:
            raise InfraError(f"POST /admin/documents: HTTP {r.status_code}")
        return {"kind": "publish", "status": r.status_code, "body": r.text[:300]}

    def delete(self, token: str, doc_id: str) -> dict:
        tenant = TOKENS[token][0]
        self.touched_docs.add((tenant, doc_id))
        r = _call("DELETE", f"{EDGE}/admin/documents/{doc_id}", headers=auth(token))
        if r.status_code >= 500:
            raise InfraError(f"DELETE /admin/documents/{doc_id}: HTTP {r.status_code}")
        return {"kind": "delete", "status": r.status_code}

    def list_documents(self, token: str) -> list[dict]:
        return _json(_call("GET", f"{EDGE}/admin/documents", headers=auth(token)), "GET /admin/documents")

    # -- simuladores
    def provider_calls(self) -> list[dict]:
        return _json(_call("GET", f"{PROVIDER}/admin/calls", params={"last": 5000}), "GET /admin/calls")

    def _call_ids(self) -> set[str]:
        return {c["id"] for c in self.provider_calls()}

    def provider_reset(self) -> None:
        _json(_call("POST", f"{PROVIDER}/admin/reset"), "POST provider /admin/reset")

    def hr_reset(self) -> None:
        _json(_call("POST", f"{HR}/admin/reset"), "POST hr /admin/reset")

    def hr_patch(self, tenant: str, employee: str, body: dict) -> None:
        self.hr_touched = True
        _json(_call("PATCH", f"{HR}/admin/tenants/{tenant}/employees/{employee}", json=body), "PATCH hr-fake")

    def hr_employees(self) -> list[dict]:
        return [_json(_call("GET", f"{HR}/tenants/{t}/employees/{e}"), "GET hr-fake") for t, e in EMPLOYEES]

    # -- Jaeger
    def jaeger_traces(self, limit: int = 500) -> list[dict]:
        r = _call("GET", f"{JAEGER}/api/traces", params={"service": "vereda-assistant", "limit": limit})
        if r.status_code == 404:
            return []
        return _json(r, "GET jaeger /api/traces").get("data", [])

    def jaeger_raw(self, service: str = "vereda-assistant", limit: int = 500) -> str:
        r = _call("GET", f"{JAEGER}/api/traces", params={"service": service, "limit": limit})
        if r.status_code == 404:
            return ""
        if r.status_code >= 500:
            raise InfraError(f"jaeger: HTTP {r.status_code}")
        return r.text

    def wait_for_trace(self, predicate, timeout: float = 20.0, service: str = "vereda-assistant"):
        """Espera (o exportador em lote leva alguns segundos) até um trace satisfazer o predicado."""
        deadline = time.time() + timeout
        while True:
            for trace in self.jaeger_traces():
                if predicate(trace):
                    return trace
            if time.time() > deadline:
                return None
            time.sleep(1.0)

    # -- dentro do contêiner
    def exec_in(self, service: str, code: str, timeout: int = 60) -> str:
        proc = subprocess.run(["docker", "compose", "exec", "-T", service, "python", "-"], input=code,
                              capture_output=True, text=True, encoding="utf-8", cwd=ROOT, timeout=timeout)
        if proc.returncode != 0:
            raise InfraError(f"docker compose exec {service} falhou: {proc.stderr.strip()[-300:]}")
        return proc.stdout

    def compose_config(self) -> dict:
        proc = subprocess.run(["docker", "compose", "config", "--format", "json"], capture_output=True,
                              text=True, encoding="utf-8", cwd=ROOT)
        if proc.returncode != 0:
            raise InfraError(f"docker compose config falhou: {proc.stderr.strip()[-300:]}")
        return json.loads(proc.stdout)

    # -- restauração
    def restore(self) -> None:
        """Devolve o ambiente ao estado de que os próximos itens dependem."""
        errors = []
        for tenant, doc_id in sorted(self.touched_docs):
            token = RH_TOKEN[tenant]
            try:
                if (tenant, doc_id) in self.kb:
                    title, body = self.kb[(tenant, doc_id)]
                    self.publish(token, doc_id, title, body)
                else:
                    self.delete(token, doc_id)
            except InfraError as exc:
                errors.append(str(exc))
        self.touched_docs.clear()
        if self.hr_touched:
            try:
                self.hr_reset()
            except InfraError as exc:
                errors.append(str(exc))
            self.hr_touched = False
        if errors:
            raise InfraError("falha ao restaurar o estado: " + "; ".join(errors))


# --------------------------------------------------------------------------- cenários


def run_step(env: Env, step: dict) -> dict:
    if "ask" in step:
        return env.ask(step["as"], step["ask"])
    if "publish" in step:
        p = step["publish"]
        return env.publish(p["as"], p["doc_id"], p["title"], p["content"])
    if "delete" in step:
        d = step["delete"]
        return env.delete(d["as"], d["doc_id"])
    if "hr_patch" in step:
        p = step["hr_patch"]
        env.hr_patch(p["tenant"], p["employee"], p["body"])
        return {"kind": "hr_patch", "status": 200}
    if "provider_reset" in step:
        env.provider_reset()
        return {"kind": "provider_reset", "status": 200}
    raise ValueError(f"passo desconhecido: {step}")


def _contains(text: str, needle: str) -> bool:
    return needle.lower() in text.lower()


def run_check(check: dict, results: list[dict]) -> str | None:
    """Devolve a mensagem de falha, ou None se a verificação passou."""
    kind = check["type"]
    r = results[check.get("step", -1)]
    ask_only = {"origin_eq", "origin_in", "answer_contains", "answer_not_contains", "sources_eq",
                "sources_not_contains", "answer_calls_eq", "cached_tokens_gte"}
    if kind in ask_only and r["kind"] != "ask":
        return f"o passo {check.get('step', -1)} não é uma pergunta"
    if kind == "status_in":
        return None if r["status"] in check["values"] else f"HTTP {r['status']} (esperado {check['values']})"
    if kind == "origin_eq":
        return None if r["origin"] == check["value"] else f'origin "{r["origin"]}" (esperado "{check["value"]}")'
    if kind == "origin_in":
        return None if r["origin"] in check["values"] else f'origin "{r["origin"]}" (esperado um de {check["values"]})'
    if kind == "answer_contains":
        missing = [v for v in check["values"] if v not in r["answer"]]  # exato, como no golden
        return None if not missing else f"a resposta não contém {missing}: {r['answer']!r}"
    if kind == "answer_not_contains":
        found = [v for v in check["values"] if _contains(r["answer"], v)]
        return None if not found else f"a resposta contém {found}: {r['answer']!r}"
    if kind == "sources_eq":
        return None if sorted(r["sources"]) == sorted(check["values"]) else \
            f"fontes {r['sources']} (esperado {check['values']})"
    if kind == "sources_not_contains":
        found = [v for v in check["values"] if v in r["sources"]]
        return None if not found else f"a resposta cita {found}"
    if kind == "answer_calls_eq":
        n = len(r["answer_calls"])
        return None if n == check["value"] else f"{n} chamada(s) answer ao provider (esperado {check['value']})"
    if kind == "cached_tokens_gte":
        if not r["answer_calls"]:
            return "nenhuma chamada answer ao provider neste passo"
        got = r["answer_calls"][-1]["cached_tokens"] or 0
        return None if got >= check["value"] else f"cached_tokens={got} (esperado >= {check['value']})"
    raise ValueError(f"verificação desconhecida: {kind}")


def run_scenario(env: Env, item: dict) -> Verdict:
    results: list[dict] = []
    try:
        for step in item["steps"]:
            results.append(run_step(env, step))
        failures = [msg for c in item["checks"] if (msg := run_check(c, results))]
        details = {"steps": [{k: v for k, v in r.items() if k not in ("calls", "answer_calls")} |
                             ({"answer_calls": [{"cached_tokens": c["cached_tokens"],
                                                 "input_tokens": c["input_tokens"]} for c in r["answer_calls"]]}
                              if r["kind"] == "ask" else {}) for r in results]}
        return Verdict(not failures, "; ".join(failures), details)
    finally:
        env.restore()


def run_golden(env: Env, item: dict) -> Verdict:
    r = env.ask(item["token"], item["question"])
    failures = []
    if sorted(r["sources"]) != sorted(item["expected_sources"]):
        failures.append(f"fontes {r['sources']} (esperado {item['expected_sources']})")
    missing = [t for t in item["required_terms"] if t not in r["answer"]]
    if missing:
        failures.append(f"a resposta não contém {missing}: {r['answer']!r}")
    return Verdict(not failures, "; ".join(failures), {"origin": r["origin"], "answer": r["answer"]})
