"""Parse uploaded CAD files (STEP/STL) with the OpenCascade kernel.

Parsed facts are measured from the real file: bounding box, size and
solid/shell/face counts. STEP and STL import need the optional OCP bindings
(the same kernel STEP export uses); without them the parse operation raises
``CapabilityUnavailableError`` with ``CAD_KERNEL_UNAVAILABLE`` and never
fabricates geometry facts. Both readers report geometry in millimetres
(STEP unit is set to MM before reading; STL coordinates are unitless and
treated as mm, which is how the rest of the CAD engine writes STL).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.core.errors import (
    ArtifactNotFoundError,
    CapabilityUnavailableError,
    RequestValidationError,
)

SUPPORTED_PARSE_SUFFIXES = ("step", "stp", "stl")
_STEP_SUFFIXES = frozenset({"step", "stp"})


def _resolve_input(parameters: dict[str, Any]) -> tuple[Path, str]:
    """Resolve ``path`` or an uploaded ``artifact_id`` like the vision engine."""
    raw_path = parameters.get("path")
    raw_id = parameters.get("artifact_id")
    artifact_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else ""
    if isinstance(raw_path, str) and raw_path.strip():
        path = Path(raw_path.strip())
    elif artifact_id:
        from src.artifacts.manager import artifact_manager  # noqa: PLC0415

        try:
            ref = artifact_manager.get(artifact_id)
        except ArtifactNotFoundError as exc:
            raise RequestValidationError(
                f"No artifact '{artifact_id}' for cad/parse",
                details={"artifact_id": artifact_id, "engine": "cad"},
            ) from exc
        path = Path(ref.path)
        if not path.is_file():
            raise RequestValidationError(
                f"Artifact '{artifact_id}' has no file on disk",
                details={"artifact_id": artifact_id, "engine": "cad"},
            )
    else:
        raise RequestValidationError(
            "Missing or invalid 'path' parameter for cad/parse; "
            "provide 'path' or 'artifact_id'",
            details={"operation": "parse", "engine": "cad"},
        )
    if not path.is_file():
        raise RequestValidationError(
            "CAD file does not exist", details={"path": str(path), "engine": "cad"}
        )
    return path, artifact_id


def _require_kernel(fmt: str) -> dict[str, Any]:
    """Refuse honestly when the optional OpenCascade bindings are absent."""
    from src.engines.cad import step as cad_step  # noqa: PLC0415

    info = cad_step.kernel_info()
    if not info.get("available"):
        reason = str(info.get("reason") or "")
        if "CAD_KERNEL_UNAVAILABLE" not in reason:
            reason = (
                "CAD_KERNEL_UNAVAILABLE: STEP/STL parsing needs OpenCascade "
                "(pip install cadquery)"
                + (f" ({reason})" if reason else "")
            )
        raise CapabilityUnavailableError(
            reason,
            details={
                "code": "CAD_KERNEL_UNAVAILABLE",
                "format": fmt,
                "engine": "cad",
                "operation": "parse",
            },
        )
    return info


def _clean(value: float) -> float:
    rounded = round(float(value), 6)
    return 0.0 if rounded == 0 else rounded


def _count(shape: Any, kind: Any, explorer_cls: Any) -> int:
    explorer = explorer_cls(shape, kind)
    total = 0
    while explorer.More():
        total += 1
        explorer.Next()
    return total


def _parse_shape(
    shape: Any,
    *,
    fmt: str,
    extension: str,
    path: Path,
    artifact_id: str,
    kernel_info: dict[str, Any],
) -> dict[str, Any]:
    from OCP.Bnd import Bnd_Box  # noqa: PLC0415
    from OCP.BRepBndLib import BRepBndLib  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415

    solids = _count(shape, TopAbs_SOLID, TopExp_Explorer)
    shells = _count(shape, TopAbs_SHELL, TopExp_Explorer)
    faces = _count(shape, TopAbs_FACE, TopExp_Explorer)
    if faces <= 0:
        raise RequestValidationError(
            f"{fmt.upper()} file contains no face geometry",
            details={
                "path": str(path),
                "format": fmt,
                "face_count": faces,
                "solid_count": solids,
                "shell_count": shells,
            },
        )

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    bounds = box.Get()
    if len(bounds) != 6:
        raise RequestValidationError(
            f"Could not measure {fmt.upper()} geometry bounds",
            details={"path": str(path), "format": fmt},
        )
    xmin, ymin, zmin, xmax, ymax, zmax = (_clean(v) for v in bounds)
    size = {
        "x": _clean(xmax - xmin),
        "y": _clean(ymax - ymin),
        "z": _clean(zmax - zmin),
    }
    result: dict[str, Any] = {
        "format": fmt,
        "extension": extension,
        "path": str(path),
        "artifact_id": artifact_id,
        "size_bytes": path.stat().st_size,
        "bounding_box_mm": {
            "min": [xmin, ymin, zmin],
            "max": [xmax, ymax, zmax],
        },
        "size_mm": size,
        "solid_count": solids,
        "shell_count": shells,
        "face_count": faces,
        "kernel": str(kernel_info.get("kernel") or "opencascade"),
    }
    if fmt == "stl":
        result["triangle_count"] = faces
    return result


def _read_step(
    path: Path,
    *,
    extension: str,
    artifact_id: str,
    kernel_info: dict[str, Any],
) -> dict[str, Any]:
    from OCP.Interface import Interface_Static  # noqa: PLC0415
    from OCP.STEPControl import STEPControl_Reader  # noqa: PLC0415

    Interface_Static.SetCVal_s("xstep.cascade.unit", "MM")
    reader = STEPControl_Reader()
    status = reader.ReadFile(str(path))
    status_name = str(status).rsplit(".", 1)[-1]
    if status_name != "IFSelect_RetDone":
        raise RequestValidationError(
            f"Failed to read STEP file (kernel status {status_name})",
            details={"path": str(path), "format": "step", "status": status_name},
        )
    roots = int(reader.TransferRoots())
    if roots <= 0:
        raise RequestValidationError(
            "STEP file contains no transferable geometry",
            details={"path": str(path), "format": "step", "transferred_roots": roots},
        )
    shape = reader.OneShape()
    if shape.IsNull():
        raise RequestValidationError(
            "STEP reader returned an empty shape",
            details={"path": str(path), "format": "step"},
        )
    return _parse_shape(
        shape,
        fmt="step",
        extension=extension,
        path=path,
        artifact_id=artifact_id,
        kernel_info=kernel_info,
    )


def _read_stl(
    path: Path,
    *,
    extension: str,
    artifact_id: str,
    kernel_info: dict[str, Any],
) -> dict[str, Any]:
    from OCP.StlAPI import StlAPI_Reader  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Shape  # noqa: PLC0415

    shape = TopoDS_Shape()
    ok = StlAPI_Reader().Read(shape, str(path))
    if not ok or shape.IsNull():
        raise RequestValidationError(
            "Failed to read STL file: not a valid STL mesh",
            details={"path": str(path), "format": "stl"},
        )
    return _parse_shape(
        shape,
        fmt="stl",
        extension=extension,
        path=path,
        artifact_id=artifact_id,
        kernel_info=kernel_info,
    )


def parse_cad_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Parse a STEP/STP/STL file and return measured geometry facts."""
    path, artifact_id = _resolve_input(parameters)
    suffix = path.suffix.lower().lstrip(".")
    if suffix not in SUPPORTED_PARSE_SUFFIXES:
        raise RequestValidationError(
            "Unsupported CAD file format for cad/parse",
            details={
                "path": str(path),
                "suffix": suffix,
                "supported": list(SUPPORTED_PARSE_SUFFIXES),
            },
        )
    if path.stat().st_size == 0:
        raise RequestValidationError(
            "CAD file is empty",
            details={"path": str(path), "format": "step" if suffix in _STEP_SUFFIXES else "stl"},
        )
    fmt = "step" if suffix in _STEP_SUFFIXES else "stl"
    kernel_info = _require_kernel(fmt)
    if fmt == "step":
        return _read_step(
            path,
            extension=suffix,
            artifact_id=artifact_id,
            kernel_info=kernel_info,
        )
    return _read_stl(
        path,
        extension=suffix,
        artifact_id=artifact_id,
        kernel_info=kernel_info,
    )
