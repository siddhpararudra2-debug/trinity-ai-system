#!/usr/bin/env python3
"""Independent completeness and geometry validation for Gerber fixtures.

Parses every exported Gerber and drill file with ``pcb-tools`` (``import
gerber``) and asserts the checks the native exporter must earn:

* the six standard Gerber files exist, are non-empty and use KiCad/Protel
  extensions (``.gtl .gbl .gts .gbs .gto .gko``);
* a ``.drl`` file exists exactly when the source has holes;
* every file parses and reports the same metric unit system;
* the Edge_Cuts bounding box matches the source board dimensions and origin
  within 0.05 mm;
* the drill primitive count matches the source through-hole pads + vias;
* the Gerber layer count is the expected six files (two copper layers).

``pcb-tools 0.1.6`` opens files with the Python 2 mode ``'rU'``, which Python
3.12 rejects, so ``builtins.open`` is wrapped before importing ``gerber``.
The shim only strips the obsolete ``U`` flag.
"""

from __future__ import annotations

import argparse
import builtins
import json
import warnings
from pathlib import Path

_OPEN = builtins.open


def _compat_open(file, mode="r", *args, **kwargs):
    if isinstance(mode, str):
        mode = mode.replace("U", "")
    return _OPEN(file, mode, *args, **kwargs)


builtins.open = _compat_open

import gerber  # noqa: E402  (import after the Python 3.12 mode shim)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = REPO_ROOT / "tests" / "gerber-fixtures"
TOLERANCE_MM = 0.05
LAYER_SUFFIXES = {
    "F_Cu": ".gtl",
    "B_Cu": ".gbl",
    "F_Mask": ".gts",
    "B_Mask": ".gbs",
    "F_Silkscreen": ".gto",
    "Edge_Cuts": ".gko",
}
ALL_GERBER_SUFFIXES = set(LAYER_SUFFIXES.values())
DRILL_SUFFIX = ".drl"


def _check(name: str, passed: bool, detail: str) -> dict:
    return {"name": name, "passed": bool(passed), "detail": detail}


def load_design(request_path: Path) -> tuple[dict, str]:
    request = json.loads(request_path.read_text(encoding="utf-8"))
    parameters = request.get("parameters", {})
    design = parameters["design"]
    project = parameters.get("project") or "trinity_pcb"
    return design, project


def expected_holes(design: dict) -> int:
    components = {c["ref"]: c for c in design.get("components", [])}
    footprints = design.get("footprints", {})
    holes = 0
    for placement in design.get("placements", []):
        component = components.get(placement.get("ref"))
        if not component:
            continue
        footprint = footprints.get(component.get("footprint"))
        if not footprint:
            continue
        for pad in footprint.get("pads", []):
            if pad.get("kind") == "thru_hole":
                holes += 1
    holes += len(design.get("vias", []))
    return holes


def parse_file(path: Path) -> dict:
    """Parse one manufacturing file and return its observable facts."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            parsed = gerber.read(str(path))
        except Exception as exc:  # noqa: BLE001 - pcb-tools raises several parser classes
            return {
                "parsed": None,
                "error": f"{type(exc).__name__}: {exc}",
                "warnings": [f"{w.category.__name__}: {w.message}" for w in caught],
            }
    units = str(getattr(parsed, "units", "") or "").lower()
    primitives = list(getattr(parsed, "primitives", []))
    bounds = getattr(parsed, "bounds", None)
    drill_primitives = [
        primitive
        for primitive in primitives
        if type(primitive).__name__ == "Drill"
    ]
    file_warnings = [
        f"{w.category.__name__}: {w.message}"
        for w in caught
        if not issubclass(w.category, DeprecationWarning)
    ]
    return {
        "parsed": type(parsed).__name__,
        "units": units,
        "bounds": bounds,
        "primitive_count": len(primitives),
        "drill_count": len(drill_primitives),
        "warnings": file_warnings,
        "error": None,
    }


def validate_fixture(request_path: Path, out_root: Path) -> dict:
    name = request_path.stem
    design, project = load_design(request_path)
    board = design.get("board", {})
    expected_gerber = {
        layer: f"{project}-{layer}{suffix}"
        for layer, suffix in LAYER_SUFFIXES.items()
    }
    drill_name = f"{project}-PTH{DRILL_SUFFIX}"
    destination = out_root / name
    holes = expected_holes(design)

    checks: list[dict] = []
    files: dict[str, dict] = {}
    warnings_seen: dict[str, list[str]] = {}
    errors: list[str] = []

    present_gerber = sorted(
        path.name for path in destination.glob("*") if path.suffix.lower() in ALL_GERBER_SUFFIXES
    )
    present_drill = sorted(
        path.name for path in destination.glob("*") if path.suffix.lower() == DRILL_SUFFIX
    )

    missing = [
        f"{layer} ({filename})"
        for layer, filename in expected_gerber.items()
        if not (destination / filename).is_file()
    ]
    checks.append(
        _check(
            "required_gerber_files",
            not missing,
            "all six standard layers present"
            if not missing
            else f"missing: {', '.join(missing)}",
        )
    )
    checks.append(
        _check(
            "standard_extensions",
            present_gerber == sorted(expected_gerber.values())
            and len(present_drill) <= 1,
            f"gerber: {present_gerber}; drill: {present_drill}",
        )
    )
    drill_expected = holes > 0
    drill_present = (destination / drill_name).is_file()
    checks.append(
        _check(
            "drill_file_presence",
            drill_present == drill_expected,
            f"holes={holes}, drill_present={drill_present}",
        )
    )

    for layer, filename in expected_gerber.items():
        path = destination / filename
        if not path.is_file():
            errors.append(f"{layer}: file missing")
            continue
        if path.stat().st_size <= 0:
            errors.append(f"{layer}: file is empty")
            continue
        facts = parse_file(path)
        files[layer] = facts
        if facts["warnings"]:
            warnings_seen[filename] = facts["warnings"]
        if facts["error"]:
            errors.append(f"{layer}: {facts['error']}")

    drill_facts = None
    if drill_present:
        drill_path = destination / drill_name
        drill_facts = parse_file(drill_path)
        files["PTH_Drill"] = drill_facts
        if drill_facts["warnings"]:
            warnings_seen[drill_name] = drill_facts["warnings"]
        if drill_facts["error"]:
            errors.append(f"PTH_Drill: {drill_facts['error']}")

    parsed_files = [facts for facts in files.values() if facts.get("error") is None]
    checks.append(
        _check(
            "all_files_parse",
            not errors and len(parsed_files) == len(files),
            "; ".join(errors) if errors else f"parsed {len(parsed_files)} files",
        )
    )

    units = sorted({facts.get("units", "") for facts in parsed_files})
    checks.append(
        _check(
            "consistent_metric_units",
            units == ["metric"],
            f"units: {units}",
        )
    )

    non_empty_layers = []
    empty_layers = []
    for layer in LAYER_SUFFIXES:
        facts = files.get(layer)
        if facts and facts.get("error") is None and facts["primitive_count"] > 0:
            non_empty_layers.append(layer)
        else:
            empty_layers.append(layer)
    checks.append(
        _check(
            "non_empty_layers",
            not empty_layers,
            f"non-empty: {non_empty_layers}; empty: {empty_layers}",
        )
    )

    edge = files.get("Edge_Cuts", {})
    bounds = edge.get("bounds")
    if edge.get("error") is None and bounds:
        (xmin, xmax), (ymin, ymax) = bounds
        width = float(xmax) - float(xmin)
        height = float(ymax) - float(ymin)
        origin = board.get("origin_mm", {"x": 0.0, "y": 0.0})
        width_error = abs(width - float(board.get("width_mm", 0.0)))
        height_error = abs(height - float(board.get("height_mm", 0.0)))
        x_error = abs(float(xmin) - float(origin.get("x", 0.0)))
        y_error = abs(float(ymin) - float(origin.get("y", 0.0)))
        passed = all(
            error <= TOLERANCE_MM + 1e-6
            for error in (width_error, height_error, x_error, y_error)
        )
        detail = (
            f"bbox {width:.3f} x {height:.3f} mm at "
            f"({xmin:.3f}, {ymin:.3f}); source "
            f"{float(board.get('width_mm', 0.0)):.3f} x "
            f"{float(board.get('height_mm', 0.0)):.3f} mm at "
            f"({float(origin.get('x', 0.0)):.3f}, "
            f"{float(origin.get('y', 0.0)):.3f}); "
            f"errors w={width_error:.4f} h={height_error:.4f} "
            f"x={x_error:.4f} y={y_error:.4f}"
        )
    else:
        passed = False
        detail = "Edge_Cuts did not parse to a bounding box"
    checks.append(_check("outline_bbox", passed, detail))

    actual_gerber_count = len(present_gerber)
    checks.append(
        _check(
            "layer_count",
            actual_gerber_count == len(LAYER_SUFFIXES),
            f"gerber files={actual_gerber_count}, expected={len(LAYER_SUFFIXES)}",
        )
    )

    if drill_expected and drill_facts is not None and drill_facts.get("error") is None:
        actual_holes = drill_facts["drill_count"]
        checks.append(
            _check(
                "drill_hole_count",
                actual_holes == holes,
                f"drill primitives={actual_holes}, source holes={holes}",
            )
        )
    elif not drill_expected:
        checks.append(
            _check(
                "drill_hole_count",
                not drill_present and drill_facts is None,
                f"source holes={holes}, no drill file emitted",
            )
        )
    else:
        checks.append(_check("drill_hole_count", False, "drill file did not parse"))

    ok = all(check["passed"] for check in checks)
    return {
        "name": name,
        "project": project,
        "ok": ok,
        "source": {
            "width_mm": board.get("width_mm"),
            "height_mm": board.get("height_mm"),
            "corner_radius_mm": board.get("corner_radius_mm", 0.0),
            "expected_holes": holes,
        },
        "files": files,
        "warnings": warnings_seen,
        "checks": checks,
    }


def validate_all(
    source_root: Path, out_root: Path, names: list[str] | None = None
) -> dict:
    requests = sorted(source_root.glob("*.json"))
    if names:
        wanted = set(names)
        requests = [path for path in requests if path.stem in wanted]
    fixtures = [validate_fixture(path, out_root) for path in requests]
    return {
        "ok": all(item["ok"] for item in fixtures),
        "tolerance_mm": TOLERANCE_MM,
        "fixtures": {item["name"]: item for item in fixtures},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--src", default=str(FIXTURE_ROOT / "src"), help="Fixture request directory"
    )
    parser.add_argument(
        "--out", default=str(FIXTURE_ROOT / "out"), help="Export output directory"
    )
    parser.add_argument(
        "--fixture", action="append", default=[], help="Only this fixture (repeatable)"
    )
    parser.add_argument("--json", action="store_true", help="Print JSON report")
    args = parser.parse_args(argv)

    report = validate_all(
        Path(args.src), Path(args.out), [name for name in args.fixture] or None
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for name, fixture in report["fixtures"].items():
            status = "PASS" if fixture["ok"] else "FAIL"
            print(f"[{status}] {name}")
            for check in fixture["checks"]:
                mark = "ok" if check["passed"] else "FAIL"
                print(f"  [{mark}] {check['name']}: {check['detail']}")
            for filename, messages in fixture["warnings"].items():
                for message in messages:
                    print(f"  [warn] {filename}: {message}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
