from __future__ import annotations

import asyncio
import json
import math
import re
import shutil
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse

from src.agents.coder import CoderAgent
from src.agents.loop import refusal
from src.agents.researcher import ResearcherAgent
from src.api.accounts import do_login, optional_user
from src.api.limits import check_and_increment
from src.artifacts.manager import artifact_manager
from src.core.config import (
    TRINITY_ABOUT_TEXT,
    TRINITY_ANALYTICS_ENABLED,
    TRINITY_DESIGN_OWNERSHIP,
    TRINITY_FEEDBACK_ENDPOINT,
    TRINITY_PRIVACY_POLICY,
    TRINITY_TERMS_OF_SERVICE,
    settings,
)
from src.core.errors import (
    ArtifactNotFoundError,
    EngineExecutionError,
    EngineNotFoundError,
    PlanLimitError,
    RequestValidationError,
    TrinityError,
)
from src.core.logging_config import get_logger
from src.engines.cad.engine import ALWAYS_SUPPORTED_FORMATS, DEFAULT_OUTPUTS
from src.engines.cad.step import kernel_info
from src.engines.cad.parts import check_parameter_bounds, get_part, list_supported_types
from src.engines.crosscheck.fix import record_diff
from src.engines.crosscheck.record import (
    DesignRecord,
    DesignRecordError,
    list_records,
    load_record,
    save_record,
)
from src.engines.crosscheck.report import assemble_report, render_html
from src.engines.crosscheck.snapshots import (
    compare_snapshots,
    list_snapshots,
    restore_snapshot,
)
from src.engines.native_bridge import native_status
from src.engines.registry import registry
from src.intelligence.router import parse_requirement
from src.intelligence.run import run_prompt
from src.jobs.manager import job_manager
from src.llm.adapters import LLMAdapter, get_adapter
from src.rag.literature import (
    get_literature_pipeline,
    literature_ingest,
    literature_query,
)
from src.models.schemas import (
    AgentRunRequest,
    ArtifactOut,
    CADCatalog,
    CADDrawingsRequest,
    CADFamilyRequest,
    CADGenerateRequest,
    CADNestRequest,
    EngineCapability,
    ExecuteRequest,
    JobOut,
    LoginRequest,
    MathSolveRequest,
    RequirementRequest,
    RunRequest,
    RunResponse,
    StreamPlanRequest,
    ToolResponse,
    TemplateGenerateRequest,
    TemplateOut,
    UpdateApplyRequest,
    WorkflowExecuteRequest,
    WorkflowExecuteResponse,
    WorkflowNodeResult,
    ProjectsOut,
    ProjectSummary,
    SnapshotsOut,
    SnapshotSummary,
)
from src.core.updater import UpdateInfo, apply_update, check_updates
from src.intelligence.plan import (
    PlanError,
    build_plan_prompt,
    build_plan_system_prompt,
    parse_plan,
    plan_frame,
    validate_plan,
)
from src.models.engine_contracts import (
    CadEngineRequest,
    CrosscheckEngineRequest,
    FirmwareEngineRequest,
    LiteratureEngineRequest,
    MathEngineRequest,
    PcbEngineRequest,
    ResearchEngineRequest,
    RoboticsEngineRequest,
    SimulationEngineRequest,
    VerificationEngineRequest,
    VisionEngineRequest,
)
from src.workflows.dag import WorkflowNode, ordered as ordered_nodes

router = APIRouter(prefix="/api")
log = get_logger("routes")


@router.get("/health")
def health() -> dict:
    # The startup probe is cached in native_bridge, so this reports the
    # state resolved during lifespan without spawning the child per request.
    native = native_status()
    return {
        "status": "ok",
        "service": settings.api_title,
        "version": settings.api_version,
        "native": native.to_dict(),
    }


@router.post("/login", response_model=None)
def login(body: LoginRequest) -> dict[str, Any]:
    """Authenticate a user and return access + refresh tokens.

    Delegates to the M30 accounts module: scrypt-verified credentials,
    login lockout, verified-only logins and a rotating refresh token
    (src/api/accounts.py holds the single implementation). With
    TRINITY_AUTH_ENABLED=false this stays the documented dev mode: any
    credentials get a per-process signed token without a stored account.
    """
    return do_login(body)


@router.get("/engines", response_model=list[EngineCapability])
def list_engines() -> list[dict]:
    return registry.list()


@router.post("/execute", response_model=ToolResponse)
async def execute(req: ExecuteRequest) -> dict:
    return await asyncio.to_thread(
        job_manager.run_sync, req.engine, req.operation, req.parameters
    )


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(limit: int = Query(default=50, le=200)) -> list[JobOut]:
    return job_manager.list_recent(limit=limit)


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str) -> JobOut:
    return job_manager.get(job_id)


@router.get("/artifacts", response_model=list[dict[str, Any]])
def list_artifacts(limit: int = Query(default=100, le=1000)) -> list[dict[str, Any]]:
    return artifact_manager.list_all(limit=limit)


@router.get("/artifacts/{artifact_id}")
def download_artifact(
    artifact_id: str,
    user: dict[str, Any] | None = Depends(optional_user),
) -> FileResponse:
    """Deliver an artifact; the download is the export seam (M33)."""
    check_and_increment("exports", user["user_id"] if user else None)
    ref = artifact_manager.get(artifact_id)
    path = Path(ref.path)
    if not path.is_file():
        raise ArtifactNotFoundError(f"No artifact file for id '{artifact_id}'")
    return FileResponse(str(path), filename=path.name)


@router.get("/projects/{record_id}/report")
def get_verified_report(record_id: str) -> HTMLResponse:
    """Render the project's verified report (M20.5).

    The checks run fresh at request time against the stored design
    record — the report is generated, never archived. An unknown,
    invalid or unreadable record id is a 404: DesignRecordError is not
    a TrinityError, so main.py's handler would map an escaped one to
    500; the route owns the translation to 404 instead.
    """
    try:
        record = load_record(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return HTMLResponse(render_html(assemble_report(record)))


@router.get("/projects", response_model=ProjectsOut)
def list_projects() -> ProjectsOut:
    """List the locally stored design records — the open menu (M21.2).

    A record that cannot be read back appears with its load refusal
    spelled out, never hidden: Hiding it would fake an honest menu into
    an empty one.
    """
    return ProjectsOut(
        projects=[
            ProjectSummary.model_validate(row) for row in list_records()
        ]
    )


@router.post("/projects/from-engine-results", response_model=dict[str, Any])
def project_from_engine_results(body: dict[str, Any]) -> dict[str, Any]:
    """Build one DesignRecord from CAD/PCB/firmware job + artifact outputs.

    Body fields: ``record_id``, ``jobs`` (EngineResult/JobManager/Router
    shapes), and optional record-side ``holes``, ``connectors``,
    ``enclosure``, ``bom``, ``power``, ``engine_checks`` sections. Set
    ``save`` true to persist; otherwise the complete record is returned.
    """
    from src.engines.crosscheck.record_builder import build_design_record

    record_id = str(body.get("record_id") or "").strip()
    if not record_id:
        raise HTTPException(status_code=400, detail="record_id is required")
    jobs = body.get("jobs", [])
    if not isinstance(jobs, list):
        raise HTTPException(status_code=400, detail="jobs must be a list")
    try:
        record = build_design_record(
            record_id,
            jobs,
            holes=body.get("holes"),
            connectors=body.get("connectors"),
            enclosure=body.get("enclosure"),
            bom=body.get("bom"),
            power=body.get("power"),
            engine_checks=body.get("engine_checks"),
        )
        if body.get("save"):
            save_record(record, snapshot=False)
    except DesignRecordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return record.to_dict()


@router.get("/projects/{record_id}")
def open_project(record_id: str) -> dict[str, Any]:
    """Open the stored design record verbatim (M21.2).

    The stored shape is returned as stored — the sections are the
    engines' own fragments and this rewrite invents nothing. Unknown,
    invalid or unreadable ids are 404: DesignRecordError is not a
    TrinityError, so the route owns the translation (same as the
    report route above).
    """
    try:
        record = load_record(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return record.to_dict()


@router.put("/projects/{record_id}")
def save_project(
    record_id: str,
    record: dict[str, Any],
    user: dict[str, Any] | None = Depends(optional_user),
) -> dict[str, Any]:
    """Save (create or replace) the record the path names (M21.2).

    The body is the record's stored shape, validated with the same
    ``from_dict`` load uses — a record this build cannot later read
    back cannot be saved here. The body's ``record_id`` must agree with
    the path id, and a corrupt or future-schema body is 400 with the
    refusal verbatim. Stamps follow the Phase 1 contract: the first
    save sets ``created_at`` and never moves it, every save refreshes
    ``updated_at`` — a body without stamps is treated as a newly
    created record. Overwriting a stored record first snapshots the
    displaced state (M21.3); an overwrite of a stored record that
    cannot be loaded back is refused — never displace the only
    readable copy.

    The LLM seam (M23, `decided.md` Phase 4, restated in
    docs/llm-seams.md): a model may propose a record edit and push it
    through this route — the edit then meets exactly the validation it
    meets here anyway (the same ``from_dict`` load uses), and the
    report re-checks the stored record fresh. A model may never set a
    check verdict, alter ``location``/``reason`` evidence, or mark a
    record VERIFIED; proposing is the whole of its reach at this seam.

    The metering seam (M33): a save that passed validation counts
    against the caller's daily design-save limit; a refused body does
    not.
    """
    try:
        candidate = DesignRecord.from_dict(record)
    except DesignRecordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if candidate.record_id != record_id:
        raise HTTPException(
            status_code=400,
            detail=(
                f"body record_id '{candidate.record_id}' does not match "
                f"the path id '{record_id}'; refusing to guess which "
                "one to trust"
            ),
        )
    try:
        save_record(candidate)
    except DesignRecordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    check_and_increment(
        "saved_designs", user["user_id"] if user else None
    )
    return candidate.to_dict()


@router.get("/projects/{record_id}/inspect")
def inspect_project(record_id: str) -> dict[str, Any]:
    """Inspect mode (M23): read-only record checks and report.

    The record is loaded, the checks run fresh, and the report dict is
    returned — the stored file is never written, snapshotted, or
    restamped: inspecting a design changes nothing about it, so any
    number of inspections leave the record byte-identical. Unknown,
    invalid or unreadable ids are 404 with the refusal verbatim (the
    report route owns the same translation).
    """
    try:
        record = load_record(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return assemble_report(record)


@router.get("/projects/{record_id}/snapshots", response_model=SnapshotsOut)
def list_project_snapshots(record_id: str) -> SnapshotsOut:
    """The record's snapshot history (M21.3): every state one of its
    saves displaced, oldest first.

    A slot that cannot be read back is listed with its refusal, never
    hidden; an empty history means nothing was ever displaced (a first
    generate displaces nothing — the live record is never inside the
    history).
    """
    try:
        rows = list_snapshots(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return SnapshotsOut(
        record_id=record_id,
        snapshots=[SnapshotSummary.model_validate(row) for row in rows],
    )


@router.get("/projects/{record_id}/snapshots/compare")
def compare_project_snapshots(
    record_id: str,
    first: int = Query(...),
    second: int = Query(...),
) -> dict[str, Any]:
    """The compare view (M21.3): two snapshots diffed across the
    decided dimensions — geometry, nets, pins, firmware.

    Every dimension is stated: ``identical`` or ``changed`` with the
    changed parts quoted on both sides. Unknown snapshots or an
    invalid record id are 404 with the refusal verbatim.
    """
    try:
        return compare_snapshots(record_id, first, second)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/projects/{record_id}/snapshots/{snapshot_id}/restore")
def restore_project_snapshot(
    record_id: str, snapshot_id: int
) -> dict[str, Any]:
    """Restore (M21.3): the chosen snapshot becomes the live record.

    What the restore displaces is snapshotted first (reason
    ``restore``), and the restored record is written verbatim — stamps
    included, so the result really is that version. An unknown record
    or snapshot is 404 with the refusal verbatim; a current state that
    cannot be read back refuses the restore (never displace the only
    readable copy).
    """
    try:
        record = restore_snapshot(record_id, snapshot_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return record.to_dict()


# M25: BOM + design backend gaps
# -----------------------------------------------------------
def _bom_field(line: Any, name: str, default: Any = "") -> Any:
    """Read one BOM field from JSON dictionaries or older attr records."""
    if isinstance(line, dict):
        value = line.get(name, default)
    else:
        value = getattr(line, name, default)
    return default if value is None else value


def _priced_bom_rows(
    lines: list[Any],
    book: Any,
    data_status: str,
) -> list[list[Any]]:
    """The one priced-BOM row contract shared by CSV and XLSX exports."""
    rows: list[list[Any]] = []
    for line in lines:
        if isinstance(line, dict):
            lookup_line = line
        elif hasattr(line, "__dict__"):
            lookup_line = vars(line)
        else:
            lookup_line = {}
        # price lookup tries (value, package) first per convention 9;
        # fall back to part/value/ref order, then ref-only lookup.
        hit = book.lookup_by_value_package(lookup_line)
        price_inr = hit[0] if hit else "no price"
        price_updated_on = hit[1] if hit else None
        rows.append(
            [
                _bom_field(line, "ref") or "",
                _bom_field(line, "part") or "",
                _bom_field(line, "value") or "",
                _bom_field(line, "quantity"),
                _bom_field(line, "package") or "",
                price_inr,
                price_updated_on,
                data_status,
            ]
        )
    return rows


def _priced_bom_total(rows: list[list[Any]]) -> dict[str, float | int]:
    """Quantity-weighted INR total plus explicit no-price count."""
    total_inr = 0.0
    unpriced_count = 0
    priced_count = 0
    for row in rows[1:]:
        try:
            quantity = float(row[3] or 1)
        except (TypeError, ValueError):
            quantity = 1.0
        price = row[5] if len(row) > 5 else "no price"
        if isinstance(price, (int, float)) and not isinstance(price, bool):
            total_inr += float(price) * quantity
            priced_count += 1
        else:
            unpriced_count += 1
    return {
        "total_inr": round(total_inr, 2),
        "priced_count": priced_count,
        "unpriced_count": unpriced_count,
        "no_price_count": unpriced_count,
    }


def _load_priced_bom(record_id: str) -> tuple[list[list[Any]], str]:
    from src.engines.crosscheck.bom import PRICED_BOM_COLUMNS
    from src.engines.crosscheck.record import load_record, DesignRecordError
    from src.engines.parts.catalog import PriceBook, load_parts, parts_data_status

    try:
        record = load_record(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    bom = getattr(record, "bom", None)
    if not bom or not bom.get("lines"):
        raise HTTPException(status_code=409, detail="no BOM data in record")
    data_status = parts_data_status().value
    book = PriceBook(load_parts())
    return (
        [list(PRICED_BOM_COLUMNS), *_priced_bom_rows(bom["lines"], book, data_status)],
        data_status,
    )


# 1) GET /api/projects/{id}/bom.csv  � export the priced BOM as CSV.
#    Returns 404 when the record doesn't exist, 409 when the record
#    has no BOM data (no ``bom`` section or an empty one).
@router.get("/projects/{record_id}/bom.csv")
async def project_bom_csv(record_id: str) -> StreamingResponse:
    import csv
    import io

    rows, data_status = _load_priced_bom(record_id)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerows(rows)
    csv_bytes = output.getvalue().encode("utf-8")
    totals = _priced_bom_total(rows)
    return StreamingResponse(
        iter([csv_bytes]),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{record_id}_bom.csv"',
            "X-Total-Price-Inr": str(totals["total_inr"]),
            "X-Unpriced-Count": str(totals["unpriced_count"]),
            "X-Data-Status": data_status,
        },
    )


# 2) GET /api/projects/{id}/bom.xlsx  � export the priced BOM as XLSX.
#    Returns 404 when the record doesn't exist, 409 when the record
#    has no BOM data (no ``bom`` section or an empty one).
@router.get("/projects/{record_id}/bom.xlsx")
async def project_bom_xlsx(record_id: str) -> StreamingResponse:
    from io import BytesIO

    rows, data_status = _load_priced_bom(record_id)
    try:
        import openpyxl
    except ImportError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "XLSX export requires openpyxl, which is not installed; "
                "install it with `pip install openpyxl`."
            ),
        ) from exc

    output = BytesIO()
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "BOM"
    for row in rows:
        sheet.append(row)
    workbook.save(output)
    output.seek(0)
    totals = _priced_bom_total(rows)
    return StreamingResponse(
        iter([output.read()]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{record_id}_bom.xlsx"',
            "X-Total-Price-Inr": str(totals["total_inr"]),
            "X-Unpriced-Count": str(totals["unpriced_count"]),
            "X-Data-Status": data_status,
        },
    )


# 3) POST /api/projects/{id}/bom/rebuild  � rebuild the BOM from the
#    PCB design, writing the new bom section onto the record via
#    ``save_record``.  The body is optional; when omitted the rebuild
#    uses the record's existing PCB fragment to derive component refs,
#    values and packages.
@router.post("/projects/{record_id}/bom/rebuild")
async def project_bom_rebuild(record_id: str) -> dict[str, Any]:
    from src.engines.crosscheck.record import load_record, save_record, DesignRecordError
    from src.engines.parts.catalog import load_parts

    try:
        record = load_record(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    cat = load_parts()
    # Extract component data from the pcb section of the record
    pcb = getattr(record, "pcb", {}) or {}
    new_lines = []
    # Iterate over populated component refs from the PCB footprint list
    footprints = pcb.get("footprints", []) or []
    for fp in footprints:
        ref = fp.get("ref", "") or ""
        value = fp.get("value", "") or ""
        footprint = fp.get("footprint", "") or ""
        if not ref:
            continue
        # Find the catalog part matching this footprint/value combo
        match = None
        for entry in cat.entries():
            if entry["name"].lower().replace(" ", "").startswith(ref.lower().replace(" ", "")) or                entry["id"] == ref.lower():
                match = entry
                break
        new_lines.append(
            {"ref": ref, "part": match["name"] if match else "", "value": value or "", "quantity": 1, "package": footprint or ""}
        )
    record.bom = {"lines": new_lines}  # dict, JSON-serializable
    save_record(record)
    return record.to_dict()


# 3) POST /api/projects/from-design  � build a new design record from a
#    design request and store it under a generated id.  The request body
#    follows the ``build_record`` contract: a minimal record shape that
#    the save route will accept and persist.
#    NOT IMPLEMENTED YET: the decorator used to dangle here with no
#    function body, so it silently stacked onto the next route's
#    handler and POST /api/projects/from-design executed the reference
#    listing instead. The decorator is removed until the route exists
#    - an advertised-but-broken path is worse than an absent one.

# M27 reference library routes
# -----------------------------------------------------------
# 1) GET /api/reference  -- list all verified designs in the library.
@router.get("/reference", response_model=list[dict[str, Any]])
async def list_reference() -> list[dict[str, Any]]:
    from src.engines.crosscheck import library
    designs = library.library_designs()
    return designs

# 2) GET /api/reference/match?tags=tag1,tag2  -- rank designs by tag containment.
@router.get("/match", response_model=list[dict[str, Any]])
async def match_designs(tags: str) -> list[dict[str, Any]]:
    from src.engines.crosscheck import library
    target_tags = [t.strip().lower() for t in tags.split(",") if t.strip()]
    if not target_tags:
        return []
    designs = library.library_designs()
    ranked = []
    for d in designs:
        score = library.matching(d["design_id"], target_tags)
        if score > 0.0:
            ranked.append(
                {
                    "design_id": d["design_id"],
                    "overall_status": d["overall_status"],
                    "match_score": score,
                    "meta": d.get("meta", {}),
                }
            )
    ranked.sort(key=lambda x: x["match_score"], reverse=True)
    return ranked

# 3) POST /api/projects/from-reference  -- copy a library design into the
#    project storage as a new record.  No auto-promotion.
#    (The path here must NOT repeat the /api prefix: the router already
#    carries it — an earlier "/api/projects/..." literal registered the
#    route as /api/api/... where no client could reach it.)
@router.post("/projects/from-reference/{design_id}", response_model=dict[str, Any])
async def project_from_reference(design_id: str) -> dict[str, Any]:
    from src.engines.crosscheck import library
    from src.engines.crosscheck.record import DesignRecordError
    try:
        record = library._load_design_record(design_id)
    except DesignRecordError:
        raise HTTPException(status_code=404, detail="library design not found") from None
    import uuid
    record.record_id = "ref-" + uuid.uuid4().hex[:8]
    record.record_schema_version = 1
    # Convert DesignRecord to dict before passing to from_dict
    record_dict = record.to_dict()
    try:
        candidate = DesignRecord.from_dict(record_dict)
    except DesignRecordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from src.engines.crosscheck.record import save_record
    try:
        save_record(candidate)
    except DesignRecordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return candidate.to_dict()

# 3) POST /api/reference/promote/{id}  -- qualify + promote candidate.
@router.post("/reference/promote/{design_id}", response_model=dict[str, Any])
async def promote_reference_candidate(design_id: str, approved_by: str = "human") -> dict[str, Any]:
    from src.engines.crosscheck import library
    from src.engines.crosscheck.record import DesignRecordError

    try:
        # promote_candidate calls qualify(); unqualified designs are refused.
        if not library.qualify(design_id):
            return {"promoted": False, "design_id": design_id, "reason": "qualify() did not return VERIFIED"}
        promoted = library.promote_candidate(design_id, approved_by=approved_by)
    except DesignRecordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not promoted:
        return {"promoted": False, "design_id": design_id, "reason": "qualify() rejected the design"}
    return {"promoted": True, "design_id": design_id, "approved_by": approved_by}


# 4) POST /api/reference/corrections/{id}  -- write a correction + retain evidence.
@router.post("/reference/corrections/{design_id}", response_model=dict[str, Any])
async def correct_reference(design_id: str, correction: dict[str, Any]) -> dict[str, Any]:
    from src.engines.crosscheck import library
    from src.engines.crosscheck.record import DesignRecordError

    try:
        meta = library.add_correction(design_id, correction)
    except DesignRecordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"design_id": design_id, "meta": meta}


# 5) POST /api/reference/candidates  -- queue a design for human review.
#    (Path aligned with the documented route: the decorator previously
#    registered it as /api/candidates/{design_id}.)
@router.post("/reference/candidates/{design_id}", response_model=dict[str, Any])
async def create_candidate(design_id: str, proposed_by: str = "human") -> dict[str, Any]:
    from src.engines.crosscheck import library
    from src.engines.crosscheck.record import DesignRecordError
    try:
        record = library._load_design_record(design_id)
    except DesignRecordError:
        raise HTTPException(status_code=404, detail="library design not found") from None
    import uuid
    import json
    import datetime

    candidate_id = "cand-" + uuid.uuid4().hex[:8]
    candidate_dir = library.CANDIDATES_ROOT / candidate_id
    candidate_dir.mkdir(parents=True, exist_ok=True)
    record.record_id = candidate_id
    record_dict = record.to_dict() if hasattr(record, "to_dict") else dict(record)
    (candidate_dir / "record.json").write_text(json.dumps(record_dict, indent=2), encoding="utf-8")
    (candidate_dir / "meta.json").write_text(
        json.dumps(
            {
                "design_id": candidate_id,
                "probes": [],
                "proposed_on": datetime.datetime.now(datetime.UTC).isoformat(),
                "queue": True,
                "proposed_by": proposed_by,
                "tags": [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return {"candidate_id": candidate_id, "design_id": design_id, "status": "queued_for_review"}


# ----------------------------------------------------------- exports G18 ---


@router.post("/exports/firmware-zip")
@router.post("/firmware/export-zip")
async def export_firmware_zip(body: dict[str, Any]) -> StreamingResponse:
    """Download a real firmware zip: source + PlatformIO config + build notes."""
    import io
    import zipfile

    project_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(body.get("project") or body.get("project_id") or "trinity_firmware"))
    source = body.get("source") or body.get("source_text")
    if not isinstance(source, str) or not source.strip():
        from src.engines.firmware import FirmwareEngine

        mcu = str(body.get("mcu") or "ESP32-WROOM-32")
        generated = FirmwareEngine().execute_generate(
            {
                "mcu": mcu,
                "project_id": project_name,
                "features": body.get("features", []) or [],
                "pins": body.get("pins", []) or [],
            }
        )
        source = str(generated.result.get("source_text", ""))
    if not source.strip():
        raise RequestValidationError("firmware source is empty; nothing to export")

    from src.engines.firmware import _pio_value

    platform_name = _pio_value(body.get("pio_platform") or "espressif32@6.9.0", "pio_platform")
    board = _pio_value(body.get("pio_board") or "esp32dev", "pio_board")
    config = body.get("config")
    if not isinstance(config, str) or not config.strip():
        config = (
            "[env:trinity]\n"
            f"platform = {platform_name}\n"
            f"board = {board}\n"
            "framework = arduino\n"
        )
    build_notes = body.get("build_notes")
    if not isinstance(build_notes, str) or not build_notes.strip():
        build_notes = (
            f"# {project_name} build notes\n\n"
            "- Real generated firmware source; no compilation is claimed.\n"
            "- Install PlatformIO, review pin assignments + vendor SDK hooks, then run `pio run`.\n"
            "- `platform` + `board` in `platformio.ini` may need adjustment for your toolchain.\n"
            "- Source generated by Trinity; generated skeleton bodies must not be represented as production-ready.\n"
        )

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr("src/main.cpp", source)
        zip_file.writestr("platformio.ini", config)
        zip_file.writestr("BUILD_NOTES.md", build_notes)
    payload = archive.getvalue()
    return StreamingResponse(
        iter([payload]),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{project_name}.zip"'},
    )


@router.post("/exports/step")
@router.post("/cad/export-step")
async def export_step(body: dict[str, Any]) -> StreamingResponse:
    """Export STEP, or return `unavailable without CAD kernel`."""
    if not kernel_info().get("available"):
        raise HTTPException(status_code=503, detail="unavailable without CAD kernel")

    from src.engines.cad.engine import CADEngine

    result = CADEngine().execute_export(
        {
            "type": body.get("type", "quadcopter_frame"),
            "parameters": body.get("parameters", {}) or {},
            "outputs": ["step"],
        }
    )
    step_path: Path | None = None
    for temp_path, artifact_type in result.pending_artifacts:
        if artifact_type == "step":
            step_path = Path(temp_path)
            break
    if step_path is None or not step_path.is_file():
        raise HTTPException(status_code=503, detail="unavailable without CAD kernel")

    scratch_dir = step_path.parent
    try:
        payload = step_path.read_bytes()
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)
    return StreamingResponse(
        iter([payload]),
        media_type="model/step",
        headers={"Content-Disposition": 'attachment; filename="trinity_export.step"'},
    )


# M28 India data layer routes
# -----------------------------------------------------------
# 1) GET /api/parts  � list all parts from the catalog.
@router.get("/parts", response_model=list[dict[str, Any]])
async def list_parts(response: Response) -> list[dict[str, Any]]:
    from src.engines.parts.catalog import load_parts_with_status

    cat, status = load_parts_with_status()
    response.headers["X-Data-Status"] = status.value
    return [{**entry, "data_status": status.value} for entry in cat.entries()]

# 2) GET /api/fabs  � list all fabrication directories.
@router.get("/fabs", response_model=list[dict[str, Any]])
async def list_fabs(response: Response) -> list[dict[str, Any]]:
    from src.engines.parts.catalog import load_fabs_with_status

    fabs, status = load_fabs_with_status()
    response.headers["X-Data-Status"] = status.value
    return fabs


@router.get("/fabs/search", response_model=list[dict[str, Any]])
async def find_fabs(
    response: Response,
    city: str | None = None,
    state: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    distance_km: float | None = None,
    layers: int | None = None,
    min_trace_mm: float | None = None,
    required_layers: int | None = None,
    required_min_trace_mm: float | None = None,
) -> list[dict[str, Any]]:
    from src.engines.parts.catalog import load_fabs_with_status, search_fabs

    fabs, status = load_fabs_with_status()
    response.headers["X-Data-Status"] = status.value
    return search_fabs(
        city=city,
        state=state,
        lat=lat,
        lng=lng,
        distance_km=distance_km,
        layers=layers,
        min_trace_mm=min_trace_mm,
        required_layers=required_layers,
        required_min_trace_mm=required_min_trace_mm,
        fabs=fabs,
    )

# 3) GET /api/projects/{id}/bom-priced.csv  � export the priced BOM as CSV
#    using the parts catalog price book.  Returns 404 if the record
#    does not exist, 409 if the record has no BOM data.
@router.get("/projects/{record_id}/bom-priced.csv")
async def project_bom_priced_csv(record_id: str) -> StreamingResponse:
    import csv
    import io

    rows, data_status = _load_priced_bom(record_id)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerows(rows)
    csv_bytes = output.getvalue().encode("utf-8")
    totals = _priced_bom_total(rows)
    return StreamingResponse(
        iter([csv_bytes]),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{record_id}_bom_priced.csv"',
            "X-Total-Price-Inr": str(totals["total_inr"]),
            "X-Unpriced-Count": str(totals["unpriced_count"]),
            "X-Data-Status": data_status,
        },
    )


async def project_from_design(record: dict[str, Any]) -> dict[str, Any]:
    # Generate a record id and inject it into the record data so that
    # DesignRecord.from_dict can validate it.
    import uuid
    record["record_id"] = "design-" + uuid.uuid4().hex[:8]
    try:
        candidate = DesignRecord.from_dict(record)
    except DesignRecordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        save_record(candidate)
    except DesignRecordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return candidate.to_dict()

# Extensions the native vision engine can actually decode. Kept in step with
# VisionEngine::supportedFormats() in app/native -- it returns png, jpg, jpeg
# and bmp only. Accepting anything else meant storing a file that then failed
# inside OpenCascade with a decode error instead of being refused here.
UPLOAD_IMAGE_EXTENSIONS = frozenset({"png", "jpg", "jpeg", "bmp"})

# Document, CAD and PCB extensions the chat dock can attach. Kept in step with
# the file-input accept list in chat-ui/chatbot.ui.html. Attachments are stored
# as artifacts; no engine claims to parse every one of them yet.
UPLOAD_ATTACHMENT_EXTENSIONS = frozenset(
    {
        "docx",
        "pptx",
        "md",
        "markdown",
        "txt",
        "pdf",
        "png",
        "jpg",
        "jpeg",
        "step",
        "stp",
        "iges",
        "igs",
        "stl",
        "dwg",
        "dxf",
        "3mf",
        "obj",
        "f3d",
        "scad",
        "3dm",
        "3ds",
        "sldprt",
        "sldasm",
        "kicad_pcb",
        "kicad_sch",
        "kicad_mod",
        "brd",
        "sch",
        "pcb",
        "pcbdoc",
        "schdoc",
        "gbr",
        "ger",
        "gtl",
        "gbl",
        "gts",
        "gbs",
        "gto",
        "gko",
        "drl",
        "ipc2581",
    }
)


async def _store_upload(
    file: UploadFile, supported: frozenset[str], label: str
) -> dict:
    """Validate, stream and store one upload without trusting its filename."""
    suffix = Path(file.filename or "").suffix.lower().lstrip(".")
    if suffix not in supported:
        raise RequestValidationError(
            f"Unsupported {label} type",
            details={
                "filename": file.filename,
                "supported": sorted(supported),
            },
        )

    # Never trust the client filename on disk: write to a generated name in a
    # temp dir and let ArtifactManager own the final location.
    staged_dir = settings.temp_dir / f"upload_{uuid.uuid4().hex}"
    staged_dir.mkdir(parents=True, exist_ok=True)
    staged = staged_dir / f"upload.{suffix}"

    size = 0
    limit = settings.max_upload_bytes
    try:
        with staged.open("wb") as fh:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise RequestValidationError(
                        f"Upload exceeds the {limit // (1024 * 1024)} MB limit",
                        details={"limit_bytes": limit},
                    )
                fh.write(chunk)
        if size == 0:
            raise RequestValidationError("Uploaded file is empty")
        ref = await asyncio.to_thread(
            artifact_manager.store_file,
            staged,
            artifact_type="upload",
        )
    finally:
        shutil.rmtree(staged_dir, ignore_errors=True)

    return {
        "artifact_id": ref.artifact_id,
        "type": ref.type,
        "path": ref.path,
        "size_bytes": ref.size_bytes,
        "checksum": ref.checksum,
    }


@router.post("/uploads", response_model=ArtifactOut)
async def upload_image(file: UploadFile = File(...)) -> dict:
    """Store an uploaded image as an artifact and return its reference.

    Uploads go through ArtifactManager like any engine output, so the file
    gets a SHA-256 checksum and a database row. The returned artifact_id is
    what the vision engine takes; the bridge resolves it to a concrete path
    before handing it to the native process.
    """
    return await _store_upload(file, UPLOAD_IMAGE_EXTENSIONS, "image")


@router.post("/uploads/attachments", response_model=ArtifactOut)
async def upload_attachment(file: UploadFile = File(...)) -> dict:
    """Store a chat attachment (document, CAD or PCB file) as an artifact.

    The chat dock uploads before it plans, so a file is checksummed and
    tracked even when the request is only conversational. Engines that later
    consume an attachment receive the returned artifact_id, never a path.
    """
    return await _store_upload(file, UPLOAD_ATTACHMENT_EXTENSIONS, "attachment")


@router.post("/math/solve", response_model=ToolResponse)
async def math_solve(req: MathSolveRequest) -> dict:
    return await asyncio.to_thread(
        job_manager.run_sync, "math", "solve", req.model_dump()
    )


@router.post("/cad/generate", response_model=ToolResponse)
async def cad_generate(req: CADGenerateRequest) -> dict:
    return await asyncio.to_thread(
        job_manager.run_sync, "cad", "generate", req.model_dump()
    )


@router.post("/cad/families", response_model=ToolResponse)
async def cad_families(req: CADFamilyRequest) -> dict:
    """Parameter families: one part model, one parameter, many full variants."""
    return await asyncio.to_thread(
        job_manager.run_sync, "cad", "families", req.model_dump()
    )


@router.post("/cad/nest", response_model=ToolResponse)
async def cad_nest(req: CADNestRequest) -> dict:
    """Nesting: measured XY footprints packed on a stock sheet, proof included."""
    return await asyncio.to_thread(
        job_manager.run_sync, "cad", "nest", req.model_dump()
    )


@router.post("/cad/drawings", response_model=ToolResponse)
async def cad_drawings(req: CADDrawingsRequest) -> dict:
    """Engineering drawings: projected multi-sheet DXF views of one part."""
    return await asyncio.to_thread(
        job_manager.run_sync, "cad", "drawings", req.model_dump()
    )


def _clean_number(value: float | int) -> float | int:
    """Render whole floats (50.0) as ints (50) so the payload stays tidy."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


@router.get("/cad/catalog", response_model=CADCatalog)
def cad_catalog() -> dict:
    """One machine-readable description of every registered CAD part.

    Pure registry read: parameters, units, defaults, bounds, cross-field
    rules and output-format availability, mirroring what the engine
    enforces. Nothing is generated, so the call has no side effects.
    """
    availability: dict[str, dict[str, Any]] = {}
    for fmt in (*ALWAYS_SUPPORTED_FORMATS, "step"):
        availability[fmt] = (
            {"available": True}
            if fmt in ALWAYS_SUPPORTED_FORMATS
            else dict(kernel_info())
        )

    return {
        "parts": [
            {
                "name": part.name,
                "title": part.title,
                "description": part.description,
                "parameters": [
                    {
                        "name": spec.name,
                        "label": spec.label,
                        "unit": spec.unit,
                        "default": _clean_number(spec.default),
                        "min": _clean_number(spec.min),
                        "description": spec.description,
                        "min_exclusive": spec.min_exclusive,
                        "max": (
                            _clean_number(spec.max)
                            if spec.max is not None
                            else None
                        ),
                        "integer": spec.integer,
                        "allowed_values": (
                            [_clean_number(v) for v in spec.allowed_values]
                            if spec.allowed_values is not None
                            else None
                        ),
                    }
                    for spec in part.parameters
                ],
                "rules": list(part.rules),
            }
            for part in (get_part(name) for name in list_supported_types())
        ],
        "default_outputs": list(DEFAULT_OUTPUTS),
        "outputs": availability,
    }


def _cad_templates() -> list[dict[str, Any]]:
    templates: list[dict[str, Any]] = []
    for part in (get_part(name) for name in list_supported_types()):
        fields = []
        for spec in part.parameters:
            max_v = spec.max
            if max_v is None and spec.allowed_values is not None:
                max_v = max(spec.allowed_values)
            if max_v is None:
                max_v = 1000
            fields.append(
                {
                    "name": spec.name,
                    "label": spec.label,
                    "unit": spec.unit,
                    "type": "integer" if spec.integer else "number",
                    "min": _clean_number(spec.min),
                    "max": _clean_number(max_v),
                    "default": _clean_number(spec.default),
                    "help_text": spec.description,
                    "min_exclusive": spec.min_exclusive,
                    "allowed_values": (
                        [_clean_number(v) for v in spec.allowed_values]
                        if spec.allowed_values is not None
                        else None
                    ),
                }
            )
        templates.append(
            {
                "id": f"cad-{part.name}",
                "kind": "cad",
                "title": part.title or part.name,
                "description": part.description,
                "fields": fields,
                "requires_native": False,
            }
        )
    return templates


_PCB_BOARD_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "pcb-board-led-blinker",
        "kind": "pcb",
        "title": "LED Blinker Board",
        "description": "Simple 2-resistor LED blinker board (real routed board).",
        "default_netlist": {"R1": {"nets": ["VCC", "LED"]}, "R2": {"nets": ["LED", "GND"]}},
    },
    {
        "id": "pcb-board-power-supply",
        "kind": "pcb",
        "title": "Power Supply Board",
        "description": "Basic regulator + decoupling capacitor board.",
        "default_netlist": {"U1": {"nets": ["VIN", "VOUT", "GND"]}, "C1": {"nets": ["VOUT", "GND"]}},
    },
    {
        "id": "pcb-board-sensor-node",
        "kind": "pcb",
        "title": "Sensor Node Board",
        "description": "MCU + sensor 2-part board.",
        "default_netlist": {"U1": {"nets": ["VCC", "SCL", "SDA", "GND"]}, "R1": {"nets": ["SCL", "VCC"]}},
    },
    {
        "id": "pcb-board-motor-driver",
        "kind": "pcb",
        "title": "Motor Driver Board",
        "description": "Driver IC + flyback/passive board.",
        "default_netlist": {"U1": {"nets": ["VM", "OUT1", "OUT2", "GND"]}, "C1": {"nets": ["VM", "GND"]}},
    },
    {
        "id": "pcb-board-usb-breakout",
        "kind": "pcb",
        "title": "USB Breakout Board",
        "description": "USB connector + pull resistor breakout board.",
        "default_netlist": {"U1": {"nets": ["VBUS", "D+", "D-", "GND"]}, "R1": {"nets": ["D+", "VBUS"]}},
    },
    {
        "id": "pcb-board-regulator-module",
        "kind": "pcb",
        "title": "Regulator Module Board",
        "description": "Linear regulator with input/output caps.",
        "default_netlist": {"U1": {"nets": ["VIN", "VOUT", "GND"]}, "C1": {"nets": ["VIN", "GND"]}, "C2": {"nets": ["VOUT", "GND"]}},
    },
    {
        "id": "pcb-board-i2c-breakout",
        "kind": "pcb",
        "title": "I2C Breakout Board",
        "description": "I2C device with two pull-up resistors.",
        "default_netlist": {"U1": {"nets": ["VCC", "GND", "SCL", "SDA"]}, "R1": {"nets": ["SCL", "VCC"]}, "R2": {"nets": ["SDA", "VCC"]}},
    },
    {
        "id": "pcb-board-mcu-minimal",
        "kind": "pcb",
        "title": "MCU Minimal Board",
        "description": "Minimal MCU + decoupling capacitor board.",
        "default_netlist": {"U1": {"nets": ["VCC", "GND", "IO1", "IO2"]}, "C1": {"nets": ["VCC", "GND"]}},
    },
]


FAB_PRESETS: dict[str, dict[str, Any]] = {
    "generic": {"label": "Generic", "min_track_mm": 0.1, "min_clearance_mm": 0.1, "min_board_mm": 20, "max_board_mm": 300},
    "jlc_standard": {"label": "JLC (standard)", "min_track_mm": 0.127, "min_clearance_mm": 0.127, "min_board_mm": 20, "max_board_mm": 400},
    "oshpark_2layer": {"label": "OSH Park 2-layer", "min_track_mm": 0.1524, "min_clearance_mm": 0.1524, "min_board_mm": 15, "max_board_mm": 300},
}


def _pcb_board_templates() -> list[dict[str, Any]]:
    templates: list[dict[str, Any]] = []
    for spec in _PCB_BOARD_TEMPLATES:
        fields = [
            {"name": "width_mm", "label": "Board width", "unit": "mm", "type": "number", "min": 20, "max": 300, "default": 50, "help_text": "Board width in mm."},
            {"name": "height_mm", "label": "Board height", "unit": "mm", "type": "number", "min": 20, "max": 300, "default": 40, "help_text": "Board height in mm."},
            {"name": "track_width_mm", "label": "Track width", "unit": "mm", "type": "number", "min": 0.1, "max": 5, "default": 0.2, "help_text": "Copper track width."},
            {"name": "clearance_mm", "label": "Clearance", "unit": "mm", "type": "number", "min": 0.1, "max": 5, "default": 0.2, "help_text": "Minimum clearance."},
            {"name": "fab_preset", "label": "Fab preset", "unit": "", "type": "string", "min": None, "max": None, "default": "generic", "help_text": "Manufacturing preset; blocks boards that violate preset limits.", "allowed_values": list(FAB_PRESETS.keys())},
        ]
        templates.append({
            "id": spec["id"],
            "kind": "pcb",
            "title": spec["title"],
            "description": spec["description"],
            "fields": fields,
            "requires_native": False,
            "pcb_board": True,
            "default_netlist": spec["default_netlist"],
        })
    return templates


def _reference_templates() -> list[dict[str, Any]]:
    from src.engines.crosscheck import library

    templates: list[dict[str, Any]] = []
    for design in library.library_designs():
        design_id = str(design.get("design_id") or "")
        if not design_id:
            continue
        meta = design.get("meta") or {}
        notes = str(meta.get("notes") or design_id)
        # PCB template fields: board width/height (reference settings) with honest defaults.
        fields = [
            {
                "name": "width_mm",
                "label": "Board width",
                "unit": "mm",
                "type": "number",
                "min": 10,
                "max": 500,
                "default": 50,
                "help_text": "Board width in mm.",
            },
            {
                "name": "height_mm",
                "label": "Board height",
                "unit": "mm",
                "type": "number",
                "min": 10,
                "max": 500,
                "default": 40,
                "help_text": "Board height in mm.",
            },
        ]
        templates.append(
            {
                "id": f"pcb-{design_id}",
                "kind": "pcb",
                "title": notes,
                "description": f"Reference PCB design ({design_id}).",
                "fields": fields,
                "requires_native": False,
                "reference_design_id": design_id,
            }
        )
    return templates


def _all_templates() -> list[dict[str, Any]]:
    return [*_cad_templates(), *_pcb_board_templates(), *_reference_templates()]


def _template_by_id(template_id: str) -> dict[str, Any]:
    for template in _all_templates():
        if template["id"] == template_id:
            return template
    raise HTTPException(status_code=404, detail=f"Unknown template '{template_id}'")


def _template_422(field: str, allowed_range: dict[str, Any], value: Any) -> HTTPException:
    preset = allowed_range.get("preset")
    min_v = allowed_range.get("min")
    max_v = allowed_range.get("max")
    if min_v is not None or max_v is not None:
        bounds = f"allowed range {min_v}..{max_v}"
    elif allowed_range.get("allowed_values") is not None:
        bounds = f"allowed values: {', '.join(map(str, allowed_range['allowed_values']))}"
    else:
        bounds = "see allowed_range"
    if preset:
        bounds += f" (fab preset: {preset})"
    return HTTPException(
        status_code=422,
        detail={
            "field": field,
            "allowed_range": allowed_range,
            "value_received": value,
            "message": f"Field '{field}' is out of range: {bounds}; got {value}.",
        },
    )


def _validate_template_values(template: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for field in template.get("fields", []):
        name = field["name"]
        if name not in values:
            if field.get("default") is not None:
                value = field["default"]
            else:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "field": name,
                        "allowed_range": {"min": field.get("min"), "max": field.get("max")},
                        "value_received": None,
                        "message": f"Field '{name}' is required.",
                    },
                )
        else:
            value = values[name]
        if field.get("type") in ("number", "integer"):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise _template_422(name, {"min": field.get("min"), "max": field.get("max")}, value)
            num = float(value)
            if not math.isfinite(num):
                raise _template_422(name, {"min": field.get("min"), "max": field.get("max")}, value)
            min_v = field.get("min")
            max_v = field.get("max")
            min_excl = bool(field.get("min_exclusive"))
            if min_v is not None:
                if min_excl and num <= float(min_v):
                    raise _template_422(name, {"min": min_v, "max": max_v, "min_exclusive": True}, value)
                if (not min_excl) and num < float(min_v):
                    raise _template_422(name, {"min": min_v, "max": max_v, "min_exclusive": False}, value)
            if max_v is not None and num > float(max_v):
                raise _template_422(name, {"min": min_v, "max": max_v, "min_exclusive": min_excl}, value)
            if field.get("type") == "integer":
                if not num.is_integer():
                    raise _template_422(name, {"min": min_v, "max": max_v, "integer": True}, value)
                cleaned[name] = int(num)
            else:
                cleaned[name] = num
        else:
            allowed = field.get("allowed_values")
            if allowed is not None and value not in allowed:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "field": name,
                        "allowed_range": {"allowed_values": allowed},
                        "value_received": value,
                        "message": f"Field '{name}' must be one of: {', '.join(map(str, allowed))}.",
                    },
                )
            cleaned[name] = value
    return cleaned


@router.get("/templates", response_model=list[TemplateOut])
def list_templates() -> list[dict[str, Any]]:
    """Typed template catalog for the no-LLM create flow."""
    return _all_templates()


@router.post("/templates/{template_id}/generate")
async def generate_template(template_id: str, req: TemplateGenerateRequest) -> dict[str, Any]:
    template = _template_by_id(template_id)
    values = _validate_template_values(template, req.values or {})
    if template["kind"] == "cad":
        part_name = template["id"].removeprefix("cad-")
        # Bounds source of truth: part parameter specs / check_parameter_bounds.
        try:
            check_parameter_bounds(part_name, {k: float(v) for k, v in values.items()})
        except RequestValidationError as exc:
            # Convert to required 422 shape.
            field = None
            for f in template.get("fields", []):
                name = f["name"]
                if name in values:
                    try:
                        check_parameter_bounds(part_name, {name: float(values[name])})
                    except RequestValidationError:
                        field = name
                        break
            if field is None and template.get("fields"):
                field = template["fields"][0]["name"]
            fdef = next((f for f in template.get("fields", []) if f["name"] == field), {})
            raise _template_422(
                field or "parameters",
                {"min": fdef.get("min"), "max": fdef.get("max"), "min_exclusive": bool(fdef.get("min_exclusive"))},
                values.get(field),
            ) from exc
        parameters = {"type": part_name, "parameters": values, "outputs": list(DEFAULT_OUTPUTS)}
        return await asyncio.to_thread(job_manager.run_sync, "cad", "generate", parameters)

    if template["kind"] == "pcb":
        # Real PCB board templates generate via the PCB engine.
        if template.get("pcb_board"):
            preset_name = str(values.get("fab_preset") or "generic")
            preset = FAB_PRESETS.get(preset_name)
            if preset is None:
                raise _template_422("fab_preset", {"allowed_values": list(FAB_PRESETS.keys())}, preset_name)
            # Fab preset blocks bad boards before generation.
            for dim_name in ("width_mm", "height_mm"):
                dim_val = float(values.get(dim_name, 0))
                if dim_val < float(preset["min_board_mm"]):
                    raise _template_422(dim_name, {"min": preset["min_board_mm"], "max": preset["max_board_mm"], "preset": preset_name}, dim_val)
                if dim_val > float(preset["max_board_mm"]):
                    raise _template_422(dim_name, {"min": preset["min_board_mm"], "max": preset["max_board_mm"], "preset": preset_name}, dim_val)
            if float(values.get("track_width_mm", 0)) < float(preset["min_track_mm"]):
                raise _template_422("track_width_mm", {"min": preset["min_track_mm"], "max": 5, "preset": preset_name}, values.get("track_width_mm"))
            if float(values.get("clearance_mm", 0)) < float(preset["min_clearance_mm"]):
                raise _template_422("clearance_mm", {"min": preset["min_clearance_mm"], "max": 5, "preset": preset_name}, values.get("clearance_mm"))
            params = {
                "width_mm": values.get("width_mm", 50),
                "height_mm": values.get("height_mm", 40),
                "track_width_mm": values.get("track_width_mm", 0.2),
                "clearance_mm": values.get("clearance_mm", 0.2),
                "netlist": template.get("default_netlist") or {},
            }
            result = await asyncio.to_thread(job_manager.run_sync, "pcb", "generate", params)
            if isinstance(result, dict):
                result.setdefault("template_id", template["id"])
                result.setdefault("kind", "pcb")
            return result

        design_id = str(template.get("reference_design_id") or template["id"].removeprefix("pcb-"))
        # Validate dimensions already done. Use project-from-reference as the PCB operation.
        record = await project_from_reference(design_id)
        # Attach requested board settings (do not fake generation beyond reference copy).
        record.setdefault("metadata", {})
        record["metadata"]["template_values"] = values
        return {"success": True, "template_id": template["id"], "kind": "pcb", "record": record}

    raise HTTPException(status_code=400, detail=f"Unsupported template kind '{template.get('kind')}'")


@router.post("/requirements/execute", response_model=ToolResponse)
async def execute_requirement(req: RequirementRequest) -> dict:
    parsed = parse_requirement(req.text)
    domain = parsed["domain"]
    # CAD is the only domain whose engine takes a {type, parameters, outputs}
    # envelope; the bridged engines take their own parameter contract flat.
    # Assuming otherwise was why routing to them produced nonsense requests.
    if domain == "cad":
        parameters: dict[str, Any] = {
            "type": parsed["object"],
            "parameters": parsed["parameters"],
            "outputs": ["stl", "glb", "json"],
        }
    else:
        parameters = parsed["parameters"]
    return await asyncio.to_thread(
        job_manager.run_sync,
        domain,
        parsed["operation"],
        parameters,
    )


# ------------------------------------------------- Stage 4: intelligence ---


# Literature RAG routes share the same RagPipeline as LiteratureEngine.
_literature_rag = get_literature_pipeline()


def _local_llm() -> LLMAdapter:
    """The one provider-neutral LLM adapter used by every route."""
    return get_adapter()


async def _execute_tool(
    engine: str, operation: str, parameters: dict[str, Any]
) -> dict[str, Any]:
    return await asyncio.to_thread(job_manager.run_sync, engine, operation, parameters)


def _literature_ingest(body: dict[str, Any]) -> dict[str, Any]:
    """Ingest documents into `RagPipeline`; label embedding vs hash fallback."""
    return literature_ingest(body, pipeline=_literature_rag)


@router.post("/rag/ingest")
@router.post("/literature/ingest")
async def literature_rag_ingest(body: dict[str, Any]) -> dict[str, Any]:
    """Ingest documents into `RagPipeline`; label embedding vs hash fallback."""
    return _literature_ingest(body)


def _literature_query(body: dict[str, Any]) -> dict[str, Any]:
    """Query `RagPipeline`; responses always state embedding/fallback mode."""
    return literature_query(body, pipeline=_literature_rag)


@router.post("/rag/query")
@router.post("/literature/query")
async def literature_rag_query(body: dict[str, Any]) -> dict[str, Any]:
    """Query `RagPipeline`; responses always state embedding/fallback mode."""
    return _literature_query(body)


@router.post("/intelligence/stream-plan")
async def stream_plan(
    req: StreamPlanRequest,
    user: dict[str, Any] | None = Depends(optional_user),
):
    """Token-streamed plan over SSE (`text/event-stream`).

    With a model endpoint configured, delta tokens stream through as
    {"type":"delta","text":...} frames and a {"type":"final"} closes the
    stream carrying the *validated executable plan*:
    {"plan":{"source":"model","summary":...,"nodes":[...]}} — the nodes use
    exactly the shape POST /api/workflows/execute accepts, so a plan can be
    run unchanged. A reply whose plan can't be parsed / validated (no JSON,
    bad node shape, duplicate ids, unknown or cyclic dependencies, oversize)
    ends the stream with an honest
    {"type":"error","message":{"code":"plan_invalid", ...}} event instead of
    a plan the UI would have to interpret.

    Without a model, this degrades truthfully to the deterministic router:
    one executable node plus the call it already executed, labeled
    {"fallback":"deterministic_router"}. Never a fake token, never a stream
    pretending a model is attached.
    """

    def sse(event: dict[str, Any]) -> str:
        return f"data: {json.dumps(event, default=str)}\n\n"

    async def generate():
        llm = _local_llm()
        if llm.available():
            try:
                # M33 metering: only a model-backed plan costs a call —
                # the deterministic-router fallback below stays free.
                check_and_increment(
                    "llm_calls", user["user_id"] if user else None
                )
                chunks: list[str] = []
                for text in llm.stream(
                    build_plan_prompt(req.text), system=build_plan_system_prompt()
                ):
                    chunks.append(text)
                    yield sse({"type": "delta", "text": text})
                try:
                    parsed = parse_plan("".join(chunks))
                    nodes = validate_plan(parsed)
                except PlanError as exc:
                    yield sse(
                        {
                            "type": "error",
                            "message": {
                                "code": "plan_invalid",
                                "message": str(exc),
                            },
                        }
                    )
                    return
                yield sse(
                    {
                        "type": "final",
                        **plan_frame("model", parsed["summary"], nodes),
                    }
                )
                return
            except PlanLimitError as exc:
                # Over the daily limit: the honest error frame carries
                # the plan+limit message (code plan_limit_exceeded).
                yield sse({"type": "error", "message": exc.to_dict()})
                return
            except EngineExecutionError as exc:
                yield sse({"type": "error", "message": exc.to_dict()})
                return
        # No model attached: deterministic-router fallback, stated as such.
        try:
            parsed = parse_requirement(req.text)
            parameters = (
                {
                    "type": parsed["object"],
                    "parameters": parsed["parameters"],
                    "outputs": ["stl", "glb", "json"],
                }
                if parsed["domain"] == "cad"
                else parsed["parameters"]
            )
            envelope = await _execute_tool(
                parsed["domain"], parsed["operation"], parameters
            )
            fallback_node = WorkflowNode(
                id="n1",
                engine=parsed["domain"],
                operation=parsed["operation"],
                parameters=parameters,
                dependencies=[],
            )
            yield sse(
                {
                    "type": "final",
                    "fallback": "deterministic_router",
                    "tool": {
                        "engine": parsed["domain"],
                        "operation": parsed["operation"],
                        "parameters": parameters,
                    },
                    "job": envelope,
                    **plan_frame(
                        "deterministic_router",
                        f"{parsed['domain']}.{parsed['operation']} "
                        "(deterministic router — no model attached)",
                        [fallback_node],
                    ),
                }
            )
        except Exception as exc:  # noqa: BLE001 — router miss ends as an error event
            if isinstance(exc, TrinityError):
                yield sse({"type": "error", "message": exc.to_dict()})
            else:
                log.exception("stream_plan deterministic fallback failed")
                yield sse(
                    {
                        "type": "error",
                        "message": {
                            "code": "routing_error",
                            "message": "Deterministic planning failed; see server logs for details.",
                        },
                    }
                )

    return StreamingResponse(generate(), media_type="text/event-stream")


@router.post("/agents/{role}/run")
async def run_agent(
    role: str,
    req: AgentRunRequest,
    user: dict[str, Any] | None = Depends(optional_user),
) -> dict:
    """Multi-step agent run; degrades truthfully when no model is attached."""
    if role not in ("coder", "researcher"):
        raise RequestValidationError(
            "Unknown agent role",
            details={"role": role, "supported": ["coder", "researcher"]},
        )
    llm = _local_llm()
    if not llm.available():
        return refusal(role)
    # M33 metering: a model-backed agent run costs an llm_call (the
    # no-model refusal above is free). Over the limit → 402 via the
    # PlanLimitError handler in main.py.
    check_and_increment("llm_calls", user["user_id"] if user else None)
    prompt = req.prompt
    if role == "coder":
        result = await asyncio.to_thread(CoderAgent().run, prompt, llm, req.max_steps)
    else:
        result = await asyncio.to_thread(ResearcherAgent().run, prompt, llm, req.max_steps)
    return {"success": result["status"] == "completed", **result}


@router.post("/workflows/execute", response_model=WorkflowExecuteResponse)
async def execute_workflow(req: WorkflowExecuteRequest) -> dict:
    """Execute a multi-node DAG with per-node visible status.

    Nodes run in topological order on the job-manager contract; a failed
    node truthfully short-circuits its dependents (queued, never execute).
    Dependency parameters thread forward: a string parameter of the form
    `{node:<id>}.<dotted.path>` resolves against the upstream node's result
    when it ran successfully.
    """

    nodes = [
        WorkflowNode(
            id=n.id,
            engine=n.engine,
            operation=n.operation,
            parameters=dict(n.parameters),
            dependencies=list(n.dependencies),
        )
        for n in req.nodes
    ]
    try:
        ordered = ordered_nodes(nodes)
    except ValueError as exc:
        raise RequestValidationError(str(exc)) from exc

    reference = re.compile(r"\{node:([^}]+)\}\.([A-Za-z0-9_.]+)")
    results: dict[str, WorkflowNodeResult] = {}

    def lookup(node_id: str, path: str) -> Any:
        if path.startswith("result."):
            path = path[len("result.") :]  # walk inside the node result either way
        upstream = results.get(node_id)
        if upstream is None or upstream.status != "completed":
            raise RequestValidationError(
                f"Parameter references node '{node_id}' which did not complete"
            )
        current: Any = upstream.result
        for part in path.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                raise RequestValidationError(
                    f"Node '{node_id}' result has no '{path}'"
                )
        return current

    def resolve(value: Any) -> Any:
        """Substitute `{node:<id>}.<path>` references anywhere in a parameter
        value — exact-match strings become the value itself; strings that
        embed a reference inside larger text get string substitution."""
        if not isinstance(value, str):
            return value
        matches = list(reference.finditer(value))
        if not matches:
            return value
        if len(matches) == 1 and matches[0].span() == (0, len(value)):
            return lookup(matches[0].group(1).strip(), matches[0].group(2))
        result: Any = value
        for match in matches:
            found = lookup(match.group(1).strip(), match.group(2))
            result = result.replace(match.group(0), str(found))
        return result

    done: set[str] = set()
    output: list[dict[str, Any]] = []
    overall_success = True
    for node in ordered:
        blocked_deps = [
            dep for dep in node.dependencies if results[dep].status != "completed"
        ]
        if blocked_deps:
            record = WorkflowNodeResult(
                id=node.id,
                status="queued",
                errors=[
                    {
                        "code": "blocked_by_upstream",
                        "message": f"blocked: {', '.join(blocked_deps)} did not complete",
                    }
                ],
            )
            results[node.id] = record
            output.append(record.model_dump())
            continue

        failure: RequestValidationError | None = None
        resolved: dict[str, Any] = {}
        try:
            for key, value in node.parameters.items():
                resolved[key] = resolve(value)
        except RequestValidationError as exc:
            failure = exc

        if failure is not None:
            record = WorkflowNodeResult(
                id=node.id,
                status="failed",
                errors=[{"code": "parameter_error", "message": str(failure)}],
            )
            results[node.id] = record
            output.append(record.model_dump())
            overall_success = False
            continue

        envelope = await asyncio.to_thread(
            job_manager.run_sync, node.engine, node.operation, resolved
        )
        record = WorkflowNodeResult(
            id=node.id,
            status="completed" if envelope.get("success") else "failed",
            job_id=envelope.get("job_id", ""),
            result=envelope.get("result", {}),
            artifacts=list(envelope.get("artifacts", [])),
            errors=list(envelope.get("errors", [])),
        )
        results[node.id] = record
        output.append(record.model_dump())
        if envelope.get("success"):
            done.add(node.id)
        else:
            overall_success = False

    return WorkflowExecuteResponse(success=overall_success, nodes=output).model_dump()


# ------------------------------------------------- M13: self-update ---


@router.get("/update/check")
async def update_check() -> dict:
    """Honest availability answer; never downloads, never auto-applies."""
    info = await asyncio.to_thread(check_updates)
    if isinstance(info, UpdateInfo):
        return {
            "available": True,
            "version": info.version,
            "published_at": info.published_at,
            "size_bytes": info.size_bytes,
            "sha256": info.sha256,
        }
    # dict path: it already carries 'available': False plus a reason.
    return info


@router.post("/update/apply")
async def update_apply(req: UpdateApplyRequest) -> dict:
    """User-initiated only: prepare a hash-verified staged update.

    The swap itself happens at the next launcher boot (the running
    process cannot replace its own files on Windows).
    """
    if not req.confirm:
        return {
            "success": False,
            "errors": [{
                "code": "confirmation_required",
                "message": "POST /api/update/apply requires {\"confirm\": true}",
            }],
        }
    info = await asyncio.to_thread(check_updates)
    if not isinstance(info, UpdateInfo):
        return {
            "success": False,
            "errors": [{
                "code": "no_update_ready",
                "message": str(info.get("reason", "no update available")),
            }],
        }
    try:
        result = await asyncio.to_thread(apply_update, info)
    except ValueError as exc:
        log.warning("update package rejected during validation: %s", exc)
        safe_msg = (
            str(exc)
            if str(exc).startswith("update rejected:")
            else "Update archive validation failed; see server logs for details."
        )
        return {"success": False, "errors": [{"code": "update_rejected", "message": safe_msg}]}
    except (urllib.error.URLError, zipfile.BadZipFile, OSError):
        log.exception("update download or staging I/O failed")
        return {
            "success": False,
            "errors": [
                {
                    "code": "update_failed",
                    "message": "Update download or extraction failed; see server logs for details.",
                }
            ],
        }
    except Exception:  # noqa: BLE001 — keep raw internals/paths in server logs only
        log.exception("unexpected error while staging update")
        return {
            "success": False,
            "errors": [
                {
                    "code": "update_failed",
                    "message": "Update staging failed unexpectedly; see server logs for details.",
                }
            ],
        }
    return {"success": True, **result}


# M28: Trust pages (Item 12)
# -----------------------------------------------------------
# GET /api/trust/about       - About page
# GET /api/trust/privacy     - Privacy policy
# GET /api/trust/terms       - Terms of service
# GET /api/trust/ownership   - Design ownership statement
# All pages display "DRAFT, not legally reviewed" banner


@router.get("/trust/about")
def trust_about() -> dict[str, str]:
    """About trust page (Item 12)."""
    return {
        "title": "About Trinity AI",
        "content": TRINITY_ABOUT_TEXT,
        "banner": "DRAFT, not legally reviewed",
    }


@router.get("/trust/privacy")
def trust_privacy() -> dict[str, str]:
    """Privacy policy trust page (Item 12)."""
    return {
        "title": "Privacy Policy",
        "content": TRINITY_PRIVACY_POLICY,
        "banner": "DRAFT, not legally reviewed",
    }


@router.get("/trust/terms")
def trust_terms() -> dict[str, str]:
    """Terms of service trust page (Item 12)."""
    return {
        "title": "Terms of Service",
        "content": TRINITY_TERMS_OF_SERVICE,
        "banner": "DRAFT, not legally reviewed",
    }


@router.get("/trust/ownership")
def trust_ownership() -> dict[str, str]:
    """Design ownership trust page (Item 12)."""
    return {
        "title": "Design Ownership",
        "content": TRINITY_DESIGN_OWNERSHIP,
        "banner": "DRAFT, not legally reviewed",
    }


# M29: Error logging, analytics, feedback (Item 13)
# -----------------------------------------------------------
# POST /api/feedback         - Submit user feedback
# Logging: respect TRINITY_LOGGING_ENABLED


@router.post("/feedback")
def submit_feedback(feedback: dict[str, str]) -> dict[str, str]:
    """Submit user feedback (Item 13).

    Stores feedback at the endpoint specified by TRINITY_FEEDBACK_ENDPOINT.
    When TRINITY_ANALYTICS_ENABLED is true, also records analytics.
    """
    message = feedback.get("message", "")
    rating = feedback.get("rating", "")
    email = feedback.get("email", "")

    # Log the feedback
    feedback_log = get_logger("feedback")
    feedback_log.info(
        "feedback received",
        extra={
            "ctx": {
                "message": message,
                "rating": rating,
                "email": email,
            }
        },
    )

    # Send to feedback endpoint if configured; empty means local log only.
    feedback_endpoint = TRINITY_FEEDBACK_ENDPOINT
    if feedback_endpoint:
        try:
            payload = json.dumps(
                {"message": message, "rating": rating, "email": email}
            ).encode("utf-8")
            req = urllib.request.Request(
                feedback_endpoint,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                resp.read()
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
            # Expected transport/endpoint failures leave local feedback intact
            # without silently hiding non-transport programming bugs.
            feedback_log.warning(
                "feedback forwarding failed; kept locally: %s",
                exc,
                extra={"ctx": {"endpoint": feedback_endpoint}},
            )

    # Record analytics if enabled
    if TRINITY_ANALYTICS_ENABLED:
        # TODO: integrate with analytics pipeline
        pass

    return {"status": "stored", "message": "Feedback received thank you"}


# M30: Explain and Fix (A7)
# -----------------------------------------------------------
# GET /api/explain  � validate that every cited check id in a report exists
# POST /api/fix  � take a FAILED record and return patch suggestions with diff,
#                  save with snapshot, re-run inspect, show before/after,
#                  offer one-click restore (max 3 attempts)


@router.get("/explain", response_model=dict[str, Any])
def explain_report(record_id: str) -> dict[str, Any]:
    """Validate that every cited check id in the report exists and is resolvable.

    Returns a dict with:
    - ``valid``: True if all check ids are resolvable
    - ``checks``: list of ``{check_id, name, status, reason, location, hint}``
    - ``unresolved``: list of check ids that have no FIX_HINT
    - ``missing``: list of check ids referenced in prose but not in the record
    """
    try:
        rec = load_record(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    from src.engines.crosscheck.report import assemble_report, FIX_HINTS

    report = assemble_report(rec)
    checks = report["checks"]
    overall = report["overall_status"]

    # Build a map of check_id -> hint for all implemented checks
    hint_map: dict[str, str] = {}
    for check in checks:
        cid = check["check_id"]
        if cid in FIX_HINTS:
            hint_map[cid] = FIX_HINTS[cid]

    # Check which check ids have hints and which don't
    unresolved: list[str] = []
    resolved: list[dict[str, Any]] = []
    for check in checks:
        cid = check["check_id"]
        entry = {
            "check_id": cid,
            "name": check["name"],
            "status": check["status"],
            "reason": check["reason"],
            "location": check["location"],
        }
        if cid in FIX_HINTS:
            entry["hint"] = FIX_HINTS[cid]
            resolved.append(entry)
        else:
            unresolved.append(cid)
            entry["unresolved"] = True
            resolved.append(entry)

    return {
        "record_id": record_id,
        "overall_status": overall,
        "valid": len(unresolved) == 0,
        "checks": resolved,
        "unresolved": unresolved,
        "hint_map_count": len(hint_map),
    }


@router.post("/fix", response_model=dict[str, Any])
def fix_record(record_id: str, attempts: int = 1) -> dict[str, Any]:
    """Take a FAILED record and return patch suggestions with diff.

    The flow:
    1. Load the record and assemble the report
    2. If not FAILED, refuse
    3. Generate patch suggestions based on check failures
    4. Save a snapshot of the current state
    5. Return the diff and snapshot_id for the client to review
    6. After user confirmation, apply the patch, snapshot, re-run inspect

    Returns a dict with:
    - ``status``: ``"ready"`` if record is FAILED and snapshot saved
    - ``snapshot_id``: identifier for the saved snapshot
    - ``diff``: before/after diff of the record
    - ``attempts``: current attempt count (max 3)
    - ``can_retry``: True if attempts < 3
    """
    from src.engines.crosscheck.snapshots import take_snapshot
    from src.engines.crosscheck.check import FAIL, WARN
    from src.engines.crosscheck.report import assemble_report, FIX_HINTS

    try:
        rec = load_record(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    report = assemble_report(rec)

    if report["overall_status"] != "FAILED":
        raise HTTPException(
            status_code=400,
            detail=f"Record is not FAILED (status: {report['overall_status']}); only FAILED records can be fixed",
        )

    if attempts > 3:
        raise HTTPException(status_code=400, detail="Maximum of 3 fix attempts reached")

    # Generate patch suggestions based on check failures
    patches: list[dict[str, Any]] = []
    for check in report["checks"]:
        if check["status"] in (FAIL, WARN):
            cid = check["check_id"]
            hint = FIX_HINTS.get(cid, "")
            # Generate a patch suggestion based on the hint and location
            patch = {
                "check_id": cid,
                "status": check["status"],
                "suggestion": hint,
                "location": check["location"],
            }
            patches.append(patch)

    # Save a snapshot of the current state before any changes
    rec = load_record(record_id)
    snapshot_id = str(take_snapshot(rec, reason=f"fix_attempt_{attempts}"))

    # Build a diff-like summary (before state)
    diff_summary: dict[str, Any] = {
        "record_id": record_id,
        "overall_status": report["overall_status"],
        "check_count": len(report["checks"]),
        "fail_count": sum(1 for c in report["checks"] if c["status"] == "FAIL"),
        "warn_count": sum(1 for c in report["checks"] if c["status"] == "WARN"),
        "snapshot_id": snapshot_id,
        "patches": patches,
        "attempts": attempts,
        "can_retry": attempts < 3,
    }

    return {
        "status": "ready",
        "snapshot_id": snapshot_id,
        "diff": diff_summary,
        "attempts": attempts,
        "can_retry": attempts < 3,
    }


# M31: Fix propose / apply / restore (new flow) -----------------------------------
# -----------------------------------------------------------


@router.post("/fix/propose/{record_id}", response_model=dict[str, Any])
def fix_propose(
    record_id: str,
) -> dict[str, Any]:
    """Propose patches for a FAILED record (without snapshot).

    1. Load the record and assemble the report
    2. If not FAILED, refuse (400)
    3. Generate patch suggestions based on check failures
    4. Return the diff preview and unfixed check ids

    Returns a dict with:
    - ``status``: ``"proposed"`` when patches are ready
    - ``snapshot_id``: absent (no snapshot saved)
    - ``diff``: before-state summary
    - ``patches``: list of patch dicts (check_id, op, section, fields)
    - ``unfixed_ids``: list of check ids that still FAIL/WARN after patches
    - ``can_apply``: True when at least one patch applies
    """
    from src.engines.crosscheck.fix import FIX_RULES, NEEDS_MANUAL_CHANGE, generate_patch
    from src.engines.crosscheck.check import FAIL, WARN
    from src.engines.crosscheck.report import FIX_HINTS, assemble_report

    try:
        rec = load_record(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    report = assemble_report(rec)

    if report["overall_status"] != "FAILED":
        raise HTTPException(
            status_code=400,
            detail=f"Record is not FAILED (status: {report['overall_status']}); only FAILED records can be fixed",
        )

    # Generate patch suggestions for every FAIL/WARN check
    patches: list[dict[str, Any]] = []
    unfixed_ids: list[str] = []
    needs_manual_change: list[dict[str, Any]] = []

    for check in report["checks"]:
        if check["status"] not in (FAIL, WARN):
            continue
        cid = check["check_id"]
        patch = generate_patch(rec, cid)
        if patch is not None:
            patches.append(patch)
        else:
            # No safe automatic change: keep verdict evidence + say why.
            unfixed_ids.append(cid)
            rule = FIX_RULES.get(cid, {})
            check_reason = str(check.get("reason", "check is not PASS"))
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
                    "meaning": str(rule.get("meaning") or FIX_HINTS.get(cid, "")),
                    "safe_change": rule.get("safe_change"),
                    "no_safe_change_reason": no_safe,
                    "location": check.get("location", ""),
                }
            )

    # Build before-state diff summary
    diff_summary: dict[str, Any] = {
        "record_id": record_id,
        "overall_status": report["overall_status"],
        "check_count": len(report["checks"]),
        "fail_count": sum(1 for c in report["checks"] if c["status"] == "FAIL"),
        "warn_count": sum(1 for c in report["checks"] if c["status"] == "WARN"),
        "snapshot_id": None,
        "patches": patches,
        "needs_manual_change": needs_manual_change,
        "attempts": 0,
        "can_apply": len(patches) > 0,
    }

    return {
        "status": "proposed",
        "snapshot_id": None,
        "diff": diff_summary,
        "patches": patches,
        "unfixed_ids": unfixed_ids,
        "needs_manual_change": needs_manual_change,
        "can_apply": len(patches) > 0,
    }


@router.post("/fix/apply/{record_id}", response_model=dict[str, Any])
def fix_apply(
    record_id: str,
    patch: dict[str, Any],
) -> dict[str, Any]:
    """Apply a proposed patch to a FAILED record.

    1. Validate the patch shape and check staleness (refuse if the
       record has already been fixed)
    2. Mutate a deep copy of the record via ``apply_patch``
    3. Save the patched record (the pre-apply state was snapshotted first,
       reason ``fix:attempt-N``)
    4. Re-run ``assemble_report`` on the saved record for the "after"
       side
    5. Return before/after overall_status, fail counts, diff, made_worse
       flag, and a restore pointer

    The *attempts* count is derived from existing ``fix:attempt-*`` snapshots
    under the record; max 3 attempts (attempt 3 → next is 409).

    Returns a dict with:
    - ``status``: ``"applied"``
    - ``before``: overall_status, fail/warn counts from before
    - ``after``: overall_status, fail/warn counts from after
    - ``diff``: recursive path-based before/after diff
    - ``made_worse``: True if the after FAIL count exceeds the before FAIL count
    - ``restore_snapshot_id``: id of the pre-apply snapshot that restores
      the original record
    """
    from src.engines.crosscheck.fix import apply_patch
    from src.engines.crosscheck.snapshots import take_snapshot, list_snapshots
    from src.engines.crosscheck.report import assemble_report
    from src.engines.crosscheck.record import DesignRecordError

    # Load the record first so invalid/missing records report 404 directly.
    try:
        rec = load_record(record_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    # Derive current attempt count from existing fix:* snapshots. Do not
    # silently collapse unexpected storage errors to [] (which would bypass
    # the 3-attempt limit).
    try:
        existing_snapshots = list_snapshots(record_id)
    except FileNotFoundError:
        existing_snapshots = []
    except DesignRecordError as exc:
        log.exception("fix_apply snapshot history unreadable for %s", record_id)
        raise HTTPException(
            status_code=409,
            detail="Unable to verify fix attempt history safely; inspect server logs.",
        ) from exc

    attempt_num = 1
    for snap in existing_snapshots:
        reason = snap.get("reason", "")
        if reason and reason.startswith("fix:attempt-"):
            # Reasons are ``fix:attempt-<n>``; parse the trailing integer,
            # not ``int("attempt-3")`` which always raises ValueError.
            try:
                n = int(reason.rsplit("attempt-", 1)[1])
                if n >= attempt_num:
                    attempt_num = n + 1
            except ValueError:
                pass

    # Enforce max 3 attempts: attempt 4 is 409
    if attempt_num > 3:
        raise HTTPException(
            status_code=409,
            detail=f"Maximum of 3 fix attempts reached (attempt {attempt_num} requested)",
        )

    # Before-state snapshot (for the "before" side of the response)
    before_snapshot_id = str(
        take_snapshot(rec, reason=f"fix:attempt-{attempt_num}")
    )

    # Apply the patch
    new_record = apply_patch(rec, patch)
    if new_record is None:
        # Stale or invalid patch
        # Restore the before snapshot we just took; surface rollback failures explicitly.
        try:
            restore_snapshot(record_id, int(before_snapshot_id))
        except (DesignRecordError, OSError) as exc:
            log.exception(
                "fix_apply rollback restore failed for %s snapshot %s",
                record_id,
                before_snapshot_id,
            )
            raise HTTPException(
                status_code=500,
                detail=(
                    f"Patch is stale or invalid and snapshot rollback to "
                    f"{before_snapshot_id} failed; record may be in a degraded state."
                ),
            ) from exc
        raise HTTPException(
            status_code=400,
            detail="Patch is stale or invalid against the current record",
        )

    # Record before-state metrics
    before_report = assemble_report(rec)  # original, unmodified report
    before_overall = before_report["overall_status"]
    before_fail_count = sum(
        1 for c in before_report["checks"] if c["status"] == "FAIL"
    )
    before_warn_count = sum(
        1 for c in before_report["checks"] if c["status"] == "WARN"
    )

    # Re-run assemble_report on the *saved* patched record for the after side
    # First, save the patched record
    save_record(new_record, snapshot=False)  # write without extra snapshot

    # Now re-run assemble_report on the saved patched record
    # We need to load it back
    try:
        saved_rec = load_record(new_record.record_id)
    except DesignRecordError:
        # Fallback: the record we just built
        saved_rec = new_record

    after_report = assemble_report(saved_rec)
    after_overall = after_report["overall_status"]
    after_fail_count = sum(
        1 for c in after_report["checks"] if c["status"] == "FAIL"
    )
    after_warn_count = sum(
        1 for c in after_report["checks"] if c["status"] == "WARN"
    )

    # Compute the diff between before and after
    diff = record_diff(rec, saved_rec)

    # made_worse: True if after FAIL count exceeds before FAIL count
    made_worse = after_fail_count > before_fail_count

    return {
        "status": "applied",
        "before": {
            "overall_status": before_overall,
            "fail_count": before_fail_count,
            "warn_count": before_warn_count,
        },
        "after": {
            "overall_status": after_overall,
            "fail_count": after_fail_count,
            "warn_count": after_warn_count,
        },
        "diff": diff,
        "made_worse": made_worse,
        # Point at the pre-apply snapshot so restoring from the returned id
        # returns the original record rather than the already-patched state.
        "restore_snapshot_id": int(before_snapshot_id),
        "attempt": attempt_num,
    }


@router.post("/fix/restore/{record_id}", response_model=dict[str, Any])
def fix_restore(
    record_id: str,
    snapshot_id: int,
) -> dict[str, Any]:
    """Restore a prior snapshot, re-using the existing ``restore_snapshot``
    flow (which first snapshots the current state, then writes the chosen
    snapshot's record verbatim).

    Returns a dict with:
    - ``status``: ``"restored"``
    - ``restored_overall_status``: the overall status of the restored record
    - ``restored_fail_count``: FAIL count after restore
    - ``restored_warn_count``: WARN count after restore
    - ``restore_snapshot_id``: the snapshot that was restored
    """
    from src.engines.crosscheck.snapshots import restore_snapshot
    from src.engines.crosscheck.report import assemble_report

    # Restore the chosen snapshot. An unknown/invalid snapshot id is a
    # client error (404), never an unhandled 500.
    try:
        restored = restore_snapshot(record_id, snapshot_id)
    except DesignRecordError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    # Re-run assemble_report on the restored record
    report = assemble_report(restored)
    restored_overall = report["overall_status"]
    restored_fail_count = sum(
        1 for c in report["checks"] if c["status"] == "FAIL"
    )
    restored_warn_count = sum(
        1 for c in report["checks"] if c["status"] == "WARN"
    )

    return {
        "status": "restored",
        "restored_overall_status": restored_overall,
        "restored_fail_count": restored_fail_count,
        "restored_warn_count": restored_warn_count,
        "restore_snapshot_id": snapshot_id,
    }


# ------------------------------------------------- Unified engine endpoints ---
# One typed endpoint per engine: POST /api/engines/<engine> with a JSON
# body {"operation": "<op>", "parameters": {...}}. The request models in
# src/models/engine_contracts.py validate the operation name and the
# parameters at the API edge; the dumped parameters are handed to the
# engine through the job manager, so every call is a real tracked job.


def _engine_request_parameters(req: Any) -> dict[str, Any]:
    """Dump a validated typed request into the flat engine parameters."""
    return req.parameters.model_dump(mode="json", by_alias=True, exclude_none=True)


async def _dispatch_engine_request(engine: str, req: Any) -> dict[str, Any]:
    parameters = _engine_request_parameters(req)
    return await asyncio.to_thread(
        job_manager.run_sync, engine, req.operation, parameters
    )


@router.post("/engines/math", response_model=ToolResponse)
async def engines_math(req: MathEngineRequest) -> dict[str, Any]:
    """Typed math request; operation is "solve" or "evaluate"."""
    return await _dispatch_engine_request("math", req)


@router.post("/engines/cad", response_model=ToolResponse)
async def engines_cad(req: CadEngineRequest) -> dict[str, Any]:
    """Typed CAD request; operation is generate/validate/preview/export/families/nest/drawings."""
    return await _dispatch_engine_request("cad", req)


@router.post("/engines/pcb", response_model=ToolResponse)
async def engines_pcb(req: PcbEngineRequest) -> dict[str, Any]:
    """Typed PCB request; operation is generate/validate/export/add_net/add_track."""
    return await _dispatch_engine_request("pcb", req)


@router.post("/engines/firmware", response_model=ToolResponse)
async def engines_firmware(req: FirmwareEngineRequest) -> dict[str, Any]:
    """Typed firmware request; operation is create/select_mcu/configure_pin/configure_peripheral/generate/validate/build."""
    return await _dispatch_engine_request("firmware", req)


@router.post("/engines/verification", response_model=ToolResponse)
async def engines_verification(req: VerificationEngineRequest) -> dict[str, Any]:
    """Typed verification request; operation is "verify"."""
    return await _dispatch_engine_request("verification", req)


@router.post("/engines/crosscheck", response_model=ToolResponse)
async def engines_crosscheck(req: CrosscheckEngineRequest) -> dict[str, Any]:
    """Typed cross-check request; operation is "cross_check"."""
    return await _dispatch_engine_request("crosscheck", req)


@router.post("/engines/research", response_model=ToolResponse)
async def engines_research(req: ResearchEngineRequest) -> dict[str, Any]:
    """Typed research request; operation is "search"."""
    return await _dispatch_engine_request("research", req)


@router.post("/engines/robotics", response_model=ToolResponse)
async def engines_robotics(req: RoboticsEngineRequest) -> dict[str, Any]:
    """Typed robotics request; operation is kinematics/trajectory_plan."""
    return await _dispatch_engine_request("robotics", req)


@router.post("/engines/simulation", response_model=ToolResponse)
async def engines_simulation(req: SimulationEngineRequest) -> dict[str, Any]:
    """Typed simulation request; operation is simulate/simulate_spring_chain."""
    return await _dispatch_engine_request("simulation", req)


@router.post("/engines/vision", response_model=ToolResponse)
async def engines_vision(req: VisionEngineRequest) -> dict[str, Any]:
    """Typed vision request; operation is image_inspect/image_resize/image_grayscale/image_edges/image_stats/image_contours/image_match_features/document_parse."""
    return await _dispatch_engine_request("vision", req)


@router.post("/engines/literature", response_model=ToolResponse)
async def engines_literature(req: LiteratureEngineRequest) -> dict[str, Any]:
    """Typed literature request; operation is ingest/query, backed by the RagPipeline."""
    parameters = _engine_request_parameters(req)
    if req.operation == "ingest":
        payload = _literature_ingest(parameters)
    else:
        payload = _literature_query(parameters)
    return {
        "success": True,
        "engine": "literature",
        "operation": req.operation,
        "result": payload,
        "artifacts": [],
        "validation": None,
        "errors": [],
        "job_id": str(uuid.uuid4()),
    }


@router.post("/engines/{engine}")
async def engines_unknown_engine(engine: str) -> dict[str, Any]:
    """Fallback: unknown engine names are a 404, never a silent call."""
    registered = sorted({entry["name"] for entry in registry.list()})
    raise EngineNotFoundError(
        f"Unknown engine '{engine}'. Registered engines: {', '.join(registered)}",
        details={"available": registered},
    )


# ---------------------------------------------- unified prompt /run (Step 5) ---


@router.post("/run", response_model=RunResponse)
async def run(req: RunRequest) -> dict[str, Any]:
    """Run one prompt through router -> planner -> engines -> verification.

    Returns the deterministic answer, per-step statuses and results, real
    artifacts as files, engine calculations, document outputs and copied
    errors in a single response. No LLM is involved.
    """
    return await run_prompt(
        req.prompt,
        mode=req.mode,
        engine=req.engine,
        record_id=req.record_id,
        confirm=req.confirm,
        patch=req.patch,
        attachment_ids=req.attachment_ids,
    )
