"""Step 2: typed per-engine request contract models (src/models/engine_contracts.py)."""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter, ValidationError

from src.models import engine_contracts as ec


def validate(model, payload):
    return TypeAdapter(model).validate_python(payload)


def dump(model, payload):
    return validate(model, payload).model_dump(mode="json", by_alias=True, exclude_none=True)


def test_math_requests_validate_and_dump() -> None:
    solve = {
        "operation": "solve",
        "parameters": {"expression": "x**2 - 4 = 0"},
    }
    evaluate = {
        "operation": "evaluate",
        "parameters": {"expression": "1+1", "variables": {"x": 2}},
    }
    for payload in (solve, evaluate):
        obj = dump(ec.MathEngineRequest, payload)
        assert obj["operation"] in ("solve", "evaluate")
        assert isinstance(obj["parameters"], dict)


def test_cad_requests_validate_all_operations() -> None:
    payloads = [
        {"operation": "generate", "parameters": {"type": "quadcopter_frame", "parameters": {}, "outputs": ["json"]}},
        {"operation": "validate", "parameters": {"type": "quadcopter_frame", "parameters": {}}},
        {"operation": "preview", "parameters": {"type": "quadcopter_frame", "parameters": {}}},
        {"operation": "export", "parameters": {"type": "quadcopter_frame", "parameters": {}, "formats": ["json"]}},
        {"operation": "families", "parameters": {"type": "quadcopter_frame", "parameters": {}, "family": {"parameter": "overall_size", "values": [40.0]}}},
        {"operation": "nest", "parameters": {"parts": [{"type": "mounting_plate"}], "stock_width_mm": 100, "stock_height_mm": 100}},
        {"operation": "drawings", "parameters": {"type": "quadcopter_frame", "parameters": {}}},
        {"operation": "parse", "parameters": {"artifact_id": "artifact-1"}},
    ]
    for payload in payloads:
        obj = dump(ec.CadEngineRequest, payload)
        assert obj["operation"] == payload["operation"]


def test_parse_requests_require_path_or_artifact_id() -> None:
    for model in (ec.CadEngineRequest, ec.PcbEngineRequest):
        with pytest.raises(ValidationError) as exc_info:
            validate(model, {"operation": "parse", "parameters": {}})
        assert any(
            "path" in e["msg"] or "artifact_id" in e["msg"]
            for e in exc_info.value.errors()
        )
        obj = dump(
            model, {"operation": "parse", "parameters": {"artifact_id": "artifact-1"}}
        )
        assert obj["parameters"]["artifact_id"] == "artifact-1"
        assert "path" not in obj["parameters"]


def test_pcb_add_net_alias_normalization() -> None:
    payload = {
        "operation": "add_net",
        "parameters": {"design": {"components": [], "nets": [], "tracks": []}, "net_name": "N1", "pin": "U1.1"},
    }
    obj = dump(ec.PcbEngineRequest, payload)
    params = obj["parameters"]
    assert params["name"] == "N1"
    assert params["pins"] == ["U1.1"]


def test_pcb_add_track_alias_normalization() -> None:
    payload = {
        "operation": "add_track",
        "parameters": {
            "design": {"components": [], "nets": [], "tracks": []},
            "net_name": "N1",
            "start": {"x_mm": 0, "y_mm": 0},
            "end": {"x_mm": 10, "y_mm": 0},
        },
    }
    obj = dump(ec.PcbEngineRequest, payload)
    params = obj["parameters"]
    # by_alias dump emits "from"/"to" and points with x/y keys.
    assert params["net"] == "N1"
    assert params["from"] == {"x": 0.0, "y": 0.0}
    assert params["to"] == {"x": 10.0, "y": 0.0}


def test_extra_fields_are_rejected() -> None:
    payload = {"operation": "solve", "parameters": {"expression": "1+1", "bogus": 1}}
    with pytest.raises(ValidationError) as exc_info:
        validate(ec.MathEngineRequest, payload)
    assert any(e["type"] == "extra_forbidden" for e in exc_info.value.errors())


def test_cad_unknown_type_is_rejected() -> None:
    payload = {"operation": "generate", "parameters": {"type": "nope", "parameters": {}}}
    with pytest.raises(ValidationError) as exc_info:
        validate(ec.CadEngineRequest, payload)
    types = {e["type"] for e in exc_info.value.errors()}
    assert "unsupported_cad_type" in types


def test_robotics_joint_count_mismatch_is_rejected() -> None:
    payload = {
        "operation": "kinematics",
        "parameters": {
            "dh_params": [{"a": 1.0, "alpha": 0.0, "d": 0.5}],
            "joint_angles": [0.5, 0.5],
        },
    }
    with pytest.raises(ValidationError) as exc_info:
        validate(ec.RoboticsEngineRequest, payload)
    assert any(e["type"] == "joint_count_mismatch" for e in exc_info.value.errors())

    payload = {
        "operation": "trajectory_plan",
        "parameters": {"joint_start": [0, 0], "joint_goal": [1, 2, 3]},
    }
    with pytest.raises(ValidationError) as exc_info:
        validate(ec.RoboticsEngineRequest, payload)
    assert any(e["type"] == "joint_count_mismatch" for e in exc_info.value.errors())


def test_research_documents_absent_vs_empty() -> None:
    omitted = {"operation": "search", "parameters": {"query": "kernel"}}
    empty = {"operation": "search", "parameters": {"query": "kernel", "documents": []}}
    obj_omitted = dump(ec.ResearchEngineRequest, omitted)
    obj_empty = dump(ec.ResearchEngineRequest, empty)
    assert "documents" not in obj_omitted["parameters"]
    assert obj_empty["parameters"]["documents"] == []


def test_simulation_initial_velocity_m_s_presence_preserved() -> None:
    with_velocity = {"operation": "simulate", "parameters": {"duration_s": 1.0, "initial_velocity_m_s": 2.0}}
    without = {"operation": "simulate", "parameters": {"duration_s": 1.0}}
    obj_v = dump(ec.SimulationEngineRequest, with_velocity)
    obj_w = dump(ec.SimulationEngineRequest, without)
    assert obj_v["parameters"]["initial_velocity_m_s"] == 2.0
    assert "initial_velocity_m_s" not in obj_w["parameters"]


def test_vision_requires_path_or_artifact_id() -> None:
    payload = {"operation": "image_inspect", "parameters": {}}
    with pytest.raises(ValidationError) as exc_info:
        validate(ec.VisionEngineRequest, payload)
    assert any("path" in e["msg"] or "artifact_id" in e["msg"] for e in exc_info.value.errors())


def test_literature_aliases() -> None:
    ingest = {"operation": "ingest", "parameters": {"docs": [{"id": "d1", "text": "hello"}]}}
    query = {"operation": "query", "parameters": {"question": "hello", "top_k": 3}}
    obj_ingest = dump(ec.LiteratureEngineRequest, ingest)
    obj_query = dump(ec.LiteratureEngineRequest, query)
    assert obj_ingest["parameters"]["documents"][0]["id"] == "d1"
    assert obj_query["parameters"]["k"] == 3
    assert obj_query["parameters"]["query"] == "hello"


def test_pcb_add_track_from_to_alias() -> None:
    payload = {
        "operation": "add_track",
        "parameters": {
            "design": {},
            "from": {"x": 0, "y": 0},
            "to": {"x": 5, "y": 5},
        },
    }
    obj = dump(ec.PcbEngineRequest, payload)
    params = obj["parameters"]
    assert params["from"] == {"x": 0.0, "y": 0.0}
    assert params["to"] == {"x": 5.0, "y": 5.0}
