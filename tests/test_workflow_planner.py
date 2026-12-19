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
    assert [step["engine"] for step in steps] == [
        "cad",
        "pcb",
        "firmware",
        "verification",
    ]
    assert [step["id"] for step in steps] == [
        "cad_generate",
        "pcb_generate",
        "firmware_generate",
        "verification_verify",
    ]
    # Linear chain: each step depends on the one before it.
    assert steps[0]["depends_on"] == []
    assert steps[1]["depends_on"] == ["cad_generate"]
    assert steps[2]["depends_on"] == ["pcb_generate"]
    assert steps[3]["depends_on"] == ["firmware_generate"]
    # Every step carries a status.
    assert all(step["status"] == "pending" for step in steps)
    for step in steps:
        assert set(step.keys()) == STEP_KEYS


def test_design_template_threads_real_outputs() -> None:
    routed = route_prompt("Create a 50 mm quadcopter frame")
    steps = plan_workflow(routed)["steps"]
    verify = steps[3]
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
    assert [step["engine"] for step in steps] == ["pcb", "firmware", "verification"]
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


def test_firmware_prompt_gets_single_engine_template() -> None:
    routed = route_prompt("Create firmware for an esp32 named rover_controller")
    plan = plan_workflow(routed)
    assert plan["template"] == "single_engine"
    step = plan["steps"][0]
    assert step["engine"] == "firmware"
    assert step["operation"] == "create"
    assert step["parameters"]["name"] == "rover_controller"
