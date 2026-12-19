"""Step 2: typed /api/engines/<engine> endpoints with real engine calls."""

from __future__ import annotations

import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from src.main import app

PCB_DESIGN = {
    "board": {
        "width_mm": 50.0,
        "height_mm": 40.0,
        "thickness_mm": 1.6,
        "origin_mm": {"x": 0.0, "y": 0.0},
        "layers": ["F.Cu", "B.Cu"],
    },
    "components": [
        {
            "ref": "U1",
            "part": "X",
            "value": "X",
            "footprint": "X",
            "nets": [],
            "pins": [{"number": 1}, {"number": 2}],
        }
    ],
    "nets": [{"id": 1, "name": "N1", "pins": ["U1.1"]}],
    "tracks": [],
    "footprints": {},
    "placements": [],
}

VERIFICATION_PART_DEFINITIONS = {
    "test": {
        "datasheet": {"voltage_range": [1.0, 5.0], "pin_count": 2, "package": "X"}
    }
}


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def post(client: TestClient, path: str, payload: dict) -> dict:
    resp = client.post(path, json=payload)
    assert resp.status_code == 200, f"{path} {payload}: {resp.status_code} {resp.text}"
    return resp.json()


def post_error(client: TestClient, path: str, payload: dict) -> dict:
    resp = client.post(path, json=payload)
    assert resp.status_code == 422, f"{path} {payload}: {resp.status_code} {resp.text}"
    return resp.json()


def test_math_solve_and_evaluate_endpoints(client) -> None:
    solve = post(
        client,
        "/api/engines/math",
        {"operation": "solve", "parameters": {"expression": "x**2 - 4 = 0"}},
    )
    assert solve["engine"] == "math"
    assert solve["operation"] == "solve"
    assert solve["success"] is True
    assert solve["result"]["result"] == [-2.0, 2.0]

    evaluate = post(
        client,
        "/api/engines/math",
        {"operation": "evaluate", "parameters": {"expression": "1+1"}},
    )
    assert evaluate["success"] is True
    assert evaluate["result"]["result"] == 2.0


def test_cad_operations_endpoints(client) -> None:
    payloads = [
        {"operation": "generate", "parameters": {"type": "quadcopter_frame", "parameters": {}, "outputs": ["json"]}},
        {"operation": "validate", "parameters": {"type": "quadcopter_frame", "parameters": {}}},
        {"operation": "preview", "parameters": {"type": "quadcopter_frame", "parameters": {}}},
        {"operation": "export", "parameters": {"type": "quadcopter_frame", "parameters": {}, "formats": ["json"]}},
        {"operation": "families", "parameters": {"type": "quadcopter_frame", "parameters": {}, "family": {"parameter": "overall_size", "values": [40.0]}}},
        {"operation": "nest", "parameters": {"parts": [{"type": "mounting_plate"}], "stock_width_mm": 100, "stock_height_mm": 100}},
        {"operation": "drawings", "parameters": {"type": "quadcopter_frame", "parameters": {}}},
    ]
    for payload in payloads:
        body = post(client, "/api/engines/cad", payload)
        assert body["engine"] == "cad", body
        assert body["operation"] == payload["operation"], body
        assert body["success"] is True, body


def test_cad_parse_endpoint(client, tmp_path) -> None:
    from src.engines.cad.primitives import box
    from src.engines.cad.step import kernel_available, write_step

    if not kernel_available():
        pytest.skip("needs OpenCascade")
    path = tmp_path / "box.step"
    write_step(box((0.0, 0.0, 0.0), (10.0, 20.0, 30.0)), path)

    body = post(
        client,
        "/api/engines/cad",
        {"operation": "parse", "parameters": {"path": str(path)}},
    )
    assert body["success"] is True, body
    assert body["operation"] == "parse"
    assert body["result"]["size_mm"]["z"] == pytest.approx(30.0)


def test_pcb_parse_endpoint(client, tmp_path) -> None:
    path = tmp_path / "board.kicad_pcb"
    path.write_text(
        "(kicad_pcb (layers (0 \"F.Cu\" signal) (44 \"Edge.Cuts\" user))\n"
        "  (net 1 \"GND\")\n"
        "  (footprint \"A:B\" (at 10 10) (property \"Reference\" \"U1\")\n"
        "    (property \"Value\" \"ESP32\") (pad \"1\" smd rect (net 1 \"GND\")))\n"
        "  (gr_rect (start 0 0) (end 40 30) (layer \"Edge.Cuts\")))\n",
        encoding="utf-8",
    )

    body = post(
        client,
        "/api/engines/pcb",
        {"operation": "parse", "parameters": {"path": str(path)}},
    )
    assert body["success"] is True, body
    assert body["operation"] == "parse"
    assert body["result"]["width_mm"] == pytest.approx(40.0)
    assert body["result"]["components"][0]["ref"] == "U1"

    drill = tmp_path / "holes.drl"
    drill.write_text(
        "M48\nMETRIC,TZ\nT1C0.4\n%\nT1\nX1000Y2000\nX3000Y4000\nM30\n",
        encoding="utf-8",
    )
    body = post(
        client,
        "/api/engines/pcb",
        {"operation": "parse", "parameters": {"path": str(drill)}},
    )
    assert body["success"] is True, body
    assert body["result"]["format"] == "drill"
    assert body["result"]["hole_count"] == 2


def test_pcb_generate_validate_add_net_add_track_and_export(client) -> None:
    generate = post(
        client,
        "/api/engines/pcb",
        {"operation": "generate", "parameters": {"width_mm": 50, "height_mm": 40, "components": [{"part": "esp32"}]}},
    )
    assert generate["success"] is True, generate

    validated = post(
        client,
        "/api/engines/pcb",
        {"operation": "validate", "parameters": {"design": generate["result"]["design"]}},
    )
    assert validated["success"] is True, validated

    add_net = post(
        client,
        "/api/engines/pcb",
        {"operation": "add_net", "parameters": {"design": PCB_DESIGN, "name": "N2", "pins": ["U1.2"]}},
    )
    assert add_net["success"] is True, add_net

    add_track = post(
        client,
        "/api/engines/pcb",
        {"operation": "add_track", "parameters": {"design": PCB_DESIGN, "net": "N1", "from": {"x": 0, "y": 0}, "to": {"x": 10, "y": 0}}},
    )
    assert add_track["success"] is True, add_track

    export = post(
        client,
        "/api/engines/pcb",
        {"operation": "export", "parameters": {"design": PCB_DESIGN}},
    )
    # Honest: without the native backend Gerber export is unavailable.
    assert export["success"] is False, export
    assert export["errors"][0]["code"] == "capability_unavailable"


def test_firmware_operations_endpoints(client, monkeypatch) -> None:
    # Keep the API contract test independent of the machine's toolchains:
    # the real PlatformIO build is covered by its own skip-if-absent test.
    monkeypatch.setattr("src.engines.firmware._toolchain_candidates", list)
    create = post(
        client,
        "/api/engines/firmware",
        {"operation": "create", "parameters": {"name": "demo", "mcu": "ESP32-WROOM-32"}},
    )
    assert create["success"] is True, create

    select = post(
        client,
        "/api/engines/firmware",
        {"operation": "select_mcu", "parameters": {"mcu": "ESP32-WROOM-32"}},
    )
    assert select["success"] is True, select

    pin = post(
        client,
        "/api/engines/firmware",
        {"operation": "configure_pin", "parameters": {"pin": "GPIO2"}},
    )
    assert pin["success"] is True, pin

    peripheral = post(
        client,
        "/api/engines/firmware",
        {"operation": "configure_peripheral", "parameters": {"peripheral": "uart", "config": {"instance": 0}, "mcu": "ESP32-WROOM-32"}},
    )
    assert peripheral["success"] is True, peripheral

    generated = post(
        client,
        "/api/engines/firmware",
        {"operation": "generate", "parameters": {"mcu": "ESP32-WROOM-32", "project_id": "abc", "features": [], "pins": []}},
    )
    assert generated["success"] is True, generated

    validated = post(
        client,
        "/api/engines/firmware",
        {"operation": "validate", "parameters": {"mcu": "ESP32-WROOM-32", "features": [], "pins": []}},
    )
    assert validated["success"] is True, validated

    build = post(
        client,
        "/api/engines/firmware",
        {"operation": "build", "parameters": {"mcu": "ESP32-WROOM-32", "source_text": "int main(){}"}},
    )
    assert build["success"] is True, build
    assert build["result"]["build_status"] == "STATIC_CHECK_ONLY"


def test_verification_verify_endpoint(client) -> None:
    body = post(
        client,
        "/api/engines/verification",
        {
            "operation": "verify",
            "parameters": {
                "components": [{"ref": "U1", "value": "test"}],
                "part_definitions": VERIFICATION_PART_DEFINITIONS,
            },
        },
    )
    assert body["success"] is True, body
    assert body["result"]["verified"] is True


def test_crosscheck_cross_check_endpoint(client) -> None:
    body = post(
        client,
        "/api/engines/crosscheck",
        {"operation": "cross_check", "parameters": {}},
    )
    assert body["engine"] == "crosscheck"
    assert body["operation"] == "cross_check"
    assert body["success"] is True, body


def test_research_search_documents_omitted_vs_empty(client) -> None:
    omitted = post(
        client,
        "/api/engines/research",
        {"operation": "search", "parameters": {"query": "kernel"}},
    )
    assert omitted["success"] is True, omitted
    assert omitted["result"]["corpus"] == "repo_docs"

    empty = post(
        client,
        "/api/engines/research",
        {"operation": "search", "parameters": {"query": "kernel", "documents": []}},
    )
    assert empty["success"] is True, empty
    assert empty["result"]["corpus"] == "request"
    assert empty["result"]["total_documents"] == 0
    assert empty["result"]["hit_count"] == 0


def test_robotics_kinematics_and_trajectory_plan(client) -> None:
    kinematics = post(
        client,
        "/api/engines/robotics",
        {"operation": "kinematics", "parameters": {"joint_angles": [0.1, -0.1]}},
    )
    assert kinematics["success"] is True, kinematics
    assert kinematics["result"]["joint_count"] == 2

    trajectory = post(
        client,
        "/api/engines/robotics",
        {"operation": "trajectory_plan", "parameters": {"joint_start": [0, 0], "joint_goal": [1, -1]}},
    )
    assert trajectory["success"] is True, trajectory
    assert trajectory["result"]["sample_count"] == 201


def test_simulation_simulate_and_spring_chain(client) -> None:
    simulate = post(
        client,
        "/api/engines/simulation",
        {"operation": "simulate", "parameters": {"duration_s": 1.0, "initial_velocity_m_s": 2.0, "acceleration_m_s2": 1.0}},
    )
    assert simulate["success"] is True, simulate

    spring = post(
        client,
        "/api/engines/simulation",
        {
            "operation": "simulate_spring_chain",
            "parameters": {
                "objects": [
                    {"mass_kg": 1.0, "position_m": {"x": 0, "y": 0, "z": 0}},
                    {"mass_kg": 1.0, "position_m": {"x": 0.1, "y": 0, "z": 0}},
                ]
            },
        },
    )
    assert spring["success"] is True, spring


def test_vision_image_inspect_and_document_parse(client) -> None:
    pytest.importorskip("PIL")
    from PIL import Image

    directory = tempfile.mkdtemp()
    image_path = os.path.join(directory, "img.png")
    Image.new("RGB", (4, 4), (255, 0, 0)).save(image_path)

    inspect_body = post(
        client,
        "/api/engines/vision",
        {"operation": "image_inspect", "parameters": {"path": image_path}},
    )
    assert inspect_body["success"] is True, inspect_body

    text_path = os.path.join(directory, "doc.txt")
    with open(text_path, "w", encoding="utf-8") as handle:
        handle.write("hello kernel world")

    parsed = post(
        client,
        "/api/engines/vision",
        {"operation": "document_parse", "parameters": {"path": text_path}},
    )
    assert parsed["success"] is True, parsed


def test_literature_ingest_and_query_endpoints(client) -> None:
    ingest = post(
        client,
        "/api/engines/literature",
        {"operation": "ingest", "parameters": {"documents": [{"id": "d1", "text": "hello world"}]}},
    )
    assert ingest["success"] is True, ingest
    assert ingest["engine"] == "literature"
    assert ingest["operation"] == "ingest"
    assert ingest["result"]["ingested"] == 1
    assert "job_id" in ingest

    query = post(
        client,
        "/api/engines/literature",
        {"operation": "query", "parameters": {"query": "hello"}},
    )
    assert query["success"] is True, query
    assert "hello world" in query["result"]["answer"], query


def test_extra_field_rejected_with_422(client) -> None:
    body = post_error(
        client,
        "/api/engines/math",
        {"operation": "evaluate", "parameters": {"expression": "1+1", "bogus": 1}},
    )
    assert body["success"] is False
    assert body["errors"][0]["code"] == "request_validation_error"


def test_cad_unknown_type_is_422(client) -> None:
    resp = client.post(
        "/api/engines/cad",
        json={"operation": "generate", "parameters": {"type": "nope", "parameters": {}}},
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["success"] is False
    assert "Unsupported CAD type" in body["errors"][0]["message"]


def test_robotics_length_mismatch_is_422(client) -> None:
    resp = client.post(
        "/api/engines/robotics",
        json={
            "operation": "kinematics",
            "parameters": {
                "dh_params": [{"a": 1.0, "alpha": 0.0, "d": 0.5}],
                "joint_angles": [0.5, 0.5],
            },
        },
    )
    assert resp.status_code == 422


def test_vision_missing_input_is_422(client) -> None:
    resp = client.post(
        "/api/engines/vision",
        json={"operation": "image_inspect", "parameters": {}},
    )
    assert resp.status_code == 422


@pytest.mark.parametrize("engine", ["quantum", "collaboration"])
def test_removed_engines_have_no_endpoint(client, engine: str) -> None:
    resp = client.post(
        f"/api/engines/{engine}", json={"operation": "x", "parameters": {}}
    )
    assert resp.status_code == 404
    body = resp.json()
    assert body["success"] is False
    assert body["errors"][0]["code"] == "engine_not_found"


def test_unknown_engine_endpoint_returns_404(client) -> None:
    resp = client.post("/api/engines/nope", json={"operation": "x", "parameters": {}})
    assert resp.status_code == 404
    body = resp.json()
    assert body["success"] is False
    assert body["errors"][0]["code"] == "engine_not_found"


def test_route_table_has_no_double_api_prefix() -> None:
    import src.api.routes as routes_module

    paths = [
        route.path
        for route in routes_module.router.routes
        if getattr(route, "path", None)
    ]
    assert not any(path.startswith("/api/api/") for path in paths)
    assert "/api/engines/math" in paths
    assert "/api/engines/{engine}" in paths
