"""Rule-based workflow planner (no LLM).

Builds fixed, deterministic templates from a routed prompt. Each step carries
an id, engine, operation, parameters, dependencies and a status. Dependencies
express output threading between steps; where the shapes are compatible a
parameter value uses the workflow executor's `{node:<id>}.<path>` reference so
a step consumes the previous step's real output instead of a fabricated one.
"""

from __future__ import annotations

import re
from typing import Any

from src.core.errors import RequestValidationError


class WorkflowPlanError(RequestValidationError, ValueError):
    """Raised when a workflow plan violates structural or context rules."""


class FirmwareContextError(WorkflowPlanError):
    """Raised when a workflow firmware step lacks required board/PCB context."""


_NODE_REF_RE = re.compile(r"\{node:([^}]+)\}\.[A-Za-z0-9_.]+")
_BOARD_CONTEXT_KEYS = ("mcu", "board", "board_id", "project", "pins")


def _extract_node_references(value: Any) -> list[str]:
    """Collect distinct `{node:<id>}.<path>` target node IDs in encounter order."""
    found: list[str] = []
    if isinstance(value, str):
        for match in _NODE_REF_RE.finditer(value):
            node_id = match.group(1)
            if node_id not in found:
                found.append(node_id)
        return found
    if isinstance(value, dict):
        for item in value.values():
            for node_id in _extract_node_references(item):
                if node_id not in found:
                    found.append(node_id)
        return found
    if isinstance(value, (list, tuple)):
        for item in value:
            for node_id in _extract_node_references(item):
                if node_id not in found:
                    found.append(node_id)
        return found
    return found


def _finalize_step_dependencies(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Derive explicit dependencies from `{node:...}` refs and verify DAG order.

    Every `{node:<id>}.<path>` parameter reference MUST correspond to an
    explicit upstream edge in `depends_on` so templates cannot depend on
    implicit transitive chains alone.
    """
    seen_ids: set[str] = set()
    for step in steps:
        step_id = str(step.get("id") or "")
        if not step_id or step_id in seen_ids:
            raise WorkflowPlanError(
                f"Duplicate or empty workflow step id '{step_id}'",
                details={"step_id": step_id},
            )
        explicit = [str(dep) for dep in (step.get("depends_on") or [])]
        referenced = _extract_node_references(step.get("parameters"))
        merged = list(dict.fromkeys([*explicit, *referenced]))
        for dep in merged:
            if dep == step_id or dep not in seen_ids:
                raise WorkflowPlanError(
                    f"Step '{step_id}' depends on '{dep}', which is not an upstream step",
                    details={"step_id": step_id, "dependency": dep},
                )
        step["depends_on"] = merged
        seen_ids.add(step_id)
    return steps


def validate_plan_dependencies(steps: list[dict[str, Any]]) -> None:
    """Assert every `{node:id}.<path>` parameter reference is in `depends_on`
    and every declared dependency precedes the consuming step."""
    seen_ids: set[str] = set()
    for step in steps:
        step_id = str(step.get("id") or "")
        deps = list(step.get("depends_on") or [])
        for dep in deps:
            if dep == step_id or dep not in seen_ids:
                raise WorkflowPlanError(
                    f"Step '{step_id}' declares invalid dependency '{dep}'",
                    details={"step_id": step_id, "dependency": dep},
                )
        for ref_id in _extract_node_references(step.get("parameters")):
            if ref_id not in deps:
                raise WorkflowPlanError(
                    f"Step '{step_id}' references '{{node:{ref_id}}}' without declaring '{ref_id}' in depends_on",
                    details={"step_id": step_id, "reference": ref_id, "depends_on": deps},
                )
        seen_ids.add(step_id)


def _has_explicit_board_context(parameters: dict[str, Any]) -> bool:
    return any(
        parameters.get(key) not in (None, "", [], {})
        for key in _BOARD_CONTEXT_KEYS
    )

# Engines that form the fixed design template: CAD -> PCB -> firmware -> verify.
_DESIGN_ENGINES = frozenset({"cad", "pcb"})

# Firmware intent in routed input: an explicit firmware parameter block, or
# prompt text (when a caller preserves it) asking for firmware. A bare MCU
# part name in PCB components is NOT firmware intent on its own.
_FIRMWARE_TEXT_RE = re.compile(
    r"\b(firmware|microcontroller\s+(?:code|project|program)|embedded\s+(?:code|software|program))\b",
    re.IGNORECASE,
)
_FIRMWARE_PARAM_KEYS = ("mcu", "project_id", "features", "pins")
_MCU_ALIASES = {
    "esp32": "ESP32-WROOM-32",
    "esp32-wroom-32": "ESP32-WROOM-32",
    "stm32f401re": "STM32F401RE",
    "rp2040": "RP2040",
}


def _firmware_request(routed, parameters, pcb_parameters):
    """Return firmware params if the routed input actually asks for firmware.

    Sources, in order: a nested ``firmware`` dict or firmware keys in the
    routed parameters, firmware keys at the top level of ``routed``, or
    firmware-intent text preserved on ``routed``. ``mcu``/``project_id``
    are derived from that input (MCU aliases matched against the PCB
    components the user specified). Returns None when no firmware was
    requested — CAD/PCB-only plans must not silently invent firmware.
    Raises ValueError when firmware was requested but no MCU is derivable.
    """
    requested: dict[str, Any] = {}
    nested = parameters.get("firmware") if isinstance(parameters, dict) else None
    if isinstance(nested, dict):
        requested.update(nested)
    if isinstance(routed, dict):
        top = routed.get("firmware")
        if isinstance(top, dict):
            requested.update(top)
        for key in _FIRMWARE_PARAM_KEYS:
            if isinstance(parameters, dict) and parameters.get(key) is not None and key not in requested:
                requested[key] = parameters[key]
        # An explicit routed firmware operation/piece is also intent.
        text = str(routed.get("text") or routed.get("prompt") or "")
    else:
        text = ""
    if not requested and not _FIRMWARE_TEXT_RE.search(text):
        return None

    mcu = requested.get("mcu")
    if not mcu:
        haystacks = [text]
        for comp in (pcb_parameters or {}).get("components") or []:
            if isinstance(comp, dict):
                haystacks.append(str(comp.get("part") or comp.get("name") or ""))
        joined = " ".join(haystacks).lower()
        for alias, canonical in _MCU_ALIASES.items():
            if alias in joined:
                mcu = canonical
                break
    if not mcu:
        raise ValueError(
            "firmware step requested but no MCU could be derived from the "
            "routed firmware parameters or PCB components; provide 'mcu'"
        )
    project_id = requested.get("project_id") or requested.get("name") or "design"
    return {
        "mcu": _MCU_ALIASES.get(str(mcu).lower(), mcu),
        "project_id": project_id,
        "features": list(requested.get("features") or []),
        "pins": list(requested.get("pins") or []),
    }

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

    # QA-007.1: firmware is conditional. Only include it when the routed
    # input actually asks for firmware, with parameters derived from that
    # input — never a hardcoded ESP32 step for every design plan.
    # Derive the MCU only from components the user actually specified, never
    # from the planner's default PCB components.
    firmware_params = _firmware_request(
        routed,
        parameters,
        {"components": (parameters or {}).get("components") or []},
    )
    verify_depends = ["pcb_generate"]
    if firmware_params is not None:
        steps.append(
            _step(
                "firmware_generate",
                "firmware",
                "generate",
                firmware_params,
                depends_on=["pcb_generate"],
            )
        )
        verify_depends = ["firmware_generate"]

    steps.append(
        _step(
            "verification_verify",
            "verification",
            "verify",
            {
                # Real output threading: verify the components the PCB step
                # actually placed instead of fabricating a component list.
                # Dependency on pcb_generate is derived uniformly alongside
                # any explicit edges by _finalize_step_dependencies.
                "components": "{node:pcb_generate}.result.components",
            },
            depends_on=verify_depends,
        )
    )
    return _finalize_step_dependencies(steps)


def _single_engine_template(routed):
    engine, operation, parameters = _routed_call(routed)
    step_id = f"{engine}_{operation}" if engine and operation else "step_1"
    return _finalize_step_dependencies([_step(step_id, engine, operation, parameters)])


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
        if engine == "firmware":
            if "pcb" in last_by_engine:
                depends_on = [last_by_engine["pcb"]]
            elif not _has_explicit_board_context(parameters):
                raise FirmwareContextError(
                    "Firmware step in mixed workflow requires an upstream 'pcb' step "
                    "or explicit board parameters ('mcu', 'board', 'board_id', "
                    "'project', or 'pins'); missing board context",
                    details={
                        "step_id": step_id,
                        "engine": "firmware",
                        "operation": operation,
                        "required_any_of": ["upstream pcb step", *_BOARD_CONTEXT_KEYS],
                    },
                )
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

    return _finalize_step_dependencies(steps)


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
