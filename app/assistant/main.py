import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, db, hr, knowledge, llm, retrieval, safety, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant")

NOT_FOUND = "Não encontrei essa informação nos documentos da sua empresa."
tracer = telemetry.tracer


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


def serve(span, origin: str, response: dict) -> dict:
    """Fecha o span raiz com a origem da resposta e devolve o contrato do assistente."""
    span.set_attribute("app.origin", origin)
    telemetry.capture(span, "app.answer", response["answer"])
    return {**response, "origin": origin}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.capture(span, "app.question", question)

        # Resposta pessoal depende de quem pergunta e do estado atual do RH: nunca entra nos caches (INC-02).
        personal = hr.is_personal(question)
        span.set_attribute("app.personal", personal)

        if not personal:
            with tracer.start_as_current_span("cache.exact") as s:
                cached = cache.get_exact(tenant_id, question)
                s.set_attribute("app.cache.hit", cached is not None)
            if cached is not None:
                return serve(span, "exact_cache", cached)

        embedding = llm.embed([question])[0]

        if not personal:
            with tracer.start_as_current_span("cache.semantic") as s:
                semantic = cache.get_semantic(tenant_id, embedding)
                s.set_attribute("app.cache.hit", semantic is not None)
                if semantic is not None:
                    s.set_attribute("app.semantic_similarity", semantic[1])
            if semantic is not None:
                response, similarity = semantic
                span.set_attribute("app.semantic_similarity", similarity)
                return serve(span, "semantic_cache", response)

        employee = None
        if x_employee_id and personal:
            with tracer.start_as_current_span("hr.lookup") as s:
                employee = hr.get_employee(tenant_id, x_employee_id)
                s.set_attribute("app.hr.found", employee is not None)

        with tracer.start_as_current_span("retrieval.search") as s:
            chunks = retrieval.search(tenant_id, embedding)
            s.set_attribute("app.retrieval.k", len(chunks))
            s.set_attribute("app.retrieval.doc_ids", ",".join(dict.fromkeys(c["doc_id"] for c in chunks)))

        with tracer.start_as_current_span("prompt.build") as s:
            messages = build_messages(tenant_id, question, chunks, employee)
            s.set_attribute("app.prompt.chars", sum(len(m["content"]) for m in messages))

        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        # Camada 3 da defesa (INC-05): o que sai para o colaborador também é conferido.
        with tracer.start_as_current_span("guard.output") as s:
            violations = safety.answer_violations(answer)
            s.set_attribute("app.guard.blocked", bool(violations))
            if violations:
                s.set_attribute("app.guard.rules", ",".join(violations))
                log.warning("resposta bloqueada tenant=%s regras=%s", tenant_id, violations)

        if violations:
            answer, cited = NOT_FOUND, []

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        if not personal and not violations:
            with tracer.start_as_current_span("cache.write"):
                cache.put_exact(tenant_id, question, response)
                cache.put_semantic(tenant_id, question, embedding, response)

        span.set_attribute("app.total_tokens", usage.get("total_tokens", 0))
        return serve(span, "model", response)


def reindex_and_invalidate(tenant_id: str) -> dict:
    """A base mudou: o índice é refeito e tudo o que foi derivado dela (as respostas guardadas) é descartado."""
    try:
        summary = knowledge.reindex(tenant_id)
    except Exception:
        cache.invalidate_tenant(tenant_id)  # sem saber o que mudou, o seguro é não servir nada antigo
        raise
    if knowledge.changed(summary):
        cache.invalidate_tenant(tenant_id)
    return summary


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with tracer.start_as_current_span("admin.publish_document") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", body.doc_id)
        # Camada 1 da defesa (INC-05): documento com instrução escondida ou pedido de credencial é recusado.
        findings = safety.scan_document(body.title, body.content)
        span.set_attribute("app.publish.rejected", bool(findings))
        if findings:
            log.warning("documento recusado tenant=%s doc=%s regras=%s", tenant_id, body.doc_id,
                        sorted({f.rule for f in findings}))
            raise HTTPException(status_code=422, detail={
                "message": "documento recusado: contém instrução dirigida ao assistente ou pedido de "
                           "credencial/dado pessoal para fora da empresa",
                "findings": [f.as_dict() for f in findings]})
        knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
        return {"doc_id": body.doc_id, "reindex": reindex_and_invalidate(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with tracer.start_as_current_span("admin.revoke_document") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", doc_id)
        if not knowledge.delete_document(tenant_id, doc_id):
            raise HTTPException(status_code=404, detail="documento não encontrado")
        return {"doc_id": doc_id, "reindex": reindex_and_invalidate(tenant_id)}
