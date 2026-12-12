#!/usr/bin/env python3
"""Generate the committed Gerber fixture outputs with the real native engine.

For every ``tests/gerber-fixtures/src/*.json`` request this runs the actual
``Trinity.exe --exec`` export (never a stub), copies the manufacturing files
into ``tests/gerber-fixtures/out/<fixture>/`` and writes a small
``envelope.json`` evidence file. The test suite and the checked-in outputs use
the same code path.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = REPO_ROOT / "tests" / "gerber-fixtures"
GERBER_SUFFIXES = {".gtl", ".gbl", ".gts", ".gbs", ".gto", ".gko"}
DRILL_SUFFIX = ".drl"
EXPORT_SUFFIXES = GERBER_SUFFIXES | {DRILL_SUFFIX}


def find_native_exe() -> Path | None:
    override = os.environ.get("TRINITY_NATIVE_EXEC", "")
    if override and Path(override).is_file():
        return Path(override)
    deployed = (
        REPO_ROOT / "app" / "native" / "build" / "release-vcpkg" / "Release"
        / "Trinity.exe"
    )
    if deployed.is_file():
        return deployed
    candidates = list(REPO_ROOT.glob("app/native/build/**/Trinity.exe"))
    candidates.sort(key=lambda p: ("vcpkg" not in str(p).lower(), len(p.parts)))
    return candidates[0] if candidates else None


def find_qt_bin() -> Path | None:
    candidates: list[Path] = []
    configured = os.environ.get("TRINITY_QT_BIN", "")
    if configured:
        candidates.append(Path(configured))
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry:
            candidates.append(Path(entry))
    qt_root = Path("C:/Qt")
    if qt_root.is_dir():
        versions = sorted(
            (p for p in qt_root.iterdir() if p.is_dir()),
            key=lambda p: p.name,
            reverse=True,
        )
        for version in versions:
            for kit in sorted(p for p in version.iterdir() if p.is_dir()):
                candidates.append(kit / "bin")
    for candidate in candidates:
        if (candidate / "Qt6Core.dll").is_file():
            return candidate
    return None


def child_env(exe: Path) -> dict[str, str]:
    env = dict(os.environ)
    prepend = [str(exe.resolve().parent)]
    qt_bin = find_qt_bin()
    if qt_bin is not None:
        prepend.insert(0, str(qt_bin))
    path_key = "PATH" if "PATH" in env else "Path"
    env[path_key] = os.pathsep.join([*prepend, env.get(path_key, "")])
    return env


def run_fixture(exe: Path, request_path: Path, out_root: Path) -> dict:
    name = request_path.stem
    request = json.loads(request_path.read_text(encoding="utf-8"))
    proc = subprocess.run(
        [str(exe), "--exec"],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=child_env(exe),
        timeout=180,
        check=False,
    )
    lines = [
        line for line in proc.stdout.splitlines() if line.strip().startswith("{")
    ]
    if not lines:
        raise RuntimeError(
            f"{name}: no JSON envelope (exit {proc.returncode}): "
            f"{proc.stderr[-800:]}"
        )
    envelope = json.loads(lines[-1])
    if not envelope.get("success"):
        errors = json.dumps(envelope.get("errors"), indent=2)
        raise RuntimeError(f"{name}: native export failed: {errors}")

    destination = out_root / name
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)

    artifacts: list[dict] = []
    for artifact in envelope.get("pending_artifacts", []):
        source = Path(artifact["path"])
        if source.suffix.lower() not in EXPORT_SUFFIXES:
            continue
        target = destination / source.name
        shutil.copy2(source, target)
        artifacts.append(
            {
                "type": artifact["type"],
                "file": target.name,
                "bytes": target.stat().st_size,
            }
        )

    present = {Path(item["file"]).suffix.lower() for item in artifacts}
    missing = GERBER_SUFFIXES - present
    if missing:
        raise RuntimeError(f"{name}: missing required artifacts: {sorted(missing)}")

    result = envelope.get("result", {})
    evidence = {
        "success": bool(envelope.get("success")),
        "validation_status": (envelope.get("validation") or {}).get("status"),
        "project": result.get("project"),
        "component_count": result.get("component_count"),
        "net_count": result.get("net_count"),
        "track_count": result.get("track_count"),
        "via_count": result.get("via_count"),
        "zone_count": result.get("zone_count"),
        "drill_hole_count": result.get("drill_hole_count"),
        "artifacts": sorted(artifacts, key=lambda item: item["file"]),
    }
    (destination / "envelope.json").write_text(
        json.dumps(evidence, indent=2) + "\n", encoding="utf-8"
    )
    return evidence


def generate_all(
    exe: Path, source_root: Path, out_root: Path, names: list[str] | None = None
) -> dict[str, dict]:
    requests = sorted(source_root.glob("*.json"))
    if names:
        wanted = set(names)
        requests = [path for path in requests if path.stem in wanted]
    if not requests:
        raise RuntimeError(f"no fixture requests found under {source_root}")
    out_root.mkdir(parents=True, exist_ok=True)
    return {
        path.stem: run_fixture(exe, path, out_root)
        for path in requests
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", help="Trinity.exe to run (default: auto-discover)")
    parser.add_argument(
        "--src", default=str(FIXTURE_ROOT / "src"), help="Fixture request directory"
    )
    parser.add_argument(
        "--out", default=str(FIXTURE_ROOT / "out"), help="Output directory"
    )
    parser.add_argument(
        "--fixture", action="append", default=[], help="Only this fixture (repeatable)"
    )
    parser.add_argument("--json", action="store_true", help="Print JSON evidence")
    args = parser.parse_args(argv)

    exe = Path(args.exe) if args.exe else find_native_exe()
    if exe is None or not exe.is_file():
        print(
            "Trinity.exe not found; build it with scripts/build-native.ps1 "
            "or set TRINITY_NATIVE_EXEC",
            file=sys.stderr,
        )
        return 2

    evidence = generate_all(
        exe,
        Path(args.src),
        Path(args.out),
        [name for name in args.fixture] or None,
    )
    if args.json:
        print(json.dumps(evidence, indent=2))
    else:
        for name, item in evidence.items():
            print(
                f"[OK] {name}: {len(item['artifacts'])} artifacts, "
                f"drills={item['drill_hole_count']}, "
                f"validation={item['validation_status']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
