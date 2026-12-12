"""Live Gerber fixture checks through the real native engine.

This automates the full fabrication loop:

1. run the real ``Trinity.exe --exec`` export for every request under
   ``tests/gerber-fixtures/src`` (``tools/gerber/generate.py``);
2. parse every produced Gerber and drill file independently with
   ``pcb-tools`` and assert layer completeness, units, outline bounds, and
   hole counts (``tools/gerber/validate.py``);
3. render the set with ``@tracespace/cli`` + ``sharp``
   (``tools/gerber/render.mjs``) and assert a PNG was produced per fixture.

The test skips only when the native executable is absent. The validator and
renderer dependencies are not app runtime dependencies; install them with
``python -m venv tools/gerber/.venv`` + ``pip install pcb-tools`` and
``npm install --prefix tools/gerber``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOL_ROOT = REPO_ROOT / "tools" / "gerber"
FIXTURE_ROOT = REPO_ROOT / "tests" / "gerber-fixtures"
EXPECTED_FIXTURES = {
    "a_2layer": {"holes": 0, "corner_radius_mm": 0.0, "has_drill": False},
    "b_drills": {"holes": 6, "corner_radius_mm": 0.0, "has_drill": True},
    "c_pour_rounded": {"holes": 2, "corner_radius_mm": 4.0, "has_drill": True},
}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _find_native_exe() -> Path | None:
    override = os.environ.get("TRINITY_NATIVE_EXEC", "").strip()
    if override and Path(override).is_file():
        return Path(override)
    deployed = (
        REPO_ROOT / "app" / "native" / "build" / "release-vcpkg" / "Release"
        / "Trinity.exe"
    )
    if deployed.is_file():
        return deployed
    candidates = list(REPO_ROOT.glob("app/native/build/**/Trinity.exe"))
    candidates.sort(key=lambda path: ("vcpkg" not in str(path).lower(), len(path.parts)))
    return candidates[0] if candidates else None


NATIVE_EXE = _find_native_exe()

if NATIVE_EXE is None:
    pytest.skip(
        "Trinity.exe not built; run scripts/build-native.ps1 or set "
        "TRINITY_NATIVE_EXEC",
        allow_module_level=True,
    )


def _validator_python() -> str:
    """Interpreter that can import pcb-tools (``gerber``)."""
    candidates = [
        TOOL_ROOT / ".venv" / "Scripts" / "python.exe",
        TOOL_ROOT / ".venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        probe = subprocess.run(
            [str(candidate), "-c", "import gerber"],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0:
            return str(candidate)
    probe = subprocess.run(
        [sys.executable, "-c", "import gerber"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode == 0:
        return sys.executable
    pytest.fail(
        "pcb-tools is required to validate the native Gerber output. Create "
        "tools/gerber/.venv and run `pip install pcb-tools` (see "
        "tests/gerber-fixtures/REPORT.md)."
    )


def _run(command: list[str], *, timeout: int, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def test_native_gerber_fixtures_export_validate_render(tmp_path: Path) -> None:
    out_root = tmp_path / "out"
    render_root = tmp_path / "renders"

    # 1. Real native export.
    generated = _run(
        [
            sys.executable,
            str(TOOL_ROOT / "generate.py"),
            "--exe",
            str(NATIVE_EXE),
            "--out",
            str(out_root),
        ],
        timeout=300,
    )
    assert generated.returncode == 0, (
        f"native export failed:\nstdout:\n{generated.stdout}\n"
        f"stderr:\n{generated.stderr}"
    )

    # 2. Independent pcb-tools validation.
    validated = _run(
        [
            _validator_python(),
            str(TOOL_ROOT / "validate.py"),
            "--out",
            str(out_root),
            "--json",
        ],
        timeout=300,
    )
    assert validated.returncode == 0, (
        f"pcb-tools validation failed:\nstdout:\n{validated.stdout}\n"
        f"stderr:\n{validated.stderr}"
    )
    report = json.loads(validated.stdout)
    assert report["ok"] is True
    assert set(report["fixtures"]) == set(EXPECTED_FIXTURES)

    for name, expected in EXPECTED_FIXTURES.items():
        fixture = report["fixtures"][name]
        assert fixture["ok"] is True, fixture["checks"]
        assert fixture["source"]["expected_holes"] == expected["holes"]
        assert fixture["source"]["corner_radius_mm"] == expected["corner_radius_mm"]
        assert fixture["warnings"] == {}, fixture["warnings"]
        required = {"F_Cu", "B_Cu", "F_Mask", "B_Mask", "F_Silkscreen", "Edge_Cuts"}
        assert required <= set(fixture["files"])
        for layer in required:
            facts = fixture["files"][layer]
            assert facts["error"] is None, (name, layer, facts["error"])
            assert facts["units"] == "metric", (name, layer, facts["units"])
            assert facts["primitive_count"] > 0, (name, layer)
        assert ("PTH_Drill" in fixture["files"]) is expected["has_drill"]
        if expected["has_drill"]:
            assert fixture["files"]["PTH_Drill"]["drill_count"] == expected["holes"]

        evidence = json.loads((out_root / name / "envelope.json").read_text(encoding="utf-8"))
        assert evidence["validation_status"] == "VALIDATED"
        assert evidence["drill_hole_count"] == expected["holes"]
        assert evidence["artifacts"], name
        suffixes = {Path(item["file"]).suffix.lower() for item in evidence["artifacts"]}
        assert {".gtl", ".gbl", ".gts", ".gbs", ".gto", ".gko"} <= suffixes
        assert (".drl" in suffixes) is expected["has_drill"]

    # 3. tracespace render to PNG.
    node = shutil.which("node")
    assert node is not None, "Node.js is required to render the fixture review sheets"
    cli = TOOL_ROOT / "node_modules" / "@tracespace" / "cli" / "index.js"
    sharp = TOOL_ROOT / "node_modules" / "sharp"
    assert cli.is_file() and sharp.is_dir(), (
        "renderer dependencies missing; run `npm install --prefix tools/gerber`"
    )
    rendered = _run(
        [
            node,
            str(TOOL_ROOT / "render.mjs"),
            "--out",
            str(out_root),
            "--renders",
            str(render_root),
        ],
        timeout=300,
    )
    assert rendered.returncode == 0, (
        f"tracespace render failed:\nstdout:\n{rendered.stdout}\n"
        f"stderr:\n{rendered.stderr}"
    )
    for name in EXPECTED_FIXTURES:
        png = render_root / f"{name}.png"
        assert png.is_file(), f"{name}: render missing"
        assert png.stat().st_size > 10_000, f"{name}: PNG looks empty"
        assert png.read_bytes()[:8] == PNG_SIGNATURE, f"{name}: not a PNG"
