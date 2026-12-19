"""LLM integration seam for prompt intent routing and workflow planning.

The shipped build is fully deterministic: ``llm_parse_intent_and_plan``
delegates to the rule-based router and fixed-template planner and makes no
model or external API call. A later LLM integration replaces that single
function body (marked ``LLM INTEGRATION POINT``) while keeping the structured
``{intent, plan}`` contract unchanged. See ``docs/LLM_INTEGRATION.md``.
"""

from __future__ import annotations

from typing import Any

from src.core.errors import RequestValidationError
from src.intelligence.router import route_prompt
from src.intelligence.workflow_planner import plan_workflow


def _fallback_design_intent(starting_design: dict[str, Any]) -> dict[str, Any] | None:
    """Deterministic attachment-derived intent when rule routing finds nothing."""
    if not isinstance(starting_design, dict):
        return None
    kind = str(starting_design.get("kind") or "")
    if kind == "kicad_pcb":
        components: list[dict[str, Any]] = []
        for item in starting_design.get("components") or []:
            if not isinstance(item, dict):
                continue
            component: dict[str, Any] = {
                "ref": item.get("ref"),
                "part": item.get("part") or item.get("value") or item.get("ref"),
                "value": item.get("value") or item.get("part") or item.get("ref"),
                "footprint": item.get("footprint") or item.get("part") or "",
                "nets": [
                    str(net)
                    for net in (item.get("nets") or [])
                    if str(net).strip()
                ],
                "parameters": {},
            }
            for axis in ("x_mm", "y_mm", "rotation_deg"):
                if item.get(axis) is not None:
                    component["parameters"][axis] = item.get(axis)
            if item.get("layer"):
                component["parameters"]["layer"] = item.get("layer")
            components.append(component)
        parameters: dict[str, Any] = {}
        for key in ("width_mm", "height_mm", "thickness_mm"):
            if starting_design.get(key) is not None:
                parameters[key] = starting_design[key]
        parameters["components"] = components
        return {
            "engine": "pcb",
            "params": {"operation": "generate", "parameters": parameters},
        }
    if kind == "gerber":
        return {
            "engine": "pcb",
            "params": {
                "operation": "parse",
                "parameters": {"artifact_id": starting_design.get("artifact_id")},
            },
        }
    if kind == "cad":
        return {
            "engine": "cad",
            "params": {
                "operation": "parse",
                "parameters": {"artifact_id": starting_design.get("artifact_id")},
            },
        }
    return None


def llm_parse_intent_and_plan(
    prompt: str,
    *,
    mode: str | None = None,
    engine: str | None = None,
    starting_design: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Parse a prompt into structured intent and an executable workflow plan.

    LLM INTEGRATION POINT: this is the single seam a future model-backed
    implementation replaces. The shipped implementation delegates to the
    deterministic rule-based ``route_prompt`` and fixed-template
    ``plan_workflow`` — no LLM, external API, or fabricated output is used.

    Return contract::

        {
            "intent": {"engine": str, "params": {"operation": str, "parameters": dict}},
            "plan": {"template": str, "steps": [{"id", "engine", "operation",
                                                  "parameters", "depends_on",
                                                  "status"}, ...]},
        }

    A replacement must return the same shape with validated engine names,
    operations and structured engine parameters; raw model text is never sent
    to an engine.
    """
    # LLM INTEGRATION POINT — replace these two deterministic calls with a
    # model-backed proposal validated against the typed engine contracts.
    # Keep the return shape {"intent": {engine, params}, "plan": {template, steps}}.
    # Attachment-derived starting design is only supplied when the prompt asks
    # to use the attached file; explicit engine/mode and rule routing still win.
    intent: dict[str, Any] | None = None
    try:
        intent = route_prompt(prompt, mode=mode, engine=engine)
    except RequestValidationError:
        if starting_design is not None and engine is None and (mode or "inspect").strip().lower() in ("", "inspect"):
            intent = _fallback_design_intent(starting_design)
        if intent is None:
            raise
    if intent is None:
        intent = route_prompt(prompt, mode=mode, engine=engine)
    plan = plan_workflow(intent, starting_design=starting_design)
    return {
        "intent": intent,
        "plan": plan,
    }
