"""One adapter from engine/job outputs to a complete :class:`DesignRecord`.

The builder never invents design contents. It maps fields engines actually
emit, preserves explicitly supplied record-side sections, derives BOM lines
from populated PCB components when no BOM was supplied, and leaves missing
sections absent. The same adapter backs the API route and workflow executor.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from src.engines.base import EngineResult
from src.engines.crosscheck.bom import bom_from_pcb
from src.engines.crosscheck.record import DesignRecord, build_record

REQUIRED_LIST_SECTIONS = ("holes", "connectors", "engine_checks")
REQUIRED_DICT_SECTIONS = ("pcb", "firmware", "enclosure")


def _result(job: Any) -> dict[str, Any]:
    if job is None:
        return {}
    if isinstance(job, EngineResult):
        return dict(job.result)
    if not isinstance(job, dict):
        return {}
    value: dict[str, Any] = job
    if isinstance(value.get("result"), dict):
        value = value["result"]
    if isinstance(value.get("engine_result"), dict):
        return dict(value["engine_result"])
    return dict(value)


def _operation(job: Any) -> str:
    if isinstance(job, EngineResult):
        return job.operation
    if isinstance(job, dict):
        return str(job.get("operation") or job.get("op") or "")
    return ""


def _success(job: Any) -> bool:
    if isinstance(job, EngineResult):
        return job.success
    if isinstance(job, dict):
        return bool(job.get("success", job.get("status") == "completed"))
    return False


def _validation_status(job: Any) -> str:
    validation = getattr(job, "validation", None)
    if validation is not None and getattr(validation, "status", None):
        return str(validation.status)
    if isinstance(job, dict):
        if isinstance(job.get("validation"), dict) and job["validation"].get("status"):
            return str(job["validation"]["status"])
        if job.get("status"):
            return str(job["status"])
    return "VALIDATED" if _success(job) else "FAILED"


def _pcb_design(pcb_result: Any) -> dict[str, Any] | None:
    result = _result(pcb_result)
    for key in ("design", "pcb"):
        if isinstance(result.get(key), dict):
            return deepcopy(result[key])
    if isinstance(result.get("components"), list):
        return deepcopy(result)
    return None


def _firmware_project(firmware_result: Any) -> dict[str, Any] | None:
    result = _result(firmware_result)
    if isinstance(result.get("project"), dict):
        return deepcopy(result["project"])
    if isinstance(result.get("firmware"), dict):
        return deepcopy(result["firmware"])
    if isinstance(result.get("mcu"), dict) or isinstance(result.get("pin_mappings"), list):
        return deepcopy(result)
    if result.get("mcu"):
        mcu_name = str(result["mcu"])
        return {
            "name": result.get("project_id", ""),
            "mcu": {"model": mcu_name, "pins": [], "peripherals": []},
            "has_mcu": True,
            "pin_mappings": result.get("pin_mappings", []),
            "requirements": result.get("requirements", []),
        }
    return None


def _cad_dimensions(cad_result: Any) -> dict[str, float | list[float]]:
    result = _result(cad_result)
    dimensions: dict[str, float | list[float]] = {}
    spec = result.get("spec") if isinstance(result.get("spec"), dict) else {}
    params = spec.get("parameters", {}) if isinstance(spec, dict) else {}
    if isinstance(params, dict):
        for key in ("length_mm", "width_mm", "height_mm", "thickness_mm", "overall_size"):
            if isinstance(params.get(key), (int, float)) and not isinstance(params.get(key), bool):
                dimensions[key] = float(params[key])
    box = result.get("bounding_box_mm")
    if isinstance(box, list) and len(box) == 2:
        try:
            lo = [float(v) for v in box[0]]
            hi = [float(v) for v in box[1]]
            if len(lo) == 3 and len(hi) == 3:
                dimensions["size_mm"] = [hi[i] - lo[i] for i in range(3)]
                dimensions["origin_mm"] = lo
        except (TypeError, ValueError):
            pass
    return dimensions


def _cad_enclosure(cad_result: Any) -> dict[str, Any] | None:
    result = _result(cad_result)
    for key in ("enclosure", "enclosure_spec"):
        if isinstance(result.get(key), dict):
            return deepcopy(result[key])
    dimensions = _cad_dimensions(cad_result)
    size = dimensions.get("size_mm")
    if isinstance(size, list) and len(size) == 3:
        origin = dimensions.get("origin_mm", [0.0, 0.0, 0.0])
        return {
            "cavity_mm": {
                "width_mm": size[0],
                "height_mm": size[1],
                "depth_mm": size[2],
                "origin_mm": {"x": origin[0], "y": origin[1]},
            }
        }
    return None


def build_design_record(
    record_id: str,
    jobs: list[Any],
    *,
    holes: list[dict[str, Any]] | None = None,
    connectors: list[dict[str, Any]] | None = None,
    enclosure: dict[str, Any] | None = None,
    bom: dict[str, Any] | None = None,
    power: dict[str, Any] | None = None,
    engine_checks: list[dict[str, Any]] | None = None,
    extra_sections: dict[str, Any] | None = None,
) -> DesignRecord:
    """Map CAD, PCB, firmware and artifact/job outputs into one record.

    ``jobs`` accepts :class:`EngineResult`, JobManager/ToolResponse dicts,
    and Router ``execute_simple`` envelopes. Explicit record-side sections
    override anything derived from engine output. Unknown output keys are
    ignored; nothing is synthesized except BOM lines derived verbatim from
    populated PCB components when ``bom`` was not supplied.
    """
    cad_result: Any = None
    pcb_result: Any = None
    firmware_result: Any = None
    for job in jobs:
        if isinstance(job, EngineResult):
            engine = job.engine
        elif isinstance(job, dict):
            engine = str(job.get("engine") or job.get("engine_name") or job.get("type") or "")
        else:
            engine = ""
        if engine == "cad" and cad_result is None:
            cad_result = job
        elif engine == "pcb" and pcb_result is None:
            pcb_result = job
        elif engine in ("firmware", "fw") and firmware_result is None:
            firmware_result = job

    pcb = _pcb_design(pcb_result)
    firmware = _firmware_project(firmware_result)

    cad_output = _result(cad_result)
    cad_holes = cad_output.get("mounting_holes") or cad_output.get("holes") or []
    if holes is not None:
        chosen_holes = holes
    elif isinstance(cad_holes, list):
        chosen_holes = cad_holes
    else:
        chosen_holes = []

    if connectors is not None:
        chosen_connectors = connectors
    elif isinstance(cad_output.get("connectors"), list):
        chosen_connectors = cad_output["connectors"]
    else:
        chosen_connectors = []

    chosen_enclosure = enclosure if enclosure is not None else _cad_enclosure(cad_result)
    chosen_bom = bom
    if chosen_bom is None and pcb and pcb.get("components"):
        chosen_bom = bom_from_pcb(pcb)

    checks = engine_checks
    if checks is None:
        checks = []
        for job in jobs:
            if isinstance(job, EngineResult):
                engine = job.engine
            elif isinstance(job, dict):
                engine = str(job.get("engine") or job.get("engine_name") or "")
            else:
                engine = ""
            operation = _operation(job)
            if not engine:
                continue
            checks.append(
                {
                    "artifact": engine,
                    "op": operation or "execute",
                    "status": _validation_status(job),
                    **(
                        {
                            "detail": "; ".join(
                                str(error.get("message", error)) if isinstance(error, dict) else str(error)
                                for error in job.errors
                            )
                        }
                        if isinstance(job, EngineResult) and job.errors
                        else {}
                    ),
                }
            )

    fields: dict[str, Any] = {
        "pcb": pcb,
        "firmware": firmware,
        "holes": chosen_holes,
        "connectors": chosen_connectors,
        "enclosure": chosen_enclosure,
        "bom": chosen_bom,
        "power": power,
        "engine_checks": checks,
    }
    if extra_sections:
        fields.update(extra_sections)
    return build_record(record_id, **fields)


# Kept explicit for callers that want to show exactly what is mapped.
ENGINE_TO_RECORD_MAP: dict[str, dict[str, str]] = {
    "cad": {
        "dimensions": "CAD spec + bounding_box_mm -> enclosure.cavity_mm when no enclosure is supplied",
        "mounting_holes": "mounting_holes/holes -> holes",
        "connectors": "connectors -> connectors",
        "enclosure": "enclosure/enclosure_spec -> enclosure",
    },
    "pcb": {
        "board_size": "design.board.width_mm/height_mm/thickness_mm (or board_*_mm) -> pcb.board",
        "parts": "design.components -> pcb.components",
        "nets": "design.nets -> pcb.nets; pin connections stay in component.pins[].net",
    },
    "firmware": {
        "pins": "project.pin_mappings -> firmware.pin_mappings; project.mcu.pins -> firmware.mcu.pins",
        "peripherals": "project.mcu.peripherals + project.requirements -> firmware.mcu.peripherals + firmware.requirements",
    },
}
