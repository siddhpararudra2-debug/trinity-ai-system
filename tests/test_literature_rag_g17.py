"""G17: literature RAG ingest + query API over RagPipeline."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.main import app

DOCS = [
    {
        "id": "thermal-paper",
        "text": "Lithium battery thermal runaway begins when cell temperature exceeds safe venting limits; cooling and separation prevent propagation.",
        "source": "thermal_runaway.pdf",
        "page": 3,
    },
    {
        "id": "pcb-paper",
        "text": "Printed circuit board mounting holes, trace clearance, copper layers, and footprint courtyards affect layout routing.",
        "source": "pcb_layout.pdf",
        "page": 12,
    },
    {
        "id": "firmware-paper",
        "text": "Embedded firmware pin mappings, peripheral initialization, UART, SPI, and I2C require checking board nets before compiling.",
        "source": "firmware.pdf",
        "page": 7,
    },
]


def test_ingest_three_documents_and_targeted_query_returns_right_one(monkeypatch) -> None:
    from src.rag import RagPipeline

    pipeline = RagPipeline()
    monkeypatch.setattr("src.rag.literature._shared_pipeline", pipeline)
    with TestClient(app) as client:
        ingest = client.post("/api/rag/ingest", json={"documents": DOCS})
        assert ingest.status_code == 200, ingest.text
        body = ingest.json()
        assert body["ingested"] == 3
        assert body["document_count"] == 3
        assert body["mode"] in ("hash", "embedding", "keyword")
        assert body["fallback"] == (body["mode"] != "embedding")

        query = client.post(
            "/api/rag/query",
            json={"query": "What causes lithium battery thermal runaway?", "k": 1},
        )
        assert query.status_code == 200, query.text
        result = query.json()
        assert result["mode"] in ("hash", "embedding", "keyword")
        assert result["fallback"] == (result["mode"] != "embedding")
        if result["mode"] == "hash":
            assert "hash" in result["fallback_label"].lower()
        # The targeted document must win, not merely any document.
        assert result["answer"] != "not found", result
        assert result["sources"][0]["source"] == "thermal_runaway.pdf"
        assert result["answer"].startswith("Lithium battery thermal runaway"), result


def test_rag_extra_is_documented() -> None:
    from pathlib import Path

    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    docs = Path("LLM_INTEGRATION.md").read_text(encoding="utf-8")
    rag_docs = Path("docs").glob("*.md")
    readme = Path("README.md").read_text(encoding="utf-8")
    assert '"sentence-transformers>=2.2"' in pyproject
    assert '"fastembed>=1.7"' in pyproject
    assert "rag = [" in pyproject
    # Requirement says document [rag]; check repo-owned docs broadly.
    combined = docs + readme + "\n".join(p.read_text(encoding="utf-8") for p in rag_docs)
    assert "[rag]" in combined
