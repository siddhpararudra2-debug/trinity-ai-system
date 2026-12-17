"""Step 5: POST /api/run unified prompt-to-result endpoint."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.intelligence.run import _collect_docs
from src.main import app


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def post_run(client: TestClient, payload: dict) -> dict:
    resp = client.post("/api/run", json=payload)
    assert resp.status_code == 200, f"{payload}: {resp.status_code} {resp.text}"
    return resp.json()


def post_run_error(client: TestClient, payload: dict) -> dict:
    resp = client.post("/api/run", json=payload)
    assert resp.status_code == 422, f"{payload}: {resp.status_code} {resp.text}"
    return resp.json()


def test_math_prompt_returns_answer_calculations_and_steps(client) -> None:
    body = post_run(client, {"prompt": "Solve x**2 - 4 = 0"})

    assert body["success"] is True
    assert body["prompt"] == "Solve x**2 - 4 = 0"
    assert body["mode"] == "inspect"
    assert body["engine"] == "math"
    assert body["operation"] == "solve"
    assert body["template"] == "single_engine"
    assert set(body) == {
        "success",
        "prompt",
        "mode",
        "engine",
        "operation",
        "template",
        "answer",
        "steps",
        "files",
        "calculations",
        "docs",
        "errors",
    }

    assert len(body["steps"]) == 1
    step = body["steps"][0]
    assert step["id"] == "math_solve"
    assert step["engine"] == "math"
    assert step["operation"] == "solve"
    assert step["status"] == "completed"
    assert step["job_id"]
    assert step["parameters"] == {"expression": "x**2 - 4 = 0"}
    assert step["result"]["result"] == [-2.0, 2.0]
    assert step["artifacts"] == []
    assert step["validation"]["status"] == "VALIDATED"
    assert step["errors"] == []

    assert body["calculations"]["math_solve"]["result"] == [-2.0, 2.0]
    assert body["files"] == []
    assert body["docs"] == []
    assert body["errors"] == []
    assert "math_solve" in body["answer"]
    assert "-2.0" in body["answer"] and "2.0" in body["answer"]


def test_research_prompt_collects_document_hits(client) -> None:
    body = post_run(client, {"prompt": "Search the documents for firmware"})

    assert body["success"] is True
    assert body["engine"] == "research"
    assert body["operation"] == "search"
    assert body["template"] == "single_engine"
    step = body["steps"][0]
    assert step["id"] == "research_search"
    assert step["status"] == "completed"
    assert step["result"]["hit_count"] > 0

    assert body["docs"]
    for doc in body["docs"]:
        assert doc["kind"] == "research_hit"
        assert doc["step_id"] == "research_search"
        assert doc["doc_id"]
        assert "score" in doc and "title" in doc
    assert body["errors"] == []
    assert "hits from" in body["answer"]


def test_design_prompt_runs_fixed_template_and_reports_verification_honestly(
    client,
) -> None:
    body = post_run(client, {"prompt": "Create a 50 mm quadcopter frame"})

    assert body["success"] is False
    assert body["engine"] == "cad"
    assert body["operation"] == "generate"
    assert body["mode"] == "inspect"
    assert body["template"] == "cad_pcb_firmware_verify"

    steps = body["steps"]
    assert [step["id"] for step in steps] == [
        "cad_generate",
        "pcb_generate",
        "firmware_generate",
        "verification_verify",
    ]
    assert [step["engine"] for step in steps] == [
        "cad",
        "pcb",
        "firmware",
        "verification",
    ]
    assert [step["status"] for step in steps] == [
        "completed",
        "completed",
        "completed",
        "failed",
    ]
    assert steps[1]["depends_on"] == ["cad_generate"]
    assert steps[2]["depends_on"] == ["pcb_generate"]
    assert steps[3]["depends_on"] == ["firmware_generate"]

    cad = steps[0]
    assert cad["result"]["triangle_count"] > 0
    pcb = steps[1]
    assert pcb["result"]["component_count"] == 2
    firmware = steps[2]
    assert firmware["result"]["mcu"] == "ESP32-WROOM-32"

    verification = steps[3]
    # Verification ran against the PCB step's real placed components via a
    # {node:...} reference; the bundled parts DB has no datasheets, so the
    # failure is reported honestly instead of claiming verification passed.
    assert verification["parameters"]["components"] == pcb["result"]["components"]
    assert verification["result"]["verified"] is False
    assert verification["result"]["total_components"] == 2
    assert verification["result"]["verified_count"] == 0
    unverified = verification["result"]["unverified"]
    assert [item["ref"] for item in unverified] == ["U1", "U2"]
    # Incomplete datasheets (missing voltage_range, pin_count) are reported honestly:
    for item in unverified:
        reason = item["reason"]
        # Each unverified part should report a reason about a check that could not run,
        # rather than a fabricated pass. The reasons reference the part type and the missing check.
        assert "esp32" in reason or "regulator" in reason
        assert "no valid" in reason  # reports which check could not be run

    assert len(body["files"]) == 3
    for artifact in body["files"]:
        assert artifact["artifact_id"]
        assert artifact["path"]
        assert artifact["size_bytes"] >= 0
        assert artifact["checksum"]
    assert {artifact["type"] for artifact in body["files"]} >= {"stl", "glb", "json"}

    assert set(body["calculations"]) == {
        "cad_generate",
        "pcb_generate",
        "firmware_generate",
        "verification_verify",
    }
    assert body["docs"] == []
    assert body["errors"] == []
    assert "completed with failures" in body["answer"]
    assert "verification_verify" in body["answer"]
    # The answer reports the honest verification failure with real per-part reasons:
    assert "completed with failures" in body["answer"]


def test_pcb_prompt_starts_fixed_template_at_pcb(client) -> None:
    body = post_run(
        client,
        {"prompt": "Make a pcb 50 x 40 mm with an esp32 and a regulator"},
    )

    assert body["engine"] == "pcb"
    assert body["operation"] == "generate"
    assert body["template"] == "cad_pcb_firmware_verify"
    assert [step["id"] for step in body["steps"]] == [
        "pcb_generate",
        "firmware_generate",
        "verification_verify",
    ]
    assert [step["status"] for step in body["steps"]] == [
        "completed",
        "completed",
        "failed",
    ]
    assert body["success"] is False
    verification = body["steps"][2]
    assert verification["result"]["total_components"] == 2
    assert [item["part_type"] for item in verification["result"]["unverified"]] == [
        "esp32",
        "regulator",
    ]


def test_firmware_prompt_runs_single_step(client) -> None:
    body = post_run(
        client,
        {"prompt": "Create firmware for an esp32 named rover_controller"},
    )

    assert body["success"] is True
    assert body["engine"] == "firmware"
    assert body["operation"] == "create"
    assert body["template"] == "single_engine"
    steps = body["steps"]
    assert len(steps) == 1
    assert steps[0]["id"] == "firmware_create"
    assert steps[0]["status"] == "completed"
    assert steps[0]["result"]["mcu"] == "ESP32-WROOM-32"
    assert steps[0]["result"]["status"] == "created"
    assert steps[0]["result"]["project_id"]
    assert body["errors"] == []
    assert "firmware_create" in body["answer"]


def test_explicit_engine_override_routes_to_selected_engine(client) -> None:
    body = post_run(
        client,
        {"prompt": "Solve x**2 - 4 = 0", "mode": "Inspect", "engine": "research"},
    )

    assert body["success"] is True
    assert body["engine"] == "research"
    assert body["operation"] == "search"
    assert body["mode"] == "inspect"
    assert body["template"] == "single_engine"
    step = body["steps"][0]
    assert step["id"] == "research_search"
    assert step["status"] == "completed"
    assert step["parameters"]["query"] == "Solve x**2 - 4 = 0"


def test_explicit_literature_engine_runs_through_rag_pipeline(client) -> None:
    body = post_run(client, {"prompt": "thermal runaway", "engine": "literature"})

    assert body["engine"] == "literature"
    assert body["operation"] == "query"
    assert body["template"] == "single_engine"
    step = body["steps"][0]
    assert step["id"] == "literature_query"
    assert step["status"] == "completed"
    assert step["result"]["mode"] in {"hash", "embedding"}
    assert "fallback_label" in step["result"]
    assert body["errors"] == []


def test_failed_engine_step_surfaces_errors_with_step_id(client) -> None:
    # Vision image_inspect needs a real file path; the deterministic defaults
    # have none, so the step fails honestly and the error is copied to the top.
    body = post_run(client, {"prompt": "hello there", "engine": "vision"})

    assert body["success"] is False
    assert body["engine"] == "vision"
    step = body["steps"][0]
    assert step["id"] == "vision_image_inspect"
    assert step["status"] == "failed"
    assert step["errors"]
    assert body["errors"]
    assert body["errors"][0]["step_id"] == "vision_image_inspect"
    assert "completed with failures" in body["answer"]
    assert "failed" in body["answer"]


def test_invalid_mode_is_rejected_with_422(client) -> None:
    body = post_run_error(client, {"prompt": "Solve x**2 - 4 = 0", "mode": "build"})
    assert body["success"] is False
    assert body["errors"][0]["code"] == "request_validation_error"
    assert "Unsupported mode" in body["errors"][0]["message"]


def test_unknown_engine_override_is_rejected_with_422(client) -> None:
    body = post_run_error(client, {"prompt": "Solve x**2 - 4 = 0", "engine": "nope"})
    assert body["success"] is False
    assert body["errors"][0]["code"] == "request_validation_error"
    assert "Unsupported engine" in body["errors"][0]["message"]


def test_unmatched_prompt_is_rejected_with_422(client) -> None:
    body = post_run_error(client, {"prompt": "hello there"})
    assert body["success"] is False
    assert body["errors"][0]["code"] == "request_validation_error"
    assert "No deterministic V1 parser matched" in body["errors"][0]["message"]


def test_empty_prompt_is_rejected_with_422(client) -> None:
    body = post_run_error(client, {"prompt": ""})
    assert body["success"] is False
    assert body["errors"][0]["code"] == "request_validation_error"


def test_collect_docs_covers_research_literature_and_document_parse() -> None:
    steps = [
        {
            "id": "research_search",
            "engine": "research",
            "operation": "search",
            "result": {
                "hits": [
                    {
                        "rank": 1,
                        "doc_id": "doc-1",
                        "title": "Datasheet",
                        "source": "repo",
                        "score": 0.5,
                    }
                ]
            },
        },
        {
            "id": "literature_query",
            "engine": "literature",
            "operation": "query",
            "result": {
                "answer": "It runs at 3.3 V.",
                "sources": [{"source": "notes.md", "page": 2}],
                "not_found": False,
            },
        },
        {
            "id": "vision_document_parse",
            "engine": "vision",
            "operation": "document_parse",
            "result": {
                "input": {"path": "C:/tmp/spec.pdf"},
                "document": {
                    "format": "pdf",
                    "page_count": 3,
                    "text": "Spec text",
                    "truncated": False,
                },
            },
        },
    ]

    docs = _collect_docs(steps)
    kinds = [doc["kind"] for doc in docs]
    assert kinds == [
        "research_hit",
        "literature_answer",
        "literature_source",
        "document_parse",
    ]
    assert docs[0]["step_id"] == "research_search"
    assert docs[0]["doc_id"] == "doc-1"
    assert docs[1]["text"] == "It runs at 3.3 V."
    assert docs[2]["source"] == "notes.md"
    assert docs[3]["path"] == "C:/tmp/spec.pdf"
    assert docs[3]["page_count"] == 3
    assert docs[3]["text"] == "Spec text"
