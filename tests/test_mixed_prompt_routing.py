"""Mixed-prompt deterministic routing (no LLM).

Covers the sample set in data/eval/mixed_prompts.json plus explicit
ordering/dependency/unrouted assertions. Single-domain behavior remains
covered by existing router tests.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.intelligence.router import route_mixed_prompt, route_prompt
from src.intelligence.workflow_planner import plan_workflow

MIXED_PROMPTS = json.loads(
    (Path(__file__).resolve().parents[1] / "data/eval/mixed_prompts.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize("case", MIXED_PROMPTS, ids=[c["id"] for c in MIXED_PROMPTS])
def test_mixed_prompt_sample_routes_and_plans(case: dict) -> None:
    routed = route_mixed_prompt(case["prompt"])
    plan = plan_workflow(routed)

    assert routed["engine"] == "mixed"
    assert plan["template"] == case["expected_template"]
    pieces = routed.get("pieces") or []
    assert [p["engine"] for p in pieces] == case["expected_engines"]
    assert [s["engine"] for s in plan["steps"]] == case["expected_engines"]
    assert len(plan.get("unrouted") or []) == case["expected_unrouted"]

    # Stable step shape.
    for step in plan["steps"]:
        assert set(step.keys()) == {
            "id",
            "engine",
            "operation",
            "parameters",
            "depends_on",
            "status",
        }
        assert step["status"] == "pending"


def test_mixed_prompt_preserves_user_order() -> None:
    routed = route_mixed_prompt(
        "Search the documents for thermal runaway then solve x**2 - 4 = 0 "
        "then create a 50 mm quadcopter frame"
    )
    plan = plan_workflow(routed)
    assert [s["engine"] for s in plan["steps"]] == ["research", "math", "cad"]
    assert [p["text"] for p in routed["pieces"]][0].lower().startswith("search")
    assert [p["text"] for p in routed["pieces"]][1].lower().startswith("solve")


def test_mixed_prompt_marks_firmware_dependency_on_pcb() -> None:
    routed = route_mixed_prompt(
        "Make a pcb 50 x 40 mm with an esp32 and a regulator then "
        "create firmware for an esp32 named board_firmware"
    )
    plan = plan_workflow(routed)
    steps = plan["steps"]
    assert [s["engine"] for s in steps] == ["pcb", "firmware"]
    assert steps[0]["depends_on"] == []
    assert steps[1]["depends_on"] == [steps[0]["id"]]


def test_mixed_prompt_marks_verification_dependency_on_everything() -> None:
    routed = {
        "engine": "mixed",
        "params": {"operation": "mixed", "parameters": {}},
        "pieces": [
            {
                "id": "piece_1",
                "text": "Solve x**2 - 4 = 0",
                "engine": "math",
                "params": {"operation": "solve", "parameters": {"expression": "x**2 - 4 = 0"}},
            },
            {
                "id": "piece_2",
                "text": "Make a pcb 50 x 40 mm with an esp32 and a regulator",
                "engine": "pcb",
                "params": {
                    "operation": "generate",
                    "parameters": {"components": [{"part": "esp32"}, {"part": "regulator"}], "width_mm": 50.0, "height_mm": 40.0},
                },
            },
            {
                "id": "piece_3",
                "text": "Verify the design",
                "engine": "verification",
                "params": {"operation": "verify", "parameters": {"components": []}},
            },
        ],
        "unrouted": [],
    }
    plan = plan_workflow(routed)
    steps = plan["steps"]
    assert [s["engine"] for s in steps] == ["math", "pcb", "verification"]
    assert steps[2]["depends_on"] == [steps[0]["id"], steps[1]["id"]]
    assert steps[2]["parameters"]["components"] == "{node:" + steps[1]["id"] + "}.result.components"


def test_mixed_prompt_unrouted_piece_is_named_with_reason() -> None:
    routed = route_mixed_prompt("Solve x**2 - 4 = 0 then do something totally unparseable xyz")
    plan = plan_workflow(routed)
    assert routed["engine"] == "mixed"
    assert [p["engine"] for p in routed["pieces"]] == ["math"]
    assert len(routed["unrouted"]) == 1
    unrouted = routed["unrouted"][0]
    assert unrouted["id"] == "piece_2"
    assert "unparseable" in unrouted["text"]
    assert unrouted["reason"]
    assert "details" in unrouted
    assert plan["unrouted"][0]["id"] == "piece_2"


def test_mixed_prompt_firmware_without_pcb_and_with_explicit_mcu_succeeds() -> None:
    routed = route_mixed_prompt(
        "Solve x**2 - 4 = 0 then create firmware for an esp32 named controller_fw"
    )
    plan = plan_workflow(routed)
    steps = plan["steps"]
    assert [s["engine"] for s in steps] == ["math", "firmware"]
    assert steps[1]["parameters"]["mcu"] == "ESP32-WROOM-32"
    assert steps[1]["depends_on"] == []


def test_mixed_prompt_firmware_without_pcb_or_board_context_fails() -> None:
    from src.core.errors import RequestValidationError

    routed = {
        "engine": "mixed",
        "params": {"operation": "mixed", "parameters": {}},
        "pieces": [
            {
                "id": "piece_1",
                "text": "Solve x**2 - 4 = 0",
                "engine": "math",
                "params": {"operation": "solve", "parameters": {"expression": "x**2 - 4 = 0"}},
            },
            {
                "id": "piece_2",
                "text": "Create firmware for the rover",
                "engine": "firmware",
                "params": {"operation": "create", "parameters": {"name": "rover_fw"}},
            },
        ],
        "unrouted": [],
    }
    with pytest.raises((RequestValidationError, ValueError), match="board context"):
        plan_workflow(routed)


def test_single_domain_prompts_still_route_exactly_as_before() -> None:
    prompt = "Solve x**2 - 4 = 0"
    assert route_mixed_prompt(prompt) == route_prompt(prompt)
    single = route_prompt("Create a 50 mm quadcopter frame")
    assert single["engine"] == "cad"
    assert "pieces" not in single
