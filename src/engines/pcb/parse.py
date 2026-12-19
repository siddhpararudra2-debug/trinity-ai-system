"""Parse uploaded PCB files: KiCad boards, Gerber layers and Excellon drill.

All three parsers are pure Python (no native Trinity.exe required) and report
measured facts only:

* ``.kicad_pcb``: Edge.Cuts board outline size, footprint references, values,
  footprint ids, positions and the nets attached to their pads;
* Gerber ``.gtl/.gbl/.gts/.gbs/.gto/.gko``: mapped layer name and the extents
  of the coordinate commands in ``%FS``/``%MO`` units (mm or inch);
* Excellon ``.drl``: tool diameters, hole count and coordinate extents in
  ``METRIC``/``INCH`` units.

Malformed input, missing outlines/coordinates and unsupported suffixes raise
RequestValidationError with a clear reason. Gerber extents are coordinate
extents (aperture widths and arc bulges are not included).
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from src.core.errors import ArtifactNotFoundError, RequestValidationError

GERBER_LAYER_MAP: dict[str, str] = {
    "gtl": "F.Cu",
    "gbl": "B.Cu",
    "gts": "F.Mask",
    "gbs": "B.Mask",
    "gto": "F.SilkS",
    "gko": "Edge.Cuts",
}
DRILL_SUFFIXES = frozenset({"drl"})
KICAD_PCB_SUFFIXES = frozenset({"kicad_pcb"})
SUPPORTED_PARSE_SUFFIXES = (
    "kicad_pcb",
    "drl",
    *GERBER_LAYER_MAP,
)


def _resolve_input(parameters: dict[str, Any]) -> tuple[Path, str]:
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
                f"No artifact '{artifact_id}' for pcb/parse",
                details={"artifact_id": artifact_id, "engine": "pcb"},
            ) from exc
        path = Path(ref.path)
        if not path.is_file():
            raise RequestValidationError(
                f"Artifact '{artifact_id}' has no file on disk",
                details={"artifact_id": artifact_id, "engine": "pcb"},
            )
    else:
        raise RequestValidationError(
            "Missing or invalid 'path' parameter for pcb/parse; "
            "provide 'path' or 'artifact_id'",
            details={"operation": "parse", "engine": "pcb"},
        )
    if not path.is_file():
        raise RequestValidationError(
            "PCB file does not exist", details={"path": str(path), "engine": "pcb"}
        )
    return path, artifact_id


def _read_text(path: Path, label: str) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise RequestValidationError(
            f"{label} file is not valid UTF-8 text",
            details={"path": str(path), "engine": "pcb"},
        ) from exc
    except OSError as exc:
        raise RequestValidationError(
            f"Could not read {label} file",
            details={"path": str(path), "reason": str(exc), "engine": "pcb"},
        ) from exc
    return text.lstrip("\ufeff")


def _clean(value: float) -> float:
    rounded = round(float(value), 6)
    return 0.0 if rounded == 0 else rounded


def _bbox_result(points: list[tuple[float, float]]) -> dict[str, Any]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    return {
        "bounding_box_mm": {
            "min_x": _clean(min_x),
            "min_y": _clean(min_y),
            "max_x": _clean(max_x),
            "max_y": _clean(max_y),
        },
        "width_mm": _clean(max_x - min_x),
        "height_mm": _clean(max_y - min_y),
    }


# ------------------------------------------------------------------ KiCad ---


class _SexprError(ValueError):
    pass


def _parse_sexpr(text: str) -> list[Any]:
    """Parse one KiCad S-expression into nested lists of strings."""
    root: list[Any] = []
    stack: list[list[Any]] = [root]
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char == "(":
            node: list[Any] = []
            stack[-1].append(node)
            stack.append(node)
            index += 1
            continue
        if char == ")":
            if len(stack) == 1:
                raise _SexprError("unbalanced closing parenthesis")
            stack.pop()
            index += 1
            continue
        if char == '"':
            index += 1
            chars: list[str] = []
            closed = False
            while index < length:
                c = text[index]
                if c == "\\":
                    index += 1
                    if index >= length:
                        raise _SexprError("unterminated escape sequence in string")
                    escaped = text[index]
                    chars.append(
                        {"n": "\n", "r": "\r", "t": "\t"}.get(escaped, escaped)
                    )
                    index += 1
                    continue
                if c == '"':
                    index += 1
                    closed = True
                    break
                chars.append(c)
                index += 1
            if not closed:
                raise _SexprError("unterminated quoted string")
            stack[-1].append("".join(chars))
            continue
        start = index
        while index < length and not text[index].isspace() and text[index] not in '()"':
            index += 1
        token = text[start:index]
        if token:
            stack[-1].append(token)
    if len(stack) != 1:
        raise _SexprError("unbalanced opening parenthesis")
    if len(root) != 1 or not isinstance(root[0], list):
        raise _SexprError("expected a single S-expression")
    return root[0]


def _head(node: Any) -> str:
    if isinstance(node, list) and node and isinstance(node[0], str):
        return node[0].lower()
    return ""


def _child(node: list[Any], name: str) -> list[Any] | None:
    for item in node[1:]:
        if isinstance(item, list) and _head(item) == name:
            return item
    return None


def _kicad_error(path: Path, message: str) -> RequestValidationError:
    return RequestValidationError(
        f"Failed to parse KiCad PCB: {message}",
        details={"path": str(path), "format": "kicad_pcb"},
    )


def _kicad_number(token: Any, path: Path, what: str) -> float:
    if not isinstance(token, str):
        raise _kicad_error(path, f"{what} is not a number")
    try:
        value = float(token)
    except ValueError as exc:
        raise _kicad_error(path, f"{what} is not a number: {token!r}") from exc
    if not math.isfinite(value):
        raise _kicad_error(path, f"{what} is not finite: {token!r}")
    return value


def _kicad_point(node: list[Any] | None, path: Path, what: str) -> tuple[float, float]:
    if node is None or len(node) < 3:
        raise _kicad_error(path, f"{what} has no x/y coordinates")
    return (
        _kicad_number(node[1], path, f"{what} x"),
        _kicad_number(node[2], path, f"{what} y"),
    )


def _node_layer(node: list[Any]) -> str:
    layer = _child(node, "layer")
    if layer is not None and len(layer) >= 2 and isinstance(layer[1], str):
        return layer[1]
    return ""


def _cardinal_arc_points(
    center: tuple[float, float], radius: float, start_angle: float, sweep: float
) -> list[tuple[float, float]]:
    cx, cy = center
    points = [
        (cx + radius * math.cos(start_angle), cy + radius * math.sin(start_angle)),
        (
            cx + radius * math.cos(start_angle + sweep),
            cy + radius * math.sin(start_angle + sweep),
        ),
    ]
    tau = 2.0 * math.pi
    for index in range(4):
        angle = index * math.pi / 2.0
        if sweep >= 0:
            delta = (angle - start_angle) % tau
            inside = delta <= sweep + 1e-9
        else:
            delta = (start_angle - angle) % tau
            inside = delta <= -sweep + 1e-9
        if inside:
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return points


def _arc_from_three_points(
    start: tuple[float, float], mid: tuple[float, float], end: tuple[float, float]
) -> list[tuple[float, float]]:
    sx, sy = start
    mx, my = mid
    ex, ey = end
    determinant = 2.0 * (sx * (my - ey) + mx * (ey - sy) + ex * (sy - my))
    if abs(determinant) < 1e-12:
        return [start, mid, end]
    s2 = sx * sx + sy * sy
    m2 = mx * mx + my * my
    e2 = ex * ex + ey * ey
    cx = (s2 * (my - ey) + m2 * (ey - sy) + e2 * (sy - my)) / determinant
    cy = (s2 * (ex - mx) + m2 * (sx - ex) + e2 * (mx - sx)) / determinant
    radius = math.hypot(sx - cx, sy - cy)
    start_angle = math.atan2(sy - cy, sx - cx)
    mid_angle = math.atan2(my - cy, mx - cx)
    end_angle = math.atan2(ey - cy, ex - cx)
    tau = 2.0 * math.pi
    ccw_end = (end_angle - start_angle) % tau
    ccw_mid = (mid_angle - start_angle) % tau
    if ccw_mid <= ccw_end + 1e-9:
        sweep = ccw_end
    else:
        sweep = -((start_angle - end_angle) % tau)
    return _cardinal_arc_points((cx, cy), radius, start_angle, sweep)


def _bezier_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if len(points) != 4:
        return points
    p0, p1, p2, p3 = points
    parameters = [0.0, 1.0]

    def value(axis: int, t: float) -> float:
        u = 1.0 - t
        return (
            u**3 * p0[axis]
            + 3 * u * u * t * p1[axis]
            + 3 * u * t * t * p2[axis]
            + t**3 * p3[axis]
        )

    for axis in (0, 1):
        a = -p0[axis] + 3 * p1[axis] - 3 * p2[axis] + p3[axis]
        b = 2 * (p0[axis] - 2 * p1[axis] + p2[axis])
        c = p1[axis] - p0[axis]
        if abs(a) < 1e-12:
            if abs(b) > 1e-12:
                parameters.append(-c / b)
            continue
        discriminant = b * b - 4 * a * c
        if discriminant < 0:
            continue
        root = math.sqrt(discriminant)
        parameters.extend(((-b + root) / (2 * a), (-b - root) / (2 * a)))
    pts = [
        (value(0, t), value(1, t))
        for t in parameters
        if -1e-9 <= t <= 1.0 + 1e-9
    ]
    return pts or list(points)


def _graphic_points(node: list[Any], path: Path) -> list[tuple[float, float]]:
    head = _head(node)
    if head in ("gr_line", "gr_rect"):
        start = _kicad_point(_child(node, "start"), path, f"{head} start")
        end = _kicad_point(_child(node, "end"), path, f"{head} end")
        return [start, end]
    if head == "gr_poly":
        pts_node = _child(node, "pts")
        if pts_node is None:
            raise _kicad_error(path, "gr_poly has no pts")
        points = [
            _kicad_point(item, path, "gr_poly xy")
            for item in pts_node[1:]
            if isinstance(item, list) and _head(item) == "xy"
        ]
        if not points:
            raise _kicad_error(path, "gr_poly has no xy points")
        return points
    if head == "gr_circle":
        center = _kicad_point(_child(node, "center"), path, "gr_circle center")
        end_node = _child(node, "end")
        radius_node = _child(node, "radius")
        if end_node is not None:
            end = _kicad_point(end_node, path, "gr_circle end")
            radius = math.hypot(end[0] - center[0], end[1] - center[1])
        elif radius_node is not None and len(radius_node) >= 2:
            radius = _kicad_number(radius_node[1], path, "gr_circle radius")
        else:
            raise _kicad_error(path, "gr_circle has no end or radius")
        return [
            (center[0] - radius, center[1] - radius),
            (center[0] + radius, center[1] + radius),
        ]
    if head == "gr_arc":
        start = _kicad_point(_child(node, "start"), path, "gr_arc start")
        end = _kicad_point(_child(node, "end"), path, "gr_arc end")
        mid_node = _child(node, "mid")
        if mid_node is not None:
            mid = _kicad_point(mid_node, path, "gr_arc mid")
            return _arc_from_three_points(start, mid, end)
        angle_node = _child(node, "angle")
        if angle_node is not None and len(angle_node) >= 2:
            angle = _kicad_number(angle_node[1], path, "gr_arc angle")
            # Legacy KiCad arc: start is the center, end is the arc start point.
            radius = math.hypot(end[0] - start[0], end[1] - start[1])
            start_angle = math.atan2(end[1] - start[1], end[0] - start[0])
            return _cardinal_arc_points(
                start, radius, start_angle, math.radians(angle)
            )
        # Shape without mid/angle is not a complete arc primitive.
        raise _kicad_error(path, "gr_arc has neither mid nor angle")
    if head == "gr_curve":
        pts_node = _child(node, "pts")
        if pts_node is None:
            raise _kicad_error(path, "gr_curve has no pts")
        points = [
            _kicad_point(item, path, "gr_curve xy")
            for item in pts_node[1:]
            if isinstance(item, list) and _head(item) == "xy"
        ]
        if not points:
            raise _kicad_error(path, "gr_curve has no xy points")
        return _bezier_points(points)
    raise _kicad_error(path, f"unsupported Edge.Cuts primitive '{head}'")


def _parse_kicad_pcb(path: Path, artifact_id: str) -> dict[str, Any]:
    text = _read_text(path, "KiCad PCB")
    try:
        root = _parse_sexpr(text)
    except _SexprError as exc:
        raise _kicad_error(path, str(exc)) from exc
    if not isinstance(root, list) or not root or _head(root) != "kicad_pcb":
        raise _kicad_error(path, "root must be (kicad_pcb ...)")

    layers: list[str] = []
    declared_nets: list[dict[str, Any]] = []
    net_by_id: dict[int, str] = {}
    thickness_mm: float | None = None
    footprint_nodes: list[list[Any]] = []
    edge_nodes: list[list[Any]] = []

    for node in root[1:]:
        if not isinstance(node, list) or not node:
            continue
        head = _head(node)
        if head == "layers":
            for item in node[1:]:
                if isinstance(item, list) and len(item) >= 2 and isinstance(item[1], str):
                    layers.append(item[1])
        elif head == "net" and len(node) >= 3:
            try:
                net_id = int(str(node[1]))
            except ValueError as exc:
                raise _kicad_error(path, f"invalid net id {node[1]!r}") from exc
            name = str(node[2])
            if name:
                declared_nets.append({"id": net_id, "name": name})
                net_by_id[net_id] = name
        elif head == "general":
            thickness = _child(node, "thickness")
            if thickness is not None and len(thickness) >= 2:
                thickness_mm = _kicad_number(
                    thickness[1], path, "general thickness"
                )
        elif head in ("footprint", "module"):
            footprint_nodes.append(node)
        elif head.startswith("gr_") and _node_layer(node) == "Edge.Cuts":
            edge_nodes.append(node)

    components: list[dict[str, Any]] = []
    for index, node in enumerate(footprint_nodes, start=1):
        footprint_id = (
            str(node[1])
            if len(node) > 1 and isinstance(node[1], str) and node[1].strip()
            else ""
        )
        if not footprint_id:
            raise _kicad_error(path, f"footprint #{index} has no footprint name")
        layer = _node_layer(node) or "F.Cu"
        at = _child(node, "at")
        if at is None:
            raise _kicad_error(path, f"footprint #{index} ({footprint_id}) has no position")
        numbers: list[float] = []
        for token in at[1:4]:
            if not isinstance(token, str):
                continue
            try:
                numbers.append(float(token))
            except ValueError:
                break
        if len(numbers) < 2:
            raise _kicad_error(path, f"footprint #{index} ({footprint_id}) has an invalid position")
        x_mm, y_mm = numbers[0], numbers[1]
        rotation_deg = numbers[2] if len(numbers) >= 3 else 0.0

        reference: str | None = None
        value: str | None = None
        component_nets: list[str] = []
        seen_nets: set[str] = set()
        for child in node[1:]:
            if not isinstance(child, list) or not child:
                continue
            child_head = _head(child)
            if child_head == "property" and len(child) >= 3:
                key = str(child[1])
                if key == "Reference":
                    reference = str(child[2])
                elif key == "Value":
                    value = str(child[2])
            elif child_head == "fp_text" and len(child) >= 3:
                kind = str(child[1]).lower()
                if kind == "reference":
                    reference = str(child[2])
                elif kind == "value":
                    value = str(child[2])
            elif child_head == "pad":
                net_node = _child(child, "net")
                if net_node is None or len(net_node) < 2:
                    continue
                net_name = ""
                if len(net_node) >= 3 and str(net_node[2]).strip():
                    net_name = str(net_node[2])
                else:
                    try:
                        net_name = net_by_id.get(int(str(net_node[1])), "")
                    except ValueError:
                        net_name = ""
                if net_name and net_name not in seen_nets:
                    seen_nets.add(net_name)
                    component_nets.append(net_name)
        if reference is None or not reference.strip():
            raise _kicad_error(
                path,
                f"footprint {footprint_id!r} at ({_clean(x_mm):g}, {_clean(y_mm):g}) "
                "has no reference",
            )
        reference = reference.strip()
        value_text = (value or "").strip()
        if ":" in footprint_id:
            library, footprint_name = footprint_id.split(":", 1)
        else:
            library, footprint_name = "", footprint_id
        part_name = value_text or footprint_name or reference
        components.append(
            {
                "ref": reference,
                "part": part_name,
                "value": part_name,
                "footprint": footprint_id,
                "footprint_library": library,
                "footprint_name": footprint_name,
                "layer": layer,
                "x_mm": _clean(x_mm),
                "y_mm": _clean(y_mm),
                "rotation_deg": _clean(rotation_deg),
                "nets": sorted(component_nets),
            }
        )

    outline_points: list[tuple[float, float]] = []
    for node in edge_nodes:
        outline_points.extend(_graphic_points(node, path))
    if not outline_points:
        raise _kicad_error(path, "no Edge.Cuts board outline geometry found")
    xs = [p[0] for p in outline_points]
    ys = [p[1] for p in outline_points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    width_mm = _clean(max_x - min_x)
    height_mm = _clean(max_y - min_y)
    if width_mm <= 0 or height_mm <= 0:
        raise _kicad_error(
            path,
            f"Edge.Cuts outline has non-positive size {width_mm:g} x {height_mm:g} mm",
        )

    declared_names = {item["name"] for item in declared_nets}
    used_names = sorted(
        {name for component in components for name in component["nets"]}
    )
    nets = list(declared_nets)
    for name in used_names:
        if name not in declared_names:
            nets.append({"id": None, "name": name})
    net_names = sorted(declared_names | set(used_names))

    result: dict[str, Any] = {
        "format": "kicad_pcb",
        "path": str(path),
        "artifact_id": artifact_id,
        "size_bytes": path.stat().st_size,
        "layers": layers,
        "width_mm": width_mm,
        "height_mm": height_mm,
        "outline": {
            "min_x_mm": _clean(min_x),
            "min_y_mm": _clean(min_y),
            "max_x_mm": _clean(max_x),
            "max_y_mm": _clean(max_y),
            "width_mm": width_mm,
            "height_mm": height_mm,
        },
        "components": components,
        "component_count": len(components),
        "nets": nets,
        "net_names": net_names,
        "net_count": len(net_names),
    }
    if thickness_mm is not None:
        result["thickness_mm"] = _clean(thickness_mm)
        result["board"] = {
            "width_mm": width_mm,
            "height_mm": height_mm,
            "thickness_mm": _clean(thickness_mm),
        }
    else:
        result["board"] = {"width_mm": width_mm, "height_mm": height_mm}
    return result


# ----------------------------------------------------------------- Gerber ---


_FS_RE = re.compile(r"^FS([LT])([AI])X(\d)(\d)Y(\d)(\d)$")
_MO_RE = re.compile(r"^MO(MM|IN)$")
_COORD_TOKEN_RE = re.compile(r"([XY])([+-]?\d+)")


def _gerber_value(
    token: str,
    specification: tuple[int, int],
    zero_mode: str,
    factor: float,
) -> float:
    sign = -1.0 if token.startswith("-") else 1.0
    digits = token.lstrip("+-")
    integer_digits, decimal_digits = specification
    if zero_mode == "T":
        total = integer_digits + decimal_digits
        if len(digits) < total:
            digits = digits.ljust(total, "0")
    return sign * (int(digits) / (10**decimal_digits)) * factor


def _parse_gerber(path: Path, suffix: str, artifact_id: str) -> dict[str, Any]:
    layer = GERBER_LAYER_MAP[suffix]
    text = _read_text(path, "Gerber")
    if text.count("%") % 2 != 0:
        raise RequestValidationError(
            "Failed to parse Gerber file: unbalanced % extended-command delimiters",
            details={"path": str(path), "format": "gerber"},
        )

    zero_mode: str | None = None
    x_spec: tuple[int, int] | None = None
    y_spec: tuple[int, int] | None = None
    units: str | None = None

    for match in re.finditer(r"%([^%]*)%", text, re.S):
        for command in match.group(1).split("*"):
            command = command.strip()
            if not command:
                continue
            if command.startswith("FS"):
                fs_match = _FS_RE.fullmatch(command)
                if fs_match is None:
                    raise RequestValidationError(
                        f"Failed to parse Gerber file: invalid %FS format specification {command!r}",
                        details={"path": str(path), "format": "gerber"},
                    )
                zero_mode = fs_match.group(1)
                if fs_match.group(2) != "A":
                    raise RequestValidationError(
                        "Failed to parse Gerber file: incremental coordinates "
                        "(%FS...I...) are not supported",
                        details={"path": str(path), "format": "gerber"},
                    )
                x_spec = (int(fs_match.group(3)), int(fs_match.group(4)))
                y_spec = (int(fs_match.group(5)), int(fs_match.group(6)))
            elif command.startswith("MO"):
                mo_match = _MO_RE.fullmatch(command)
                if mo_match is None:
                    raise RequestValidationError(
                        f"Failed to parse Gerber file: invalid %MO units specification {command!r}",
                        details={"path": str(path), "format": "gerber"},
                    )
                units = "mm" if mo_match.group(1) == "MM" else "inch"

    if x_spec is None or y_spec is None or zero_mode is None:
        raise RequestValidationError(
            "Failed to parse Gerber file: missing %FS coordinate format specification",
            details={"path": str(path), "format": "gerber"},
        )
    if units is None:
        raise RequestValidationError(
            "Failed to parse Gerber file: missing %MO units specification",
            details={"path": str(path), "format": "gerber"},
        )

    factor = 1.0 if units == "mm" else 25.4
    body = re.sub(r"%[^%]*%", "*", text, flags=re.S)
    current_x: float | None = None
    current_y: float | None = None
    points: list[tuple[float, float]] = []

    for raw_command in body.split("*"):
        command = raw_command.strip()
        if not command:
            continue
        upper = command.upper()
        if upper.startswith("G04"):
            continue
        tokens = _COORD_TOKEN_RE.findall(command)
        if not tokens:
            continue
        for axis, raw_value in tokens:
            if axis == "X":
                current_x = _gerber_value(raw_value, x_spec, zero_mode, factor)
            else:
                current_y = _gerber_value(raw_value, y_spec, zero_mode, factor)
        if current_x is None or current_y is None:
            raise RequestValidationError(
                "Failed to parse Gerber file: coordinate command omitted an axis "
                "before both X and Y were defined",
                details={"path": str(path), "format": "gerber"},
            )
        points.append((current_x, current_y))

    if not points:
        raise RequestValidationError(
            "Failed to parse Gerber file: file has no coordinate geometry",
            details={"path": str(path), "format": "gerber"},
        )

    extent = _bbox_result(points)
    return {
        "format": "gerber",
        "path": str(path),
        "artifact_id": artifact_id,
        "size_bytes": path.stat().st_size,
        "layer": layer,
        "extension": suffix,
        "units": units,
        "coordinate_format": {
            "zero_suppression": zero_mode,
            "notation": "absolute",
            "x": {"integer_digits": x_spec[0], "decimal_digits": x_spec[1]},
            "y": {"integer_digits": y_spec[0], "decimal_digits": y_spec[1]},
        },
        "coordinate_count": len(points),
        **extent,
    }


# ---------------------------------------------------------------- Excellon ---


_EXCELLON_COORD_RE = re.compile(r"([XY])([+-]?[0-9]*\.?[0-9]+)")
_EXCELLON_TOOL_DEF_RE = re.compile(r"^T(\d+)C([0-9]*\.?[0-9]+)")
_EXCELLON_TOOL_SELECT_RE = re.compile(r"^(?:G\d+)?T(\d+)$")


def _excellon_value(
    token: str,
    *,
    unit: str,
    zero_mode: str | None,
    decimal_digits: int | None,
) -> float:
    factor = 1.0 if unit == "mm" else 25.4
    if "." in token:
        return float(token) * factor
    sign = -1.0 if token.startswith("-") else 1.0
    digits = token.lstrip("+-")
    decimals = decimal_digits if decimal_digits is not None else (3 if unit == "mm" else 4)
    integer_digits = 3 if unit == "mm" else 2
    total = integer_digits + decimals
    if zero_mode == "LZ" and len(digits) < total:
        digits = digits.ljust(total, "0")
    return sign * (int(digits) / (10**decimals)) * factor


def _parse_drill(path: Path, suffix: str, artifact_id: str) -> dict[str, Any]:
    text = _read_text(path, "Excellon drill")
    unit: str | None = None
    zero_mode: str | None = None
    decimal_digits: int | None = None
    tool_defs: list[tuple[str, str]] = []
    current_x: float | None = None
    current_y: float | None = None
    points: list[tuple[float, float]] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        code = line.split(";", 1)[0].strip()
        if not code:
            continue
        upper = code.upper()
        if upper.startswith("METRIC") or upper.startswith("INCH"):
            parts = [part.strip() for part in upper.split(",")]
            unit = "mm" if parts[0] == "METRIC" else "inch"
            for part in parts[1:]:
                if part in ("TZ", "LZ"):
                    zero_mode = part
                elif re.fullmatch(r"\d+\.\d+", part):
                    _, decimals = part.split(".", 1)
                    decimal_digits = len(decimals)
            continue
        if upper == "M71":
            unit = "mm"
            continue
        if upper == "M72":
            unit = "inch"
            continue
        if upper in ("M48", "%", "M30", "FMAT,2") or upper.startswith("FMAT,"):
            if upper == "M30":
                break
            continue
        if upper in ("G90", "G91", "G05", "G00", "G01") or upper.startswith("G04"):
            continue
        tool_def = _EXCELLON_TOOL_DEF_RE.match(upper.replace(" ", ""))
        if tool_def:
            tool_defs.append(
                (f"T{int(tool_def.group(1))}", tool_def.group(2))
            )
            continue
        if "X" in upper or "Y" in upper:
            coord_tokens = _EXCELLON_COORD_RE.findall(code)
            if coord_tokens:
                if unit is None:
                    raise RequestValidationError(
                        "Failed to parse Excellon drill file: coordinates appear "
                        "before a METRIC/INCH units directive",
                        details={"path": str(path), "format": "drill"},
                    )
                for axis, raw_value in coord_tokens:
                    value_mm = _excellon_value(
                        raw_value,
                        unit=unit,
                        zero_mode=zero_mode,
                        decimal_digits=decimal_digits,
                    )
                    if axis.upper() == "X":
                        current_x = value_mm
                    else:
                        current_y = value_mm
                if current_x is None or current_y is None:
                    raise RequestValidationError(
                        "Failed to parse Excellon drill file: coordinate line omitted "
                        "an axis before both X and Y were defined",
                        details={"path": str(path), "format": "drill"},
                    )
                points.append((current_x, current_y))
                continue
        if _EXCELLON_TOOL_SELECT_RE.match(upper.replace(" ", "")):
            continue
        # Other control/mcode lines (e.g. G93, T0, M15/M16) carry no coordinates.

    if unit is None:
        raise RequestValidationError(
            "Failed to parse Excellon drill file: missing METRIC/INCH units directive",
            details={"path": str(path), "format": "drill"},
        )
    if not points:
        raise RequestValidationError(
            "Failed to parse Excellon drill file: file has no coordinate geometry",
            details={"path": str(path), "format": "drill"},
        )

    tools: list[dict[str, Any]] = []
    for tool_id, raw_diameter in tool_defs:
        try:
            diameter_mm = _excellon_value(
                raw_diameter,
                unit=unit,
                zero_mode=zero_mode,
                decimal_digits=decimal_digits,
            )
        except ValueError as exc:
            raise RequestValidationError(
                f"Failed to parse Excellon drill file: invalid tool diameter {raw_diameter!r}",
                details={"path": str(path), "format": "drill"},
            ) from exc
        tools.append({"tool": tool_id, "diameter_mm": _clean(diameter_mm)})
    tools.sort(key=lambda item: int(item["tool"][1:]))

    extent = _bbox_result(points)
    return {
        "format": "drill",
        "path": str(path),
        "artifact_id": artifact_id,
        "size_bytes": path.stat().st_size,
        "layer": "drill",
        "extension": suffix,
        "units": unit,
        "hole_count": len(points),
        "tool_count": len(tools),
        "tools": tools,
        **extent,
    }


def parse_pcb_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Parse a KiCad PCB, Gerber layer or Excellon drill file by suffix."""
    path, artifact_id = _resolve_input(parameters)
    suffix = path.suffix.lower().lstrip(".")
    if suffix not in SUPPORTED_PARSE_SUFFIXES:
        raise RequestValidationError(
            "Unsupported PCB file format for pcb/parse",
            details={
                "path": str(path),
                "suffix": suffix,
                "supported": list(SUPPORTED_PARSE_SUFFIXES),
            },
        )
    if path.stat().st_size == 0:
        raise RequestValidationError(
            "PCB file is empty",
            details={"path": str(path), "format": suffix, "engine": "pcb"},
        )
    if suffix in KICAD_PCB_SUFFIXES:
        return _parse_kicad_pcb(path, artifact_id)
    if suffix in GERBER_LAYER_MAP:
        return _parse_gerber(path, suffix, artifact_id)
    return _parse_drill(path, suffix, artifact_id)
