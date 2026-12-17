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
from typing import Any

from src.core.errors import RequestValidationError
from src.intelligence.router import route_prompt
from src.intelligence.workflow_planner import plan_workflow
from src.jobs.manager import job_manager

_REFERENCE_RE = re.compile(r"\{node:([^}]+)\}\.([A-Za-z0-9_.]+)")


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
        from src.api.routes import _literature_ingest, _literature_query

        try:
            if operation == "ingest":
                result = await asyncio.to_thread(_literature_ingest, parameters)
            else:
                result = await asyncio.to_thread(_literature_query, parameters)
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


async def run_prompt(
    prompt: str,
    *,
    mode: str | None = None,
    engine: str | None = None,
) -> dict[str, Any]:
    """Run one prompt end to end and return answer/files/calculations/docs."""
    routed = route_prompt(prompt, mode=mode or "inspect", engine=engine)
    plan = plan_workflow(routed)
    normalized_mode = (mode or "inspect").strip().lower() or "inspect"

    results: dict[str, dict[str, Any]] = {}
    step_outputs: list[dict[str, Any]] = []
    overall_success = True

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
    errors = [
        {**error, "step_id": step["id"]}
        for step in step_outputs
        for error in step.get("errors", [])
    ]

    outcome = "completed" if overall_success else "completed with failures"
    header = (
        f"Ran {len(step_outputs)} step(s) with template '{plan['template']}' "
        f"via {routed['engine']}.{(routed.get('params') or {}).get('operation', '')} "
        f"({outcome})."
    )
    answer = "\n".join([header, *[_step_line(step) for step in step_outputs]])

    return {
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
