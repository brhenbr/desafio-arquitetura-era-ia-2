"""Base de conhecimento de cada empresa: documentos publicados pelo RH, chunking e indexação.

O índice (`chunks`) é ESTADO DERIVADO dos documentos: precisa acompanhar inclusive o que foi removido
(INC-03). `reindex` é idempotente: rodá-lo de novo sem mudança na base não altera nada.
"""

import hashlib
import logging
from pathlib import Path

from . import config, db, llm, safety

log = logging.getLogger("assistant.knowledge")


def content_hash(title: str, content: str) -> str:
    """Identifica o que foi indexado. Inclui a versão das regras de segurança: mudar as regras reindexa."""
    return hashlib.sha256(f"{safety.VERSION}\n{title}\n{content}".encode()).hexdigest()


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Separa o front matter (só o campo title é lido) do corpo do documento."""
    title = fallback_title
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def chunk(title: str, content: str) -> list[str]:
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in content.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif not line.startswith("# "):
            sections[-1][1].append(line)

    chunks = []
    for section, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        header = f"# {title} | {section}" if section else f"# {title}"
        current = ""
        for paragraph in body.split("\n\n"):
            if current and len(current) + len(paragraph) > config.CHUNK_MAX_CHARS:
                chunks.append(f"{header}\n{current.strip()}")
                current = ""
            current += paragraph + "\n\n"
        if current.strip():
            chunks.append(f"{header}\n{current.strip()}")
    return chunks


def upsert_document(tenant_id: str, doc_id: str, title: str, content: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO documents (tenant_id, doc_id, title, content, content_hash) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, doc_id) DO UPDATE SET title = EXCLUDED.title, content = EXCLUDED.content, "
            "content_hash = EXCLUDED.content_hash, updated_at = NOW()",
            (tenant_id, doc_id, title, content, content_hash(title, content)),
        )


def delete_document(tenant_id: str, doc_id: str) -> bool:
    with db.connect() as conn:
        deleted = conn.execute("DELETE FROM documents WHERE tenant_id = %s AND doc_id = %s",
                               (tenant_id, doc_id)).rowcount
    return deleted > 0


def list_documents(tenant_id: str) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT doc_id, title, updated_at FROM documents WHERE tenant_id = %s ORDER BY doc_id",
                            (tenant_id,)).fetchall()
    return [{"doc_id": r[0], "title": r[1], "updated_at": r[2].isoformat()} for r in rows]


def reindex(tenant_id: str) -> dict:
    """Faz o índice da empresa espelhar os documentos: indexa o novo ou alterado, pula o inalterado e
    REMOVE do índice o que deixou de existir. Nunca deixa trecho velho de um documento para trás."""
    with db.connect() as conn:
        documents = conn.execute("SELECT doc_id, title, content FROM documents WHERE tenant_id = %s",
                                 (tenant_id,)).fetchall()
        indexed = {r[0]: r[1] for r in conn.execute(
            "SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", (tenant_id,)).fetchall()}

    summary = {"indexed": [], "unchanged": [], "removed": []}

    existing = {doc_id for doc_id, _, _ in documents}
    orphans = sorted(set(indexed) - existing)
    if orphans:
        with db.connect() as conn:
            conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = ANY(%s)", (tenant_id, orphans))
        summary["removed"] = orphans

    for doc_id, title, content in documents:
        doc_hash = content_hash(title, content)
        if indexed.get(doc_id) == doc_hash:
            summary["unchanged"].append(doc_id)
            continue
        # O que vai para o índice (e para o modelo) é o texto já sanitizado; o documento original fica intacto.
        safe_title = safety.sanitize(title).strip() or doc_id
        pieces = chunk(safe_title, safety.sanitize(content))
        vectors = llm.embed(pieces) if pieces else []
        with db.connect() as conn, conn.transaction():  # troca atômica: ninguém lê um documento pela metade
            conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
            for ordinal, (text, vector) in enumerate(zip(pieces, vectors)):
                conn.execute(
                    "INSERT INTO chunks (tenant_id, doc_id, doc_hash, ordinal, title, content, embedding) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s::vector)",
                    (tenant_id, doc_id, doc_hash, ordinal, safe_title, text, db.vector_literal(vector)),
                )
        summary["indexed"].append(doc_id)
    log.info("reindex tenant=%s indexed=%s unchanged=%s removed=%s", tenant_id, summary["indexed"],
             summary["unchanged"], summary["removed"])
    return summary


def changed(summary: dict) -> bool:
    return bool(summary["indexed"] or summary["removed"])


def seed() -> None:
    """Carrega a base inicial quando o banco está vazio e garante que o índice espelha os documentos."""
    with db.connect() as conn:
        empty = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    if empty:
        base = Path(config.KNOWLEDGE_BASE_DIR)
        for tenant_dir in sorted(p for p in base.iterdir() if p.is_dir()):
            for path in sorted(tenant_dir.glob("*.md")):
                title, body = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
                upsert_document(tenant_dir.name, path.stem, title, body)
    with db.connect() as conn:
        tenants = [r[0] for r in conn.execute("SELECT DISTINCT tenant_id FROM documents ORDER BY 1").fetchall()]
    for tenant_id in tenants:  # idempotente: sem mudança na base, não faz nada
        reindex(tenant_id)
