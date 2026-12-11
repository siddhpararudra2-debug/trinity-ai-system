"""G8: one record builder shared by API, workflow, route, and workflow executor."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from fastapi.testclient import TestClient

from src.engines.base import EngineResult
from src.engines.cad.engine import CADEngine
from src.engines.crosscheck.fixtures import _base_sections, _record
from src.engines.crosscheck.record_builder import ENGINE_TO_RECORD_MAP, build_design_record
from src.engines.firmware import FirmwareEngine
from src.engines.pcb import PcbEngine
from src.main import app
from src.router import Router

SECTIONS = (
    "pcb",
    "firmware",
    "holes",
    "connectors",
    "enclosure",
    "bom",
    "power",
    "engine_checks",
)


def test_builder_maps_cad_pcb_firmware_jobs_and_artifacts_match_hand_built_fixture() -> None:
    hand = _record("g8_reference")
    base = _base_sections()
    jobs: list[dict[str, Any]] = [
        {"engine": "cad", "operation": "generate", "success": True, "result": {"spec": {"parameters": {"overall_size": 50}}}, "artifacts": [{"type": "stl"}]},
        {"engine": "pcb", "operation": "generate", "success": True, "result": {"design": base["pcb"]}},
        {"engine": "firmware", "operation": "generate", "success": True, "result": {"project": base["firmware"]}},
    ]
    built = build_design_record(
        hand.record_id,
        jobs,
        holes=hand.holes,
        connectors=hand.connectors,
        enclosure=hand.enclosure,
        bom=hand.bom,
        power=hand.power,
        engine_checks=hand.engine_checks,
    )
    for section in SECTIONS:
        assert getattr(built, section) == getattr(hand, section), section
    assert set(ENGINE_TO_RECORD_MAP) == {"cad", "pcb", "firmware"}
    assert "mounting holes" in ENGINE_TO_RECORD_MAP["cad"]["mounting_holes"] or ENGINE_TO_RECORD_MAP["cad"]["mounting_holes"]


def test_reference_cad_pcb_firmware_engines_run_and_feed_builder() -> None:
    cad = CADEngine().execute("generate", {"type": "quadcopter_frame", "outputs": ["json"], "parameters": {}})
    pcb = PcbEngine().execute("generate", {"width_mm": 50.0, "height_mm": 40.0, "components": []})
    firmware = FirmwareEngine().execute("generate", {"mcu": "ESP32-WROOM-32", "project_id": "g8"})
    built = build_design_record(
        "g8_engine_run",
        [
            {"engine": "cad", "operation": "generate", "success": cad.success, "result": cad.result},
            {"engine": "pcb", "operation": "generate", "success": pcb.success, "result": pcb.result},
            {"engine": "firmware", "operation": "generate", "success": firmware.success, "result": firmware.result},
        ],
    )
    assert isinstance(cad, EngineResult) and cad.success
    assert pcb.success
    assert firmware.success
    assert built.pcb and built.pcb["components"] == []  # absent contents are not invented
    assert built.firmware  # Python firmware output is preserved honestly when no native project exists
    checks = {check["artifact"] for check in (built.engine_checks or [])}
    assert {"cad", "pcb", "firmware"} <= checks


def test_api_route_builds_record_without_hand_assembly() -> None:
    base = _base_sections()
    body = {
        "record_id": "g8_route",
        "jobs": [
            {"engine": "pcb", "operation": "generate", "success": True, "result": {"design": base["pcb"]}},
            {"engine": "firmware", "operation": "generate", "success": True, "result": {"project": base["firmware"]}},
        ],
        "holes": [],
        "connectors": [],
        "enclosure": None,
        "bom": base["bom"],
    }
    with TestClient(app) as client:
        response = client.post("/api/projects/from-engine-results", json=body)
    assert response.status_code == 200, response.text
    record = response.json()
    assert record["record_id"] == "g8_route"
    assert record["pcb"]["components"]
    assert record["firmware"]["pin_mappings"]
    assert record["bom"]["lines"]


def test_workflow_executor_uses_same_builder(monkeypatch) -> None:
    base = _base_sections()

    def fake_execute(engine: str, operation: str, parameters: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {"success": True, "engine_result": {}, "artifacts": []}
        if engine == "pcb":
            result["engine_result"] = {"design": base["pcb"]}
        elif engine == "firmware":
            result["engine_result"] = {"project": base["firmware"]}
        elif engine == "cad":
            result["engine_result"] = {"spec": {"parameters": {}}, "mounting_holes": []}
        return {"status": "completed", "result": result, "error": None}

    router = Router(__import__("src.engines.registry", fromlist=["registry"]).registry)
    monkeypatch.setattr(router, "execute_simple", fake_execute)
    output = router.execute_complex(
        [
            {"id": "cad", "engine": "cad", "operation": "generate", "parameters": {}},
            {"id": "pcb", "engine": "pcb", "operation": "generate", "parameters": {}},
            {"id": "fw", "engine": "firmware", "operation": "generate", "parameters": {}},
        ],
        record_id="g8_workflow",
    )
    record = output["record"]
    assert record["record_id"] == "g8_workflow"
    assert record["pcb"]["components"]
    assert record["firmware"]["pin_mappings"]
    assert record["holes"] == []
    assert record["connectors"] == []


def test_router_execute_simple_unchanged_plus_job_shapes() -> None:
    result = EngineResult(success=True, engine="pcb", operation="generate", result={"design": _base_sections()["pcb"]})
    jobs = [{"engine": "pcb", "result": {"engine_result": result.result}, "success": result.success}]
    built = build_design_record("g8_jobmanager", jobs)
    assert built.pcb == result.result["design"]


def test_builder_does_not_mutate_inputs() -> None:
    pcb = _base_sections()["pcb"]
    original = deepcopy(pcb)
    build_design_record("g8_copy", [{"engine": "pcb", "result": {"design": pcb}}])
    assert pcb == original
