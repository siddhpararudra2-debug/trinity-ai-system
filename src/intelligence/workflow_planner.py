"""Rule-based workflow planner (no LLM).

Builds fixed, deterministic templates from a routed prompt. Each step carries
an id, engine, operation, parameters, dependencies and a status. Dependencies
express output threading between steps; where the shapes are compatible a
parameter value uses the workflow executor's `{node:<id>}.<path>` reference so
a step consumes the previous step's real output instead of a fabricated one.
"""

from __future__ import annotations

from typing import Any

# Engines that form the fixed design template: CAD -> PCB -> firmware -> verify.
_DESIGN_ENGINES = frozenset({"cad", "pcb"})

_DEFAULT_PCB_COMPONENTS = [{"part": "esp32"}, {"part": "regulator"}]


def _step(step_id, engine, operation, parameters, *, depends_on=None, status="pending"):
    return {
        "id": step_id,
        "engine": engine,
        "operation": operation,
        "parameters": parameters,
        "depends_on": depends_on or [],
        "status": status,
    }


def _routed_call(routed):
    engine = str(routed.get("engine") or "").strip().lower()
    params = routed.get("params") or {}
    operation = str(params.get("operation") or "").strip()
    parameters = dict(params.get("parameters") or {})
    return engine, operation, parameters


def _seed_pcb_parameters_from_design(
    parameters: dict[str, Any], starting_design: dict[str, Any] | None
) -> dict[str, Any]:
    """Seed PCB generate params from a parsed KiCad board when fields missing."""
    if not isinstance(starting_design, dict) or starting_design.get("kind") != "kicad_pcb":
        return dict(parameters)
    seeded = dict(parameters)
    for key in ("width_mm", "height_mm", "thickness_mm"):
        if seeded.get(key) is None and starting_design.get(key) is not None:
            seeded[key] = starting_design[key]
    if not seeded.get("components") and starting_design.get("components"):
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
        seeded["components"] = components
    return seeded


def _design_template(routed, starting_design: dict[str, Any] | None = None):
    """Fixed CAD -> PCB -> firmware -> verify template.

    The routed engine decides where the template starts; the remaining steps
    are fixed. Output threading is real: the verification step consumes the
    PCB components the PCB step produced; datasheet facts come from the parts
    catalog.
    """
    engine, operation, parameters = _routed_call(routed)
    steps: list[dict[str, Any]] = []

    if engine == "cad":
        steps.append(
            _step(
                "cad_generate",
                "cad",
                operation or "generate",
                parameters
                or {
                    "type": "quadcopter_frame",
                    "parameters": {},
                    "outputs": ["stl", "glb", "json"],
                },
            )
        )
        pcb_depends = ["cad_generate"]
        pcb_parameters: dict[str, Any] = {
            "width_mm": 50.0,
            "height_mm": 40.0,
            "components": list(_DEFAULT_PCB_COMPONENTS),
        }
    else:
        # Explicit PCB request: start the fixed template at the PCB step.
        pcb_depends = []
        pcb_parameters = _seed_pcb_parameters_from_design(
            dict(parameters), starting_design
        )
        pcb_parameters.setdefault("width_mm", 50.0)
        pcb_parameters.setdefault("height_mm", 40.0)
        if not pcb_parameters.get("components"):
            pcb_parameters["components"] = list(_DEFAULT_PCB_COMPONENTS)

    steps.append(
        _step(
            "pcb_generate",
            "pcb",
            "generate" if engine != "pcb" else (operation or "generate"),
            pcb_parameters,
            depends_on=pcb_depends,
        )
    )

    steps.append(
        _step(
            "firmware_generate",
            "firmware",
            "generate",
            {
                "mcu": "ESP32-WROOM-32",
                "project_id": "design",
                "features": [],
                "pins": [],
            },
            depends_on=["pcb_generate"],
        )
    )

    steps.append(
        _step(
            "verification_verify",
            "verification",
            "verify",
            {
                # Real output threading: verify the components the PCB step
                # actually placed instead of fabricating a component list.
                "components": "{node:pcb_generate}.result.components",
            },
            depends_on=["firmware_generate"],
        )
    )
    return steps


def _single_engine_template(routed):
    engine, operation, parameters = _routed_call(routed)
    step_id = f"{engine}_{operation}" if engine and operation else "step_1"
    return [_step(step_id, engine, operation, parameters)]


def _piece_step_id(engine: str, operation: str, index: int, seen: dict[str, int]) -> str:
    base = f"{engine}_{operation}" if engine and operation else f"step_{index}"
    count = seen.get(base, 0) + 1
    seen[base] = count
    return base if count == 1 else f"{base}_{count}"


def _mixed_template(routed: dict[str, Any]) -> list[dict[str, Any]]:
    pieces = list(routed.get("pieces") or [])
    steps: list[dict[str, Any]] = []
    seen_ids: dict[str, int] = {}
    last_by_engine: dict[str, str] = {}
    all_step_ids: list[str] = []

    for index, piece in enumerate(pieces, start=1):
        engine = str(piece.get("engine") or "").strip().lower()
        params = piece.get("params") or {}
        operation = str(params.get("operation") or "").strip()
        parameters = dict(params.get("parameters") or {})
        step_id = _piece_step_id(engine, operation, index, seen_ids)

        depends_on: list[str] = []
        if engine == "firmware" and "pcb" in last_by_engine:
            depends_on = [last_by_engine["pcb"]]
        elif engine == "verification":
            depends_on = list(all_step_ids)

        # Thread verification to actual PCB components when PCB exists.
        if engine == "verification" and "pcb" in last_by_engine:
            parameters["components"] = "{node:" + last_by_engine["pcb"] + "}.result.components"

        steps.append(
            _step(
                step_id,
                engine,
                operation,
                parameters,
                depends_on=depends_on,
            )
        )
        last_by_engine[engine] = step_id
        all_step_ids.append(step_id)

    return steps


def plan_workflow(routed, starting_design: dict[str, Any] | None = None):
    """Return a deterministic workflow plan with steps and status.

    The planner is rule-based: it selects a fixed template from the routed
    engine. No LLM, no fabricated outputs.
    """
    engine = str((routed or {}).get("engine") or "").strip().lower()
    operation = str((((routed or {}).get("params") or {}).get("operation")) or "").strip().lower()

    if engine == "mixed":
        return {
            "template": "mixed_prompt",
            "steps": _mixed_template(routed),
            "unrouted": list((routed or {}).get("unrouted") or []),
        }

    # Parsed attachment inspections are single-engine facts, not full designs.
    if engine in _DESIGN_ENGINES and operation == "parse":
        return {
            "template": "single_engine",
            "steps": _single_engine_template(routed),
        }

    if engine in _DESIGN_ENGINES:
        return {
            "template": "cad_pcb_firmware_verify",
            "steps": _design_template(routed, starting_design=starting_design),
        }

    return {
        "template": "single_engine",
        "steps": _single_engine_template(routed),
    }
