"""Step 7: llm_parse_intent_and_plan seam delegates to rule router/planner."""

from __future__ import annotations

import asyncio
import inspect

import pytest

from src.core.errors import RequestValidationError
from src.intelligence import intent_planner, run as run_module
from src.intelligence.intent_planner import llm_parse_intent_and_plan
from src.intelligence.router import route_prompt
from src.intelligence.workflow_planner import plan_workflow


def test_seam_delegates_to_rule_router_and_planner() -> None:
    prompt = "Create a 50 mm quadcopter frame"
    routed = route_prompt(prompt)

    result = llm_parse_intent_and_plan(prompt)

    assert set(result.keys()) == {"intent", "plan"}
    assert result["intent"] == routed
    assert set(result["intent"].keys()) == {"engine", "params"}
    assert result["plan"] == plan_workflow(routed)
    assert result["plan"]["template"] == "cad_pcb_firmware_verify"


def test_seam_preserves_explicit_engine_override() -> None:
    result = llm_parse_intent_and_plan(
        "Solve x**2 - 4 = 0", engine="research"
    )

    assert result["intent"]["engine"] == "research"
    assert result["intent"]["params"]["operation"] == "search"
    assert result["plan"] == plan_workflow(result["intent"])


def test_seam_rejects_unsupported_mode() -> None:
    with pytest.raises(RequestValidationError) as excinfo:
        llm_parse_intent_and_plan("Solve x**2 - 4 = 0", mode="build")
    assert "Unsupported mode" in excinfo.value.message


def test_seam_is_marked_as_llm_integration_point() -> None:
    source = inspect.getsource(intent_planner.llm_parse_intent_and_plan)
    assert "LLM INTEGRATION POINT" in source
    assert inspect.getsource(intent_planner).count("LLM INTEGRATION POINT") >= 1


def test_run_prompt_uses_the_llm_integration_seam(monkeypatch) -> None:
    calls: list[tuple[str, str | None, str | None]] = []
    original = run_module.llm_parse_intent_and_plan

    def spy(
        prompt: str,
        *,
        mode: str | None = None,
        engine: str | None = None,
    ) -> dict:
        calls.append((prompt, mode, engine))
        return original(prompt, mode=mode, engine=engine)

    executed: list[tuple[str, str, dict]] = []

    async def fake_execute(
        engine: str, operation: str, parameters: dict
    ) -> dict:
        executed.append((engine, operation, parameters))
        return {
            "success": True,
            "job_id": "job-1",
            "result": {"solved_for": "x", "result": [-2.0, 2.0]},
            "artifacts": [],
            "validation": {"status": "VALIDATED"},
            "errors": [],
        }

    monkeypatch.setattr(run_module, "llm_parse_intent_and_plan", spy)
    monkeypatch.setattr(run_module, "_execute_engine", fake_execute)
    body = asyncio.run(run_module.run_prompt("Solve x**2 - 4 = 0"))

    assert calls == [("Solve x**2 - 4 = 0", None, None)]
    assert executed == [("math", "solve", {"expression": "x**2 - 4 = 0"})]
    assert body["success"] is True
    assert body["engine"] == "math"
    assert body["operation"] == "solve"
