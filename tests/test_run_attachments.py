"""Attachment intake through POST /api/run.

Uploaded artifacts are stored before /api/run sees them. These tests pin what
the run actually does per attachment id: text/markdown ingestion into the
shared RagPipeline, conditional PDF parsing, vision inspection with honest
native-only capability refusals, and "not parsed" for everything else.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from src.core.config import settings
from src.engines import registry as registry_module
from src.engines.vision.engine import VisionEngine
from src.main import app
from src.rag import RagPipeline
from tests.pnggen import png_bytes


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("TRINITY_NATIVE_EXEC", raising=False)
    monkeypatch.setattr("src.api.routes._literature_rag", RagPipeline())
    with TestClient(app) as test_client:
        # The no-native lazy resolution must give the Python vision fallback.
        monkeypatch.setattr(
            registry_module.registry,
            "_engines",
            {
                **registry_module.registry._engines,
                "vision": VisionEngine(),
            },
        )
        yield test_client


def _upload(client: TestClient, filename: str, data: bytes, content_type: str) -> dict:
    response = client.post(
        "/api/uploads/attachments",
        files={"file": (filename, data, content_type)},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _run(client: TestClient, attachment_ids: list[str] | None = None) -> dict:
    payload: dict = {"prompt": "Solve x**2 - 4 = 0"}
    if attachment_ids is not None:
        payload["attachment_ids"] = attachment_ids
    response = client.post("/api/run", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("extension", ["txt", "md"])
def test_text_attachment_is_ingested_and_query_finds_it(client, extension):
    unique = uuid.uuid4().hex[:10]
    content = (
        f"The zirconium flange torque specification {unique} is "
        "42 newton meters for the sealed assembly."
    )
    upload = _upload(
        client,
        f"notes.{extension}",
        content.encode("utf-8"),
        "text/markdown" if extension == "md" else "text/plain",
    )
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is True
    assert run["errors"] == []
    assert attachment_id in run["answer"]
    assert "parsed by literature/ingest" in run["answer"]

    query = client.post(
        "/api/rag/query",
        json={"query": f"zirconium flange torque specification {unique}", "k": 1},
    )
    assert query.status_code == 200, query.text
    result = query.json()
    assert result["not_found"] is False, result
    assert unique in result["answer"]
    assert result["sources"][0]["source"] == f"upload.{extension}"


def test_unsupported_attachment_stays_stored_and_reports_not_parsed(client):
    payload = b"solid component\nendsolid component\n"
    upload = _upload(client, "bracket.step", payload, "application/octet-stream")
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is True
    assert run["errors"] == []
    assert attachment_id in run["answer"]
    assert "not parsed" in run["answer"]
    assert ".step" in run["answer"]

    stored = client.get(f"/api/artifacts/{attachment_id}")
    assert stored.status_code == 200
    assert stored.content == payload


def test_oversize_text_attachment_is_still_rejected(client):
    oversized = b"x" * (settings.max_upload_bytes + 1024)
    response = client.post(
        "/api/uploads/attachments",
        files={"file": ("huge.txt", oversized, "text/plain")},
    )
    assert response.status_code == 422
    assert "limit" in response.json()["errors"][0]["message"].lower()


def test_pdf_without_extractor_dependency_reports_not_parsed(client, monkeypatch):
    from src.engines.vision import engine as vision_engine

    monkeypatch.setattr(vision_engine, "PdfReader", None)
    upload = _upload(
        client,
        "report.pdf",
        b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n",
        "application/pdf",
    )
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is False
    assert "not parsed" in run["answer"]
    assert "pypdf" in run["answer"]
    assert any(
        error["code"] == "capability_unavailable"
        and error.get("operation") == "document_parse"
        and error.get("artifact_id") == attachment_id
        for error in run["errors"]
    )


def test_image_runs_inspect_and_reports_native_only_stats_unavailable(client):
    pytest.importorskip("PIL")
    upload = _upload(client, "board.png", png_bytes(), "image/png")
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is False
    assert attachment_id in run["answer"]
    assert "parsed by vision/image_inspect" in run["answer"]
    assert "vision/image_stats" in run["answer"]
    assert "unavailable" in run["answer"]
    assert "needs native engine" in run["answer"]
    assert any(
        error["code"] == "capability_unavailable"
        and error.get("engine") == "vision"
        and error.get("operation") == "image_stats"
        and error.get("artifact_id") == attachment_id
        for error in run["errors"]
    )


def test_native_only_vision_op_without_native_returns_capability_error(client):
    upload = _upload(client, "board.jpg", b"not-really-a-jpeg", "image/jpeg")
    attachment_id = upload["artifact_id"]

    response = client.post(
        "/api/engines/vision",
        json={
            "operation": "image_stats",
            "parameters": {"artifact_id": attachment_id},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is False
    assert body["errors"][0]["code"] == "capability_unavailable"
