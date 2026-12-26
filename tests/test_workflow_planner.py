"""Step 4: rule-based fixed-template workflow planner."""

from __future__ import annotations

from src.intelligence.router import route_prompt
from src.intelligence.workflow_planner import plan_workflow

STEP_KEYS = {"id", "engine", "operation", "parameters", "depends_on", "status"}


def test_cad_prompt_gets_fixed_design_template() -> None:
    routed = route_prompt("Create a 50 mm quadcopter frame")
    plan = plan_workflow(routed)

    assert plan["template"] == "cad_pcb_firmware_verify"
    steps = plan["steps"]
    # QA-007.1: a CAD-only prompt asks for no firmware, so no firmware step
    # is invented; verification follows the PCB step it threads from.
    assert [step["engine"] for step in steps] == [
        "cad",
        "pcb",
        "verification",
    ]
    assert [step["id"] for step in steps] == [
        "cad_generate",
        "pcb_generate",
        "verification_verify",
    ]
    assert steps[0]["depends_on"] == []
    assert steps[1]["depends_on"] == ["cad_generate"]
    assert steps[2]["depends_on"] == ["pcb_generate"]
    # Every step carries a status.
    assert all(step["status"] == "pending" for step in steps)
    for step in steps:
        assert set(step.keys()) == STEP_KEYS


def test_design_template_threads_real_outputs() -> None:
    routed = route_prompt("Create a 50 mm quadcopter frame")
    steps = plan_workflow(routed)["steps"]
    verify = steps[-1]
    assert verify["parameters"]["components"] == (
        "{node:pcb_generate}.result.components"
    )
    # Datasheet facts come from the parts catalog, not planner-local copies.
    assert "part_definitions" not in verify["parameters"]


def test_cad_routed_parameters_reach_the_cad_step() -> None:
    routed = route_prompt("Create a 50 mm quadcopter frame")
    steps = plan_workflow(routed)["steps"]
    cad = steps[0]
    assert cad["engine"] == "cad"
    assert cad["operation"] == "generate"
    assert cad["parameters"]["type"] == "quadcopter_frame"
    assert cad["parameters"]["parameters"]["overall_size"] == 50.0


def test_pcb_prompt_starts_the_design_template_at_pcb() -> None:
    routed = route_prompt("Make a pcb 50 x 40 mm with an esp32 and a regulator")
    plan = plan_workflow(routed)

    assert plan["template"] == "cad_pcb_firmware_verify"
    steps = plan["steps"]
    # PCB-only prompt (esp32 is a component, not a firmware request): no
    # firmware step is fabricated.
    assert [step["engine"] for step in steps] == ["pcb", "verification"]
    assert steps[0]["id"] == "pcb_generate"
    assert steps[0]["depends_on"] == []
    assert steps[0]["parameters"]["components"] == [
        {"part": "esp32"},
        {"part": "regulator"},
    ]


def test_non_design_prompt_gets_single_engine_template() -> None:
    routed = route_prompt("Solve x**2 - 4 = 0")
    plan = plan_workflow(routed)

    assert plan["template"] == "single_engine"
    assert len(plan["steps"]) == 1
    step = plan["steps"][0]
    assert step["engine"] == "math"
    assert step["operation"] == "solve"
    assert step["parameters"] == {"expression": "x**2 - 4 = 0"}
    assert step["status"] == "pending"
    assert step["depends_on"] == []


def test_research_prompt_gets_single_engine_template() -> None:
    routed = route_prompt("Search the documents for thermal runaway")
    plan = plan_workflow(routed)
    assert plan["template"] == "single_engine"
    step = plan["steps"][0]
    assert step["engine"] == "research"
    assert step["operation"] == "search"
    assert step["parameters"]["query"] == "thermal runaway"


def test_design_template_adds_firmware_only_when_requested() -> None:
    routed = {
        "engine": "pcb",
        "text": "make a pcb 50 x 40 mm with an esp32 and write the firmware",
        "params": {
            "operation": "generate",
            "parameters": {
                "components": [{"part": "esp32"}],
                "firmware": {"project_id": "rover", "features": ["blink"], "pins": [{"pin": 2}]},
            },
        },
    }
    steps = plan_workflow(routed)["steps"]
    assert [step["engine"] for step in steps] == ["pcb", "firmware", "verification"]
    fw = steps[1]
    assert fw["parameters"] == {
        "mcu": "ESP32-WROOM-32",
        "project_id": "rover",
        "features": ["blink"],
        "pins": [{"pin": 2}],
    }
    assert fw["depends_on"] == ["pcb_generate"]
    assert steps[2]["depends_on"] == ["firmware_generate", "pcb_generate"]


def test_design_template_firmware_without_mcu_fails_explicitly() -> None:
    import pytest

    routed = {
        "engine": "pcb",
        "params": {
            "operation": "generate",
            "parameters": {"firmware": {"project_id": "rover"}},
        },
    }
    with pytest.raises(ValueError, match="no MCU"):
        plan_workflow(routed)


def test_firmware_prompt_gets_single_engine_template() -> None:
    routed = route_prompt("Create firmware for an esp32 named rover_controller")
    plan = plan_workflow(routed)
    assert plan["template"] == "single_engine"
    step = plan["steps"][0]
    assert step["engine"] == "firmware"
    assert step["operation"] == "create"
    assert step["parameters"]["name"] == "rover_controller"


def test_all_templates_satisfy_reference_dependency_invariant() -> None:
    from src.intelligence.router import route_mixed_prompt
    from src.intelligence.workflow_planner import validate_plan_dependencies

    prompts = [
        route_prompt("Create a 50 mm quadcopter frame"),
        route_prompt("Make a pcb 50 x 40 mm with an esp32 and a regulator"),
        route_prompt("Solve x**2 - 4 = 0"),
        route_prompt("Search the documents for thermal runaway"),
        route_mixed_prompt(
            "Solve x**2 - 4 = 0, create a 50 mm quadcopter frame, "
            "make a pcb 50 x 40 mm with an esp32 and a regulator, "
            "create firmware for an esp32 named rover_controller"
        ),
        {
            "engine": "pcb",
            "text": "make a pcb 50 x 40 mm with an esp32 and write the firmware",
            "params": {
                "operation": "generate",
                "parameters": {
                    "components": [{"part": "esp32"}],
                    "firmware": {"project_id": "rover"},
                },
            },
        },
    ]
    for routed in prompts:
        plan = plan_workflow(routed)
        validate_plan_dependencies(plan["steps"])


def test_mixed_template_derives_dependencies_from_threaded_references() -> None:
    from src.intelligence.workflow_planner import (
        WorkflowPlanError,
        validate_plan_dependencies,
    )

    routed = {
        "engine": "mixed",
        "params": {"operation": "mixed", "parameters": {}},
        "pieces": [
            {
                "id": "piece_1",
                "text": "Evaluate 2+3",
                "engine": "math",
                "params": {"operation": "evaluate", "parameters": {"expression": "2+3"}},
            },
            {
                "id": "piece_2",
                "text": "Solve using upstream result",
                "engine": "math",
                "params": {
                    "operation": "solve",
                    "parameters": {
                        "nested": [{"expr": "{node:math_evaluate}.result.result"}],
                    },
                },
            },
        ],
        "unrouted": [],
    }
    plan = plan_workflow(routed)
    steps = plan["steps"]
    assert steps[1]["depends_on"] == ["math_evaluate"]
    validate_plan_dependencies(steps)

    # Unknown forward/missing reference fails loudly instead of silently scheduling.
    routed_broken = {
        "engine": "mixed",
        "params": {"operation": "mixed", "parameters": {}},
        "pieces": [
            {
                "id": "piece_1",
                "text": "Solve using missing node",
                "engine": "math",
                "params": {
                    "operation": "solve",
                    "parameters": {"expression": "{node:missing_step}.result.result"},
                },
            },
        ],
        "unrouted": [],
    }
    import pytest

    with pytest.raises(WorkflowPlanError, match="missing_step"):
        plan_workflow(routed_broken)
