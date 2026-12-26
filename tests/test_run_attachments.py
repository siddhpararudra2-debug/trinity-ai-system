"""Attachment intake through POST /api/run.

Uploaded artifacts are stored before /api/run sees them. These tests pin what
the run actually does per attachment id: text/markdown ingestion into the
shared RagPipeline, conditional PDF parsing, vision inspection with honest
native-only capability refusals, and "not parsed" for everything else.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.core.config import settings
from src.engines import registry as registry_module
from src.engines.cad.primitives import box, write_binary_stl
from src.engines.cad.step import kernel_available, write_step
from src.engines.vision.engine import VisionEngine
from src.main import app
from src.rag import RagPipeline
from tests.pnggen import png_bytes

FIXTURES = Path(__file__).parent / "gerber-fixtures" / "out"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("TRINITY_NATIVE_EXEC", raising=False)
    monkeypatch.setattr("src.rag.literature._shared_pipeline", RagPipeline())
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


def _cad_bytes(suffix: str, tmp_path: Path) -> bytes:
    mesh = box((0.0, 0.0, 0.0), (10.0, 20.0, 30.0))
    path = tmp_path / f"run_box.{suffix}"
    if suffix in ("step", "stp"):
        write_step(mesh, path)
    else:
        write_binary_stl(mesh, str(path))
    return path.read_bytes()


def _kicad_bytes() -> bytes:
    return b"""(kicad_pcb (version 20240108) (generator pcbnew)
  (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (44 "Edge.Cuts" user))
  (net 1 "GND")
  (net 2 "VCC")
  (footprint "Package_SO:ESP32" (layer "F.Cu")
    (at 20 15)
    (property "Reference" "U1")
    (property "Value" "ESP32")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 2 "VCC"))
  )
  (footprint "Package_TO_SOT:TO-220" (layer "F.Cu")
    (at 10 10)
    (property "Reference" "U2")
    (property "Value" "7805")
    (pad "1" thru_hole circle (at 0 0) (size 1 1) (drill 0.8) (layers "*.Cu") (net 1 "GND"))
  )
  (gr_rect (start 0 0) (end 50 40) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))
)
"""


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
    payload = b"IGES placeholder"
    upload = _upload(client, "bracket.iges", payload, "application/octet-stream")
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is True
    assert run["errors"] == []
    assert attachment_id in run["answer"]
    assert "not parsed" in run["answer"]
    assert "no parser for '.iges' attachments" in run["answer"]
    assert "stored only" in run["answer"]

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


def test_cad_step_attachment_parses_and_reports_facts(client, tmp_path):
    if not kernel_available():
        pytest.skip("needs OpenCascade")
    upload = _upload(client, "bracket.step", _cad_bytes("step", tmp_path), "application/step")
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is True
    assert any("parsed by cad/parse" in line for line in run["answer"].splitlines())
    assert "STEP 10 x 20 x 30 mm" in run["answer"]
    assert "bounding box (-5, -10, -15) to (5, 10, 15) mm" in run["answer"]
    assert "1 solid(s), 1 shell(s), 12 faces" in run["answer"]
    assert "CAD_KERNEL_UNAVAILABLE" not in run["answer"]


def test_cad_stl_attachment_parses_and_reports_facts(client, tmp_path):
    if not kernel_available():
        pytest.skip("needs OpenCascade")
    upload = _upload(client, "bracket.stl", _cad_bytes("stl", tmp_path), "model/stl")
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is True
    assert "parsed by cad/parse" in run["answer"]
    assert "STL 10 x 20 x 30 mm" in run["answer"]
    assert "12 faces" in run["answer"]
    assert "12 triangles" in run["answer"]


def test_corrupt_cad_attachment_reports_clear_error(client):
    if not kernel_available():
        pytest.skip("needs OpenCascade")
    upload = _upload(client, "broken.step", b"this is not a STEP file", "application/step")
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is False
    assert f"{attachment_id}: not parsed" in run["answer"]
    assert "Failed to read STEP file" in run["answer"]
    assert any(
        error.get("code") == "request_validation_error"
        and error.get("engine") == "cad"
        and error.get("operation") == "parse"
        and error.get("artifact_id") == attachment_id
        for error in run["errors"]
    )


def test_cad_attachment_without_kernel_reports_honest_reason(client, monkeypatch):
    monkeypatch.setattr(
        "src.engines.cad.step.kernel_info",
        lambda: {"available": False, "reason": "CAD_KERNEL_UNAVAILABLE: probe missing"},
    )
    upload = _upload(client, "bracket.step", b"solid bytes", "application/step")
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is False
    assert "needs CAD kernel" in run["answer"]
    assert "CAD_KERNEL_UNAVAILABLE" in run["answer"]
    assert "not parsed" in run["answer"]
    assert any(
        error.get("code") == "capability_unavailable"
        and error.get("artifact_id") == attachment_id
        for error in run["errors"]
    )


def test_kicad_pcb_attachment_parses_and_reports_board_facts(client, monkeypatch):
    monkeypatch.delenv("TRINITY_NATIVE_EXEC", raising=False)
    upload = _upload(
        client,
        "board.kicad_pcb",
        _kicad_bytes(),
        "application/octet-stream",
    )
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is True
    assert "parsed by pcb/parse" in run["answer"]
    assert "KiCad PCB 50 x 40 mm" in run["answer"]
    assert "2 components" in run["answer"]
    assert "U1=ESP32" in run["answer"]
    assert "U2=7805" in run["answer"]
    assert "nets:" in run["answer"]


def test_corrupt_kicad_pcb_attachment_reports_clear_error(client):
    upload = _upload(
        client,
        "broken.kicad_pcb",
        b"(kicad_pcb (general",
        "application/octet-stream",
    )
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is False
    assert "not parsed" in run["answer"]
    assert "Failed to parse KiCad PCB" in run["answer"]
    assert any(
        error.get("code") == "request_validation_error"
        and error.get("engine") == "pcb"
        and error.get("operation") == "parse"
        and error.get("artifact_id") == attachment_id
        for error in run["errors"]
    )


def test_gerber_and_drill_attachments_report_layers_and_outline(client, monkeypatch):
    monkeypatch.delenv("TRINITY_NATIVE_EXEC", raising=False)
    dir_path = FIXTURES / "a_2layer"
    ids: list[str] = []
    for ext in ("gtl", "gbl", "gts", "gbs", "gto", "gko"):
        src = next(dir_path.glob(f"*.{ext}"))
        upload = _upload(client, src.name, src.read_bytes(), "application/octet-stream")
        ids.append(upload["artifact_id"])
    drl = next((FIXTURES / "b_drills").glob("*.drl"))
    ids.append(_upload(client, drl.name, drl.read_bytes(), "application/octet-stream")["artifact_id"])

    run = _run(client, ids)

    assert run["success"] is True
    assert "Gerber F.Cu" in run["answer"]
    assert "Gerber B.Cu" in run["answer"]
    assert "Gerber F.Mask" in run["answer"]
    assert "Gerber B.Mask" in run["answer"]
    assert "Gerber F.SilkS" in run["answer"]
    assert "Gerber Edge.Cuts" in run["answer"]
    assert "Excellon drill 6 holes" in run["answer"]
    assert "Gerber/drill set: layers F.Cu, B.Cu, F.Mask, B.Mask, F.SilkS, Edge.Cuts, drill" in run["answer"]
    assert "Edge.Cuts outline 40 x 30 mm" in run["answer"]


def test_corrupt_gerber_attachment_reports_clear_error(client):
    upload = _upload(
        client,
        "bad.gtl",
        b"G04 missing format*\nX0Y0D02*\nM02*\n",
        "application/octet-stream",
    )
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is False
    assert "not parsed" in run["answer"]
    assert "Failed to parse Gerber file" in run["answer"]
    assert "missing %FS" in run["answer"]


def test_corrupt_drill_attachment_reports_clear_error(client):
    upload = _upload(client, "bad.drl", b"M48\nX100Y200\nM30\n", "application/octet-stream")
    attachment_id = upload["artifact_id"]

    run = _run(client, [attachment_id])

    assert run["success"] is False
    assert "not parsed" in run["answer"]
    assert "Failed to parse Excellon drill file" in run["answer"]
    assert "METRIC/INCH" in run["answer"]


def test_kicad_attachment_used_as_starting_design_routes_to_pcb_generate(client, monkeypatch):
    monkeypatch.delenv("TRINITY_NATIVE_EXEC", raising=False)
    upload = _upload(
        client,
        "board.kicad_pcb",
        _kicad_bytes(),
        "application/octet-stream",
    )
    attachment_id = upload["artifact_id"]

    response = client.post(
        "/api/run",
        json={
            "prompt": "use the attached board file to build this pcb",
            "attachment_ids": [attachment_id],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["engine"] == "pcb"
    assert body["operation"] == "generate"
    assert body["template"] == "cad_pcb_firmware_verify"
    assert [step["engine"] for step in body["steps"]] == ["pcb", "verification"]
    assert body["steps"][0]["parameters"]["width_mm"] == pytest.approx(50.0)
    assert body["steps"][0]["parameters"]["height_mm"] == pytest.approx(40.0)
    refs = [c.get("ref") for c in body["steps"][0]["parameters"].get("components") or []]
    assert refs == ["U1", "U2"]
    assert body["steps"][0]["result"]["component_count"] == 2
    # Verification runs on the generated components (datasheet-backed when matched).
    assert body["steps"][1]["engine"] == "verification"
    assert "verified_count" in body["steps"][1]["result"]
    assert "parsed by pcb/parse" in body["answer"]


def test_cad_attachment_used_as_starting_design_routes_to_cad_parse(client, monkeypatch, tmp_path):
    if not kernel_available():
        pytest.skip("needs OpenCascade")
    monkeypatch.delenv("TRINITY_NATIVE_EXEC", raising=False)
    upload = _upload(client, "bracket.step", _cad_bytes("step", tmp_path), "application/step")
    attachment_id = upload["artifact_id"]

    response = client.post(
        "/api/run",
        json={
            "prompt": "use the attached file for this design",
            "attachment_ids": [attachment_id],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["engine"] == "cad"
    assert body["operation"] == "parse"
    assert body["template"] == "single_engine"
    assert [step["engine"] for step in body["steps"]] == ["cad"]
    assert body["steps"][0]["result"]["size_mm"]["x"] == pytest.approx(10.0)
    assert "parsed by cad/parse" in body["answer"]


def test_gerber_only_attachment_used_as_starting_design_routes_to_pcb_parse(client, monkeypatch):
    monkeypatch.delenv("TRINITY_NATIVE_EXEC", raising=False)
    src = next((FIXTURES / "a_2layer").glob("*.gko"))
    upload = _upload(client, src.name, src.read_bytes(), "application/octet-stream")
    attachment_id = upload["artifact_id"]

    response = client.post(
        "/api/run",
        json={
            "prompt": "use the attached gerber outline file",
            "attachment_ids": [attachment_id],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["engine"] == "pcb"
    assert body["operation"] == "parse"
    assert body["template"] == "single_engine"
    assert [step["engine"] for step in body["steps"]] == ["pcb"]
    assert body["steps"][0]["result"]["layer"] == "Edge.Cuts"
    assert "Gerber/drill set" in body["answer"]


def test_attachment_and_literature_calls_record_tracked_job_rows(
    client, monkeypatch
):
    from src.jobs.manager import job_manager

    txt_aid = _upload(client, "spec.txt", b"Board uses 24V rail.", "text/plain")["artifact_id"]
    pcb_aid = _upload(client, "board.kicad_pcb", _kicad_bytes(), "application/octet-stream")["artifact_id"]
    pdf_aid = _upload(client, "spec.pdf", b"%PDF-1.4\n%fake\n", "application/pdf")["artifact_id"]

    res_ok = _run(client, [txt_aid, pcb_aid])
    assert res_ok["success"] is True

    res_pdf = _run(client, [pdf_aid])
    assert res_pdf["success"] is False

    recent = {(job.engine, job.operation) for job in job_manager.list_recent(limit=20)}
    assert ("literature", "ingest") in recent
    assert ("pcb", "parse") in recent
    assert ("vision", "document_parse") in recent

    # Registry-selected engine is respected when it advertises the parse op.
    called: list[str] = []

    class CustomPcbEngine(type(registry_module.registry.get("pcb"))):
        def execute(self, operation: str, parameters: dict):
            called.append(operation)
            return super().execute(operation, parameters)

    monkeypatch.setattr(
        registry_module.registry,
        "_engines",
        {**registry_module.registry._engines, "pcb": CustomPcbEngine()},
    )
    _run(client, [pcb_aid])
    assert called == ["parse"]
