"""Rule-based /run orchestration: router -> planner -> engines -> verification.

No LLM: ``route_prompt`` picks the engine + params with keyword rules,
``plan_workflow`` selects a fixed template, and each step runs through the job
manager (the same tracked execution path as the typed engine endpoints).
Dependencies short-circuit truthfully and ``{node:<id>}.<path>`` references
thread real upstream outputs into downstream parameters.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from src.artifacts.manager import artifact_manager
from src.core.errors import (
    ArtifactNotFoundError,
    RequestValidationError,
    TrinityError,
)
from src.intelligence.intent_planner import llm_parse_intent_and_plan
from src.jobs.manager import job_manager

_REFERENCE_RE = re.compile(r"\{node:([^}]+)\}\.([A-Za-z0-9_.]+)")

ATTACHMENT_TEXT_SUFFIXES = frozenset({"md", "markdown", "txt"})
ATTACHMENT_PDF_SUFFIXES = frozenset({"pdf"})
ATTACHMENT_IMAGE_SUFFIXES = frozenset({"jpeg", "jpg", "png"})
ATTACHMENT_CAD_SUFFIXES = frozenset({"step", "stp", "stl"})
ATTACHMENT_KICAD_PCB_SUFFIXES = frozenset({"kicad_pcb"})
ATTACHMENT_GERBER_SUFFIXES = frozenset({"gtl", "gbl", "gts", "gbs", "gto", "gko"})
ATTACHMENT_DRILL_SUFFIXES = frozenset({"drl"})
ATTACHMENT_PCB_SUFFIXES = (
    ATTACHMENT_KICAD_PCB_SUFFIXES
    | ATTACHMENT_GERBER_SUFFIXES
    | ATTACHMENT_DRILL_SUFFIXES
)
_GERBER_LAYER_ORDER = (
    "F.Cu",
    "B.Cu",
    "F.Mask",
    "B.Mask",
    "F.SilkS",
    "Edge.Cuts",
    "drill",
)
_ATTACHMENT_REFERENCE_RE = re.compile(
    r"\b(?:use|using|from|based\s+on)\b[^.?!\n]{0,60}"
    r"\b(?:attached|attachment|attachments|uploaded|file|files)\b",
    re.IGNORECASE,
)


def _prompt_requests_attachment(prompt: str) -> bool:
    """True when the prompt asks to use the attached/uploaded file."""
    return bool(_ATTACHMENT_REFERENCE_RE.search(prompt or ""))


def _format_number(value: Any) -> str:
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return str(value)


def _lookup(results: dict[str, dict[str, Any]], node_id: str, path: str) -> Any:
    """Walk a completed upstream step's real result along a dotted path."""
    upstream = results.get(node_id)
    if upstream is None or upstream.get("status") != "completed":
        raise RequestValidationError(
            f"Parameter references node '{node_id}' which did not complete"
        )
    if path.startswith("result."):
        path = path[len("result.") :]
    current: Any = upstream.get("result", {})
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            raise RequestValidationError(
                f"Node '{node_id}' result has no '{path}'"
            )
    return current


def _resolve_value(value: Any, results: dict[str, dict[str, Any]]) -> Any:
    """Substitute ``{node:<id>}.<path>`` references inside a parameter value."""
    if not isinstance(value, str):
        return value
    matches = list(_REFERENCE_RE.finditer(value))
    if not matches:
        return value
    if len(matches) == 1 and matches[0].span() == (0, len(value)):
        return _lookup(results, matches[0].group(1).strip(), matches[0].group(2))
    resolved: Any = value
    for match in matches:
        found = _lookup(results, match.group(1).strip(), match.group(2))
        resolved = resolved.replace(match.group(0), str(found))
    return resolved


def _resolve_parameters(
    parameters: dict[str, Any], results: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    return {key: _resolve_value(value, results) for key, value in parameters.items()}


def _step_record(
    step: dict[str, Any],
    *,
    status: str,
    parameters: dict[str, Any] | None = None,
    job_id: str = "",
    result: dict[str, Any] | None = None,
    artifacts: list[dict[str, Any]] | None = None,
    validation: dict[str, Any] | None = None,
    errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": str(step["id"]),
        "engine": str(step["engine"]),
        "operation": str(step["operation"]),
        "depends_on": list(step.get("depends_on") or []),
        "status": status,
        "job_id": job_id,
        "parameters": parameters if parameters is not None else {},
        "result": result if result is not None else {},
        "artifacts": artifacts if artifacts is not None else [],
        "validation": validation,
        "errors": errors if errors is not None else [],
    }


def _result_detail(step: dict[str, Any]) -> str:
    """Short deterministic description derived only from the real result."""
    result = step.get("result") or {}
    engine = step["engine"]
    operation = step["operation"]

    if engine == "math":
        if operation == "solve":
            return f"{result.get('solved_for')} = {result.get('result')}"
        return f"= {result.get('result')}"
    if engine == "verification":
        verified = result.get("verified_count", 0)
        total = result.get("total_components", 0)
        detail = f"{verified}/{total} verified"
        unverified = [
            item for item in (result.get("unverified") or []) if isinstance(item, dict)
        ]
        if unverified:
            reasons = "; ".join(
                f"{item.get('ref')} ({item.get('part_type')}): {item.get('reason')}"
                for item in unverified
            )
            detail = f"{detail}; unverified: {reasons}"
        return detail
    if engine == "research" and operation == "search":
        return (
            f"{result.get('hit_count', 0)} hits from "
            f"{result.get('total_documents', 0)} documents "
            f"({result.get('corpus', '?')})"
        )
    if engine == "cad" and result.get("triangle_count") is not None:
        return f"{result.get('triangle_count')} triangles"
    if engine == "pcb" and result.get("component_count") is not None:
        return f"{result.get('component_count')} components placed"
    if engine == "firmware" and result.get("mcu"):
        return f"mcu {result.get('mcu')}"
    if engine == "literature" and operation == "query":
        return str(result.get("answer") or "")[:200]
    if engine == "robotics":
        if result.get("joint_count") is not None:
            return f"{result.get('joint_count')} joints"
        if result.get("sample_count") is not None:
            return f"{result.get('sample_count')} samples"
    return ""


def _step_line(step: dict[str, Any]) -> str:
    label = f"{step['id']} ({step['engine']}.{step['operation']})"
    status = step["status"]
    if status != "completed":
        detail = ""
        errors = step.get("errors") or []
        if errors:
            detail = str(errors[0].get("message") or errors[0].get("code") or "")
        if not detail:
            detail = _result_detail(step)
        if not detail:
            validation = step.get("validation") or {}
            detail = str(validation.get("status") or "failed")
        if status == "queued":
            detail = detail or "blocked by an upstream step"
        return f"- {label}: {status} — {detail}"
    detail = _result_detail(step)
    suffix = f" — {detail}" if detail else ""
    return f"- {label}: completed{suffix}"


def _collect_docs(step_outputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collect real document-like outputs from the completed steps."""
    docs: list[dict[str, Any]] = []
    for step in step_outputs:
        engine = step["engine"]
        operation = step["operation"]
        result = step.get("result") or {}
        if engine == "research" and operation == "search":
            for hit in result.get("hits") or []:
                if isinstance(hit, dict):
                    docs.append(
                        {"kind": "research_hit", "step_id": step["id"], **hit}
                    )
        elif engine == "literature" and operation == "query":
            answer_text = str(result.get("answer") or "")
            if answer_text and not result.get("not_found"):
                docs.append(
                    {
                        "kind": "literature_answer",
                        "step_id": step["id"],
                        "text": answer_text,
                    }
                )
            for source in result.get("sources") or []:
                if isinstance(source, dict):
                    docs.append(
                        {"kind": "literature_source", "step_id": step["id"], **source}
                    )
        elif engine == "vision" and operation == "document_parse":
            document = result.get("document")
            if isinstance(document, dict):
                input_info = result.get("input") or {}
                docs.append(
                    {
                        "kind": "document_parse",
                        "step_id": step["id"],
                        "path": input_info.get("path", ""),
                        "format": document.get("format", ""),
                        "page_count": document.get("page_count", 0),
                        "text": document.get("text", ""),
                        "truncated": document.get("truncated", False),
                    }
                )
    return docs


async def _execute_engine(
    engine: str, operation: str, parameters: dict[str, Any]
) -> dict[str, Any]:
    """Execute one step on the tracked job path.

    Every registry engine runs through the job manager. Literature is backed
    by the shared RagPipeline helpers rather than a registry engine (matching
    POST /api/engines/literature), so it is called directly.
    """
    if engine == "literature":
        from src.rag.literature import literature_ingest, literature_query

        try:
            if operation == "ingest":
                result = await asyncio.to_thread(literature_ingest, parameters)
            else:
                result = await asyncio.to_thread(literature_query, parameters)
        except RequestValidationError as exc:
            return {
                "success": False,
                "job_id": "",
                "result": {},
                "artifacts": [],
                "validation": None,
                "errors": [exc.to_dict()],
            }
        return {
            "success": True,
            "job_id": "",
            "result": result,
            "artifacts": [],
            "validation": None,
            "errors": [],
        }
    return await asyncio.to_thread(
        job_manager.run_sync, engine, operation, parameters
    )


def _first_error_code(envelope: dict[str, Any]) -> str:
    errors = envelope.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        return str(errors[0].get("code") or "")
    return ""


def _attachment_error_text(envelope: dict[str, Any]) -> str:
    errors = envelope.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        code = str(errors[0].get("code") or "")
        message = str(errors[0].get("message") or "")
        if code and message:
            return f"{code}: {message}"
        return message or code or "unknown error"
    return "unknown error"


def _attachment_errors(
    envelope: dict[str, Any], *, artifact_id: str, engine: str, operation: str
) -> list[dict[str, Any]]:
    """Copy an engine failure onto the run errors with attachment provenance."""
    raw = envelope.get("errors")
    out: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for error in raw:
            if isinstance(error, dict):
                out.append(
                    {
                        **error,
                        "artifact_id": artifact_id,
                        "engine": engine,
                        "operation": operation,
                    }
                )
    if not out:
        out.append(
            {
                "code": "engine_execution_error",
                "message": (
                    f"{engine}/{operation} failed for attachment '{artifact_id}'"
                ),
                "details": {
                    "artifact_id": artifact_id,
                    "engine": engine,
                    "operation": operation,
                },
            }
        )
    return out


async def _process_attachments(
    attachment_ids: list[str] | None,
) -> tuple[list[str], list[dict[str, Any]], dict[str, Any] | None]:
    """Inspect every stored attachment id and return lines, errors + design.

    Text attachments go into the shared RAG index; images run both vision
    operations (reporting native-only refusals truthfully); PDFs are parsed
    only when the existing vision engine has its PDF extractor; CAD STEP/STL
    files parse through the kernel-gated CAD engine; KiCad boards, Gerber
    layers and Excellon drills parse through the PCB engine. Everything else
    remains stored and is reported as ``not parsed``.

    ``starting_design`` is the highest-precedence parsed design attachment
    (KiCad PCB > Gerber/drill set > CAD) and is only handed to the planner
    when the prompt asks to use the attachment.
    """
    lines: list[str] = []
    errors: list[dict[str, Any]] = []
    design_candidates: dict[str, dict[str, Any]] = {}
    gerber_files: list[dict[str, Any]] = []
    if not attachment_ids:
        return lines, errors, None

    for raw_id in attachment_ids:
        aid = str(raw_id).strip()
        if not aid:
            lines.append("- (empty id): not parsed — attachment id is empty")
            continue
        try:
            ref = await asyncio.to_thread(artifact_manager.get, aid)
        except ArtifactNotFoundError:
            lines.append(f"- {aid}: not parsed — no stored artifact with that id")
            continue
        path = Path(ref.path)
        if not path.is_file():
            lines.append(f"- {aid}: not parsed — stored artifact file is missing")
            continue
        suffix = path.suffix.lower().lstrip(".")

        if suffix in ATTACHMENT_TEXT_SUFFIXES:
            try:
                text = await asyncio.to_thread(path.read_text, encoding="utf-8")
            except UnicodeDecodeError:
                lines.append(f"- {aid}: not parsed — file is not valid UTF-8 text")
                continue
            except OSError as exc:
                lines.append(f"- {aid}: not parsed — could not read file: {exc}")
                continue
            if not text.strip():
                lines.append(f"- {aid}: not parsed — text file is empty")
                continue
            envelope = await _execute_engine(
                "literature",
                "ingest",
                {
                    "documents": [
                        {
                            "id": aid,
                            "text": text,
                            "source": path.name,
                            "page": 1,
                        }
                    ]
                },
            )
            if envelope.get("success"):
                lines.append(f"- {aid}: parsed by literature/ingest")
                continue
            errors.extend(
                _attachment_errors(
                    envelope,
                    artifact_id=aid,
                    engine="literature",
                    operation="ingest",
                )
            )
            lines.append(
                f"- {aid}: not parsed — {_attachment_error_text(envelope)}"
            )
            continue

        if suffix in ATTACHMENT_PDF_SUFFIXES:
            # document_parse is implemented by the Python vision engine (pypdf).
            # Native vision advertises no PDF op, so call the Python engine
            # directly; it refuses with capability_unavailable when pypdf is
            # absent instead of inventing text.
            from src.engines.vision.engine import VisionEngine

            try:
                parsed_result = await asyncio.to_thread(
                    VisionEngine().execute,
                    "document_parse",
                    {"artifact_id": aid},
                )
                parsed = {"success": True, "result": parsed_result.result}
            except TrinityError as exc:
                parsed = {"success": False, "errors": [exc.to_dict()]}
            if not parsed.get("success"):
                errors.extend(
                    _attachment_errors(
                        parsed,
                        artifact_id=aid,
                        engine="vision",
                        operation="document_parse",
                    )
                )
                lines.append(
                    f"- {aid}: not parsed — {_attachment_error_text(parsed)}"
                )
                continue
            result = parsed.get("result") or {}
            document = result.get("document") or {}
            text = str(document.get("text") or "")
            if not text.strip():
                message = str(
                    result.get("message")
                    or "no extractable text; OCR is native-only"
                )
                lines.append(f"- {aid}: not parsed — {message}")
                continue
            ingested = await _execute_engine(
                "literature",
                "ingest",
                {
                    "documents": [
                        {
                            "id": aid,
                            "text": text,
                            "source": path.name,
                            "page": 1,
                        }
                    ]
                },
            )
            if ingested.get("success"):
                lines.append(f"- {aid}: parsed by vision/document_parse")
                continue
            errors.extend(
                _attachment_errors(
                    ingested,
                    artifact_id=aid,
                    engine="literature",
                    operation="ingest",
                )
            )
            lines.append(
                f"- {aid}: parsed by vision/document_parse; RAG ingest failed — "
                f"{_attachment_error_text(ingested)}"
            )
            continue

        if suffix in ATTACHMENT_IMAGE_SUFFIXES:
            inspect_env = await _execute_engine(
                "vision", "image_inspect", {"artifact_id": aid}
            )
            stats_env = await _execute_engine(
                "vision", "image_stats", {"artifact_id": aid}
            )
            inspect_ok = bool(inspect_env.get("success"))
            stats_ok = bool(stats_env.get("success"))
            if not inspect_ok:
                errors.extend(
                    _attachment_errors(
                        inspect_env,
                        artifact_id=aid,
                        engine="vision",
                        operation="image_inspect",
                    )
                )
            if not stats_ok:
                errors.extend(
                    _attachment_errors(
                        stats_env,
                        artifact_id=aid,
                        engine="vision",
                        operation="image_stats",
                    )
                )
            stats_detail = _attachment_error_text(stats_env)
            if stats_ok:
                stats_note = "vision/image_stats completed"
            elif _first_error_code(stats_env) == "capability_unavailable":
                stats_note = (
                    "vision/image_stats unavailable "
                    f"(needs native engine; {stats_detail})"
                )
            else:
                stats_note = f"vision/image_stats failed ({stats_detail})"
            if inspect_ok:
                lines.append(
                    f"- {aid}: parsed by vision/image_inspect; {stats_note}"
                )
            else:
                inspect_detail = _attachment_error_text(inspect_env)
                lines.append(
                    f"- {aid}: not parsed — vision/image_inspect failed "
                    f"({inspect_detail}); {stats_note}"
                )
            continue

        if suffix in ATTACHMENT_CAD_SUFFIXES:
            from src.engines.cad.engine import CADEngine

            try:
                cad_result = await asyncio.to_thread(
                    CADEngine().execute, "parse", {"artifact_id": aid}
                )
                parsed = {"success": True, "result": cad_result.result}
            except TrinityError as exc:
                parsed = {"success": False, "errors": [exc.to_dict()]}
            if not parsed.get("success"):
                errors.extend(
                    _attachment_errors(
                        parsed,
                        artifact_id=aid,
                        engine="cad",
                        operation="parse",
                    )
                )
                if _first_error_code(parsed) == "capability_unavailable":
                    lines.append(
                        f"- {aid}: not parsed — needs CAD kernel "
                        f"(OpenCascade/OCP) ({_attachment_error_text(parsed)})"
                    )
                else:
                    lines.append(
                        f"- {aid}: not parsed — {_attachment_error_text(parsed)}"
                    )
                continue
            data = dict(parsed.get("result") or {})
            fmt = str(data.get("format") or suffix)
            size = data.get("size_mm") or {}
            bbox = data.get("bounding_box_mm") or {}
            bbox_min = ", ".join(
                _format_number(value) for value in (bbox.get("min") or [])
            )
            bbox_max = ", ".join(
                _format_number(value) for value in (bbox.get("max") or [])
            )
            counts = (
                f"{data.get('solid_count', 0)} solid(s), "
                f"{data.get('shell_count', 0)} shell(s), "
                f"{data.get('face_count', 0)} faces"
            )
            if fmt == "stl" and data.get("triangle_count") is not None:
                counts += f", {data.get('triangle_count')} triangles"
            lines.append(
                f"- {aid}: parsed by cad/parse — {fmt.upper()} "
                f"{_format_number(size.get('x'))} x "
                f"{_format_number(size.get('y'))} x "
                f"{_format_number(size.get('z'))} mm; bounding box "
                f"({bbox_min}) to ({bbox_max}) mm; {counts}; "
                f"kernel {data.get('kernel')}"
            )
            design_candidates.setdefault(
                "cad", {"kind": "cad", "artifact_id": aid, **data}
            )
            continue

        if suffix in ATTACHMENT_PCB_SUFFIXES:
            from src.engines.pcb import PcbEngine

            try:
                pcb_result = await asyncio.to_thread(
                    PcbEngine().execute, "parse", {"artifact_id": aid}
                )
                parsed = {"success": True, "result": pcb_result.result}
            except TrinityError as exc:
                parsed = {"success": False, "errors": [exc.to_dict()]}
            if not parsed.get("success"):
                errors.extend(
                    _attachment_errors(
                        parsed,
                        artifact_id=aid,
                        engine="pcb",
                        operation="parse",
                    )
                )
                lines.append(
                    f"- {aid}: not parsed — {_attachment_error_text(parsed)}"
                )
                continue
            data = dict(parsed.get("result") or {})
            fmt = str(data.get("format") or "")
            if fmt == "kicad_pcb":
                components = data.get("components") or []
                component_parts: list[str] = []
                for component in components:
                    nets = ", ".join(
                        str(net) for net in (component.get("nets") or [])
                    ) or "no nets"
                    component_parts.append(
                        f"{component.get('ref')}="
                        f"{component.get('value') or component.get('part')} "
                        f"@ {_format_number(component.get('x_mm'))},"
                        f"{_format_number(component.get('y_mm'))} mm [{nets}]"
                    )
                thickness_text = (
                    f", {_format_number(data.get('thickness_mm'))} mm thick"
                    if data.get("thickness_mm") is not None
                    else ""
                )
                net_names = ", ".join(
                    str(name) for name in (data.get("net_names") or [])
                ) or "none"
                detail = (
                    f"KiCad PCB {_format_number(data.get('width_mm'))} x "
                    f"{_format_number(data.get('height_mm'))} mm"
                    f"{thickness_text}; {len(components)} components"
                )
                if component_parts:
                    detail += f" ({'; '.join(component_parts)})"
                detail += (
                    f"; {data.get('net_count', len(data.get('nets') or []))} "
                    f"nets: {net_names}"
                )
                lines.append(f"- {aid}: parsed by pcb/parse — {detail}")
                design_candidates.setdefault(
                    "kicad_pcb",
                    {"kind": "kicad_pcb", "artifact_id": aid, **data},
                )
            elif fmt == "gerber":
                detail = (
                    f"Gerber {data.get('layer')} "
                    f"{_format_number(data.get('width_mm'))} x "
                    f"{_format_number(data.get('height_mm'))} mm, "
                    f"{data.get('coordinate_count', 0)} coordinates "
                    f"({data.get('units')})"
                )
                lines.append(f"- {aid}: parsed by pcb/parse — {detail}")
                gerber_files.append({"artifact_id": aid, **data})
            elif fmt == "drill":
                tools_text = ", ".join(
                    f"{tool.get('tool')}="
                    f"{_format_number(tool.get('diameter_mm'))} mm"
                    for tool in (data.get("tools") or [])
                ) or "none"
                detail = (
                    f"Excellon drill {data.get('hole_count', 0)} holes in "
                    f"{_format_number(data.get('width_mm'))} x "
                    f"{_format_number(data.get('height_mm'))} mm, "
                    f"{data.get('tool_count', 0)} tools: {tools_text} "
                    f"({data.get('units')})"
                )
                lines.append(f"- {aid}: parsed by pcb/parse — {detail}")
                gerber_files.append({"artifact_id": aid, **data})
            else:
                lines.append(
                    f"- {aid}: parsed by pcb/parse — {fmt or suffix} file"
                )
            continue

        label = f"'.{suffix}'" if suffix else "a file without an extension"
        lines.append(
            f"- {aid}: not parsed — no parser for {label} attachments; "
            "stored only"
        )

    if gerber_files:
        layers = [
            layer
            for layer in _GERBER_LAYER_ORDER
            if any(item.get("layer") == layer for item in gerber_files)
        ]
        edge_files = [
            item for item in gerber_files if item.get("layer") == "Edge.Cuts"
        ]
        extent_files = edge_files or gerber_files
        boxes = [
            item.get("bounding_box_mm") or {} for item in extent_files
        ]
        min_x = round(min(float(box.get("min_x", 0.0)) for box in boxes), 6)
        min_y = round(min(float(box.get("min_y", 0.0)) for box in boxes), 6)
        max_x = round(max(float(box.get("max_x", 0.0)) for box in boxes), 6)
        max_y = round(max(float(box.get("max_y", 0.0)) for box in boxes), 6)
        width = round(max_x - min_x, 6)
        height = round(max_y - min_y, 6)
        if edge_files:
            outline_source = "Edge.Cuts"
            outline_note = (
                f"Edge.Cuts outline {_format_number(width)} x "
                f"{_format_number(height)} mm"
            )
            design_note = None
        else:
            outline_source = "coordinate union"
            design_note = (
                "no Edge.Cuts outline file attached; union coordinate extent "
                "reported"
            )
            outline_note = (
                "no Edge.Cuts outline file attached; union extent "
                f"{_format_number(width)} x {_format_number(height)} mm"
            )
        lines.append(
            f"- Gerber/drill set: layers {', '.join(layers)}; {outline_note}"
        )
        primary_id = (
            str(edge_files[0]["artifact_id"])
            if edge_files
            else str(gerber_files[0]["artifact_id"])
        )
        files_summary: list[dict[str, Any]] = []
        for item in gerber_files:
            entry: dict[str, Any] = {
                "artifact_id": item.get("artifact_id"),
                "suffix": item.get("extension"),
                "layer": item.get("layer"),
                "format": item.get("format"),
                "width_mm": item.get("width_mm"),
                "height_mm": item.get("height_mm"),
            }
            if item.get("format") == "drill":
                entry["hole_count"] = item.get("hole_count")
                entry["tools"] = item.get("tools") or []
            else:
                entry["coordinate_count"] = item.get("coordinate_count")
            files_summary.append(entry)
        gerber_design: dict[str, Any] = {
            "kind": "gerber",
            "artifact_id": primary_id,
            "layers": layers,
            "outline": {
                "min_x_mm": min_x,
                "min_y_mm": min_y,
                "max_x_mm": max_x,
                "max_y_mm": max_y,
                "width_mm": width,
                "height_mm": height,
                "source": outline_source,
                "has_edge_cuts": bool(edge_files),
            },
            "width_mm": width,
            "height_mm": height,
            "files": files_summary,
        }
        if design_note:
            gerber_design["note"] = design_note
        design_candidates.setdefault("gerber", gerber_design)

    starting_design = (
        design_candidates.get("kicad_pcb")
        or design_candidates.get("gerber")
        or design_candidates.get("cad")
    )
    return lines, errors, starting_design


def _with_attachment_outcomes(
    response: dict[str, Any],
    lines: list[str],
    errors: list[dict[str, Any]],
) -> dict[str, Any]:
    if lines:
        block = "\n".join(["Attachments:", *lines])
        answer = str(response.get("answer") or "")
        response["answer"] = f"{answer}\n{block}" if answer else block
    if errors:
        response["errors"] = [*list(response.get("errors") or []), *errors]
        response["success"] = False
    return response


_NO_HINT_AVAILABLE = "no hint available"


def _record_id_or_error(record_id: str | None, mode: str) -> str:
    """Require an explicit record id; never guess or fall back to a default."""
    rid = str(record_id).strip() if record_id is not None else ""
    if not rid:
        raise RequestValidationError(
            f"record_id is required for mode '{mode}'",
            details={"mode": mode, "missing": ["record_id"]},
        )
    return rid


def _load_record_for_mode(record_id: str | None, mode: str):
    from src.engines.crosscheck.record import DesignRecordError, load_record

    rid = _record_id_or_error(record_id, mode)
    try:
        return load_record(rid)
    except DesignRecordError as exc:
        raise RequestValidationError(
            f"Unknown design record '{rid}' for mode '{mode}': {exc}",
            details={"mode": mode, "record_id": rid},
        ) from exc


def _repo_hint(check_id: str, fallback: object = None) -> str:
    from src.engines.crosscheck.report import FIX_HINTS

    hint = FIX_HINTS.get(check_id) if isinstance(FIX_HINTS, dict) else None
    if not hint and isinstance(fallback, str) and fallback.strip():
        hint = fallback
    if isinstance(hint, str) and hint.strip():
        return hint
    return _NO_HINT_AVAILABLE


def _explain_record(record) -> dict[str, Any]:
    """Read-only explanation of every FAIL check on *record*."""
    from src.engines.crosscheck.check import (
        FAIL,
        overall_status,
        run_checks,
        status_counts,
    )

    results = run_checks(record)
    checks: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for result in results:
        if result.status != FAIL:
            continue
        hint = _repo_hint(result.check_id, getattr(result, "hint", None))
        if hint == _NO_HINT_AVAILABLE:
            unresolved.append(result.check_id)
        checks.append(
            {
                "check_id": result.check_id,
                "name": result.name,
                "status": result.status,
                "reason": result.reason,
                "location": result.location,
                "hint": hint,
                "evidence": getattr(result, "evidence", {}),
            }
        )
    return {
        "record_id": record.record_id,
        "overall_status": overall_status(results),
        "status_counts": status_counts(results),
        "valid": len(unresolved) == 0,
        "checks": checks,
        "unresolved": unresolved,
    }


def _propose_record_fix(record) -> dict[str, Any]:
    """Build fix proposals and an in-memory before/after preview only."""
    from src.engines.crosscheck.check import (
        FAIL,
        WARN,
        overall_status,
        run_checks,
        status_counts,
    )
    from src.engines.crosscheck.fix import (
        FIX_RULES,
        NEEDS_MANUAL_CHANGE,
        apply_patch,
        generate_patch,
        record_diff,
    )

    results = run_checks(record)
    patches: list[dict[str, Any]] = []
    unfixed_ids: list[str] = []
    needs_manual_change: list[dict[str, Any]] = []

    for result in results:
        if result.status not in (FAIL, WARN):
            continue
        cid = result.check_id
        patch = generate_patch(record, cid)
        if patch is not None:
            patches.append(patch)
            continue
        unfixed_ids.append(cid)
        rule = FIX_RULES.get(cid, {})
        check_reason = str(result.reason or "check is not PASS")
        no_safe = str(
            rule.get("no_safe_change_reason")
            or "No registered deterministic safe automatic change can prove this check PASS."
        )
        needs_manual_change.append(
            {
                "check_id": cid,
                "status": NEEDS_MANUAL_CHANGE,
                "reason": f"{check_reason} {no_safe}",
                "check_reason": check_reason,
                "meaning": str(rule.get("meaning") or _repo_hint(cid)),
                "safe_change": rule.get("safe_change"),
                "no_safe_change_reason": no_safe,
                "location": result.location,
            }
        )

    before = {
        "overall_status": overall_status(results),
        "fail_count": sum(1 for result in results if result.status == FAIL),
        "warn_count": sum(1 for result in results if result.status == WARN),
        "status_counts": status_counts(results),
    }

    # Preview on in-memory copies only. Nothing is saved, snapshotted or applied.
    preview_record = record
    for patch in patches:
        candidate = apply_patch(preview_record, patch)
        if candidate is not None:
            preview_record = candidate
    preview_results = run_checks(preview_record)
    after = {
        "overall_status": overall_status(preview_results),
        "fail_count": sum(1 for result in preview_results if result.status == FAIL),
        "warn_count": sum(1 for result in preview_results if result.status == WARN),
        "status_counts": status_counts(preview_results),
    }
    diff = record_diff(record, preview_record)
    made_worse = int(after["fail_count"]) > int(before["fail_count"])

    return {
        "status": "proposed",
        "record_id": record.record_id,
        "snapshot_id": None,
        "can_apply": len(patches) > 0,
        "patches": patches,
        "needs_manual_change": needs_manual_change,
        "unfixed_ids": unfixed_ids,
        "before": before,
        "after": after,
        "diff": diff,
        "made_worse": made_worse,
        "preview": {
            "before": before,
            "after": after,
            "diff": diff,
            "made_worse": made_worse,
        },
    }


def _record_mode_response(
    *,
    prompt: str,
    mode: str,
    plan: dict[str, Any],
    record_id: str,
    result: dict[str, Any],
    answer_lines: list[str],
) -> dict[str, Any]:
    steps_in = list(plan.get("steps") or [])
    template_step = (
        dict(steps_in[0])
        if steps_in
        else {
            "id": f"crosscheck_{mode}",
            "engine": "crosscheck",
            "operation": mode,
            "depends_on": [],
        }
    )
    step = _step_record(
        template_step,
        status="completed",
        parameters={"record_id": record_id},
        result=result,
    )
    step_id = str(step["id"])
    return {
        "success": True,
        "prompt": prompt,
        "mode": mode,
        "engine": "crosscheck",
        "operation": mode,
        "template": str(plan.get("template") or "single_engine"),
        "answer": "\n".join(answer_lines),
        "steps": [step],
        "files": [],
        "calculations": {step_id: result},
        "docs": [],
        "errors": [],
    }


async def _run_record_mode(
    *,
    prompt: str,
    mode: str,
    plan: dict[str, Any],
    record_id: str | None,
    confirm: bool,
    patch: dict[str, Any] | None,
) -> dict[str, Any]:
    """Handles read-only ``explain`` and propose/confirm ``fix`` modes."""
    record = _load_record_for_mode(record_id, mode)
    rid = record.record_id

    if mode == "explain":
        result = _explain_record(record)
        lines = [
            f"Explain (read-only) for design record '{rid}': "
            f"{result['overall_status']}."
        ]
        for row in result["checks"]:
            location = row["location"] or "not specified"
            lines.append(
                f"- {row['check_id']} {row['name']}: {row['reason']} "
                f"(location: {location}); hint: {row['hint']}"
            )
        if not result["checks"]:
            lines.append("No FAIL checks; no hints required.")
        lines.append("No design record was modified.")
        return _record_mode_response(
            prompt=prompt,
            mode=mode,
            plan=plan,
            record_id=rid,
            result=result,
            answer_lines=lines,
        )

    if not confirm:
        result = _propose_record_fix(record)
        before, after = result["before"], result["after"]
        patch_ids = [str(p.get("check_id", "?")) for p in result["patches"]]
        manual_ids = [
            str(item.get("check_id", "?"))
            for item in result["needs_manual_change"]
        ]
        lines = [
            f"Fix proposal for design record '{rid}' ({result['status']}; "
            "proposal only, nothing applied).",
            f"Before: {before['overall_status']} (FAIL {before['fail_count']}, "
            f"WARN {before['warn_count']}); after preview: "
            f"{after['overall_status']} (FAIL {after['fail_count']}, "
            f"WARN {after['warn_count']}).",
            "Patches: " + (", ".join(patch_ids) if patch_ids else "none") + ".",
            "Needs manual change: "
            + (", ".join(manual_ids) if manual_ids else "none")
            + ".",
            "Unfixed: "
            + (
                ", ".join(str(item) for item in result["unfixed_ids"])
                if result["unfixed_ids"]
                else "none"
            )
            + ".",
            "No design record was modified; send confirm=true to apply.",
        ]
        return _record_mode_response(
            prompt=prompt,
            mode=mode,
            plan=plan,
            record_id=rid,
            result=result,
            answer_lines=lines,
        )

    # Explicit confirm: apply exactly one patch through the existing fix_apply
    # flow (which snapshots the original before writing so fix_restore works).
    patch_to_apply: dict[str, Any]
    if isinstance(patch, dict):
        patch_to_apply = patch
    else:
        proposal = _propose_record_fix(record)
        proposed = proposal.get("patches") or []
        if not proposed:
            raise RequestValidationError(
                f"No automatic patch is available for design record '{rid}'",
                details={
                    "record_id": rid,
                    "unfixed_ids": proposal.get("unfixed_ids") or [],
                },
            )
        patch_to_apply = proposed[0]

    from src.engines.crosscheck.fix import FixWorkflowError, apply_fix_workflow

    try:
        applied = await asyncio.to_thread(apply_fix_workflow, rid, patch_to_apply)
    except FixWorkflowError as exc:
        raise RequestValidationError(exc.message) from exc
    result = {
        **dict(applied),
        "record_id": rid,
        "patch": patch_to_apply,
        "snapshot_id": applied.get("restore_snapshot_id"),
    }
    before = result.get("before") or {}
    after = result.get("after") or {}
    lines = [
        f"Fix applied for design record '{rid}' ({result.get('status', 'applied')}).",
        f"Before: {before.get('overall_status', '?')} "
        f"(FAIL {before.get('fail_count', '?')}, WARN {before.get('warn_count', '?')}); "
        f"after: {after.get('overall_status', '?')} "
        f"(FAIL {after.get('fail_count', '?')}, WARN {after.get('warn_count', '?')}).",
        f"Restore snapshot id: {result.get('restore_snapshot_id')}.",
    ]
    return _record_mode_response(
        prompt=prompt,
        mode=mode,
        plan=plan,
        record_id=rid,
        result=result,
        answer_lines=lines,
    )


async def run_prompt(
    prompt: str,
    *,
    mode: str | None = None,
    engine: str | None = None,
    record_id: str | None = None,
    confirm: bool = False,
    patch: dict[str, Any] | None = None,
    attachment_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Run one prompt end to end and return answer/files/calculations/docs."""
    normalized_mode = (mode or "inspect").strip().lower() or "inspect"
    attachment_lines, attachment_errors, starting_design = (
        await _process_attachments(attachment_ids)
    )
    if starting_design is not None and _prompt_requests_attachment(prompt):
        parsed = llm_parse_intent_and_plan(
            prompt,
            mode=mode,
            engine=engine,
            starting_design=starting_design,
        )
    else:
        parsed = llm_parse_intent_and_plan(prompt, mode=mode, engine=engine)
    routed = parsed["intent"]
    plan = parsed["plan"]

    if normalized_mode in ("fix", "explain"):
        response = await _run_record_mode(
            prompt=prompt,
            mode=normalized_mode,
            plan=plan,
            record_id=record_id,
            confirm=bool(confirm),
            patch=patch,
        )
        return _with_attachment_outcomes(response, attachment_lines, attachment_errors)

    results: dict[str, dict[str, Any]] = {}
    step_outputs: list[dict[str, Any]] = []
    overall_success = True
    errors: list[dict[str, Any]] = []
    unrouted = list(plan.get("unrouted") or [])
    if unrouted:
        overall_success = False
        for item in unrouted:
            if isinstance(item, dict):
                errors.append(
                    {
                        "code": "unrouted_piece",
                        "message": str(item.get("reason") or "No deterministic route"),
                        "piece_id": str(item.get("id") or ""),
                        "text": str(item.get("text") or ""),
                    }
                )

    for step in plan["steps"]:
        depends_on = list(step.get("depends_on") or [])
        blocked = [
            dep
            for dep in depends_on
            if results.get(dep, {}).get("status") != "completed"
        ]
        if blocked:
            record = _step_record(
                step,
                status="queued",
                parameters=dict(step.get("parameters") or {}),
                errors=[
                    {
                        "code": "blocked_by_upstream",
                        "message": f"blocked: {', '.join(blocked)} did not complete",
                    }
                ],
            )
            results[step["id"]] = record
            step_outputs.append(record)
            overall_success = False
            continue

        failure: RequestValidationError | None = None
        resolved: dict[str, Any] = {}
        try:
            resolved = _resolve_parameters(
                dict(step.get("parameters") or {}), results
            )
        except RequestValidationError as exc:
            failure = exc

        if failure is not None:
            record = _step_record(
                step,
                status="failed",
                parameters=dict(step.get("parameters") or {}),
                errors=[{"code": "parameter_error", "message": str(failure)}],
            )
            results[step["id"]] = record
            step_outputs.append(record)
            overall_success = False
            continue

        envelope = await _execute_engine(
            str(step["engine"]), str(step["operation"]), resolved
        )
        status = "completed" if envelope.get("success") else "failed"
        record = _step_record(
            step,
            status=status,
            parameters=resolved,
            job_id=str(envelope.get("job_id") or ""),
            result=dict(envelope.get("result") or {}),
            artifacts=list(envelope.get("artifacts") or []),
            validation=envelope.get("validation"),
            errors=list(envelope.get("errors") or []),
        )
        results[step["id"]] = record
        step_outputs.append(record)
        if status != "completed":
            overall_success = False

    files = [
        artifact for step in step_outputs for artifact in step.get("artifacts", [])
    ]
    calculations = {
        step["id"]: step["result"] for step in step_outputs if step.get("result")
    }
    docs = _collect_docs(step_outputs)
    step_errors = [
        {**error, "step_id": step["id"]}
        for step in step_outputs
        for error in step.get("errors", [])
    ]
    errors = [*errors, *step_errors]

    overall_success = overall_success and not attachment_errors
    outcome = "completed" if overall_success else "completed with failures"
    header = (
        f"Ran {len(step_outputs)} step(s) with template '{plan['template']}' "
        f"via {routed['engine']}.{(routed.get('params') or {}).get('operation', '')} "
        f"({outcome})."
    )
    answer_lines = [header, *[_step_line(step) for step in step_outputs]]
    for item in unrouted:
        if isinstance(item, dict):
            answer_lines.append(
                f"- {item.get('id', 'piece')}: unrouted — {item.get('reason', 'No deterministic route')} ({item.get('text', '')})"
            )
    answer = "\n".join(answer_lines)

    response = {
        "success": overall_success,
        "prompt": prompt,
        "mode": normalized_mode,
        "engine": str(routed["engine"]),
        "operation": str((routed.get("params") or {}).get("operation") or ""),
        "template": str(plan["template"]),
        "answer": answer,
        "steps": step_outputs,
        "files": files,
        "calculations": calculations,
        "docs": docs,
        "errors": errors,
    }
    return _with_attachment_outcomes(response, attachment_lines, attachment_errors)
