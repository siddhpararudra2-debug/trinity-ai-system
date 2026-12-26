"""Shared literature RAG ingestion and query helpers backed by RagPipeline."""

from __future__ import annotations

from typing import Any

from src.core.errors import RequestValidationError
from src.rag import RagPipeline

_shared_pipeline = RagPipeline()


def get_literature_pipeline() -> RagPipeline:
    """Return the shared process-wide RagPipeline instance."""
    return _shared_pipeline


def _rag_mode_label(mode: str, fallback: bool) -> str:
    if mode == "hash":
        return "hash fallback"
    if fallback:
        return f"{mode} fallback"
    return mode


def literature_ingest(
    body: dict[str, Any], *, pipeline: RagPipeline | None = None
) -> dict[str, Any]:
    """Ingest documents into RagPipeline; label embedding vs fallback mode."""
    rag = _shared_pipeline if pipeline is None else pipeline
    raw_documents = body.get("documents", body.get("docs", body.get("chunks")))
    if not isinstance(raw_documents, list) or not raw_documents:
        raise RequestValidationError("documents must be a non-empty list")
    documents: list[dict[str, Any]] = []
    for index, document in enumerate(raw_documents):
        if not isinstance(document, dict):
            raise RequestValidationError(f"documents[{index}] must be an object")
        doc_id = str(document.get("id") or document.get("doc_id") or "").strip()
        text = str(
            document.get("text")
            or document.get("content")
            or document.get("passage")
            or ""
        ).strip()
        if not doc_id:
            raise RequestValidationError(f"documents[{index}].id is required")
        if not text:
            raise RequestValidationError(f"documents[{index}].text is required")
        documents.append(
            {
                **document,
                "id": doc_id,
                "text": text,
                "source": document.get("source", document.get("title", "unknown")),
                "page": document.get("page", document.get("page_number", "?")),
            }
        )

    rag.ingest(documents)
    mode = rag.mode
    fallback = mode != "embedding"
    return {
        "ingested": len(documents),
        "document_count": len(rag._documents),
        "mode": mode,
        "fallback": fallback,
        "fallback_label": _rag_mode_label(mode, fallback),
        "hash_fallback": mode == "hash",
    }


def literature_query(
    body: dict[str, Any], *, pipeline: RagPipeline | None = None
) -> dict[str, Any]:
    """Query RagPipeline; responses always state embedding/fallback mode."""
    rag = _shared_pipeline if pipeline is None else pipeline
    query = str(
        body.get("query") or body.get("question") or body.get("text") or ""
    ).strip()
    if not query:
        raise RequestValidationError("query is required")
    try:
        k = int(body.get("k", body.get("top_k", 5)))
    except (TypeError, ValueError) as exc:
        raise RequestValidationError("k must be a positive integer") from exc
    if k < 1:
        raise RequestValidationError("k must be a positive integer")

    answer = rag.answer(query, k=k)
    mode = str(answer.get("mode", rag.mode))
    fallback = bool(answer.get("fallback", mode != "embedding"))
    return {
        **answer,
        "mode": mode,
        "fallback": fallback,
        "fallback_label": _rag_mode_label(mode, fallback),
        "hash_fallback": mode == "hash",
    }
