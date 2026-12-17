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

# Datasheet entries keyed by part type, used by VerificationEngine._definition_for()
# when part_definitions are supplied. Values taken from the repo (parts.json
# bom_package / PCB footprint definitions). Omitted values are intentional:
# the verification report will note which checks could not be run.
_PART_DEFINITIONS: dict[str, Any] = {
    "esp32": {
        "datasheet": {
            "package": "breakout",  # parts.json p-mcu-001 bom_package
        }
    },
    "regulator": {
        "datasheet": {
            "package": "TO-220",  # parts.json p-power-002 bom_package (7805 regulator)
        }
    },
}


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


def _design_template(routed):
    """Fixed CAD -> PCB -> firmware -> verify template.

    The routed engine decides where the template starts; the remaining steps
    are fixed. Output threading is real: the verification step consumes the
    PCB components the PCB step produced, and includes part_definitions
    so the verification engine can find datasheet data.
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
        pcb_parameters = dict(parameters)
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
                # Supply part_definitions so the verification engine can
                # resolve datasheet data for the parts the PCB places.
                "part_definitions": _PART_DEFINITIONS,
            },
            depends_on=["firmware_generate"],
        )
    )
    return steps


def _single_engine_template(routed):
    engine, operation, parameters = _routed_call(routed)
    step_id = f"{engine}_{operation}" if engine and operation else "step_1"
    return [_step(step_id, engine, operation, parameters)]


def plan_workflow(routed):
    """Return a deterministic workflow plan with steps and status.

    The planner is rule-based: it selects a fixed template from the routed
    engine. No LLM, no fabricated outputs.
    """
    engine = str((routed or {}).get("engine") or "").strip().lower()

    if engine in _DESIGN_ENGINES:
        return {
            "template": "cad_pcb_firmware_verify",
            "steps": _design_template(routed),
        }

    return {
        "template": "single_engine",
        "steps": _single_engine_template(routed),
    }
