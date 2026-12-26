"""Validate full-suite randomized pytest execution, per-file isolation, and data/ cleanliness."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data"

REPRESENTATIVE_FILES: tuple[str, ...] = (
    "tests/test_shared_fixtures.py",
    "tests/test_accounts.py",
    "tests/test_billing.py",
    "tests/test_fix_mode.py",
    "tests/test_run_fix_explain_modes.py",
    "tests/test_uploads.py",
    "tests/test_cad_native_bridge.py",
    "tests/test_native_startup_states.py",
    "tests/test_ui_serving.py",
)


def _snapshot_data_tree() -> dict[str, tuple[int, int]]:
    snap: dict[str, tuple[int, int]] = {}
    if not DATA_DIR.exists():
        return snap
    for path in sorted(DATA_DIR.rglob("*")):
        if path.is_file():
            st = path.stat()
            snap[path.relative_to(REPO_ROOT).as_posix()] = (st.st_size, st.st_mtime_ns)
    return snap


def _diff_snapshots(
    before: dict[str, tuple[int, int]],
    after: dict[str, tuple[int, int]],
) -> list[str]:
    changes: list[str] = []
    for key in sorted(set(before) | set(after)):
        if key not in before:
            changes.append(f"added: {key}")
        elif key not in after:
            changes.append(f"deleted: {key}")
        elif before[key] != after[key]:
            changes.append(f"modified: {key}")
    return changes


def _run_pytest(args: list[str]) -> int:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *args],
        cwd=REPO_ROOT,
        env=os.environ.copy(),
    )
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--seed",
        default=None,
        help="Optional pytest-randomly seed for reproducible randomized order.",
    )
    parser.add_argument(
        "--all-files",
        action="store_true",
        help="Also run every test_*.py file individually in a fresh subprocess.",
    )
    parser.add_argument(
        "--skip-per-file",
        action="store_true",
        help="Skip the per-file subprocess isolation pass.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Pass -v to pytest.",
    )
    parsed = parser.parse_args(argv)

    before = _snapshot_data_tree()
    pytest_args = ["tests"]
    if parsed.verbose:
        pytest_args.append("-v")
    if parsed.seed is not None:
        pytest_args.append(f"--randomly-seed={parsed.seed}")

    rc = _run_pytest(pytest_args)
    after_full = _snapshot_data_tree()
    diff_full = _diff_snapshots(before, after_full)
    if diff_full:
        print("ERROR: pytest modified repository data/:", file=sys.stderr)
        for item in diff_full:
            print(f"  {item}", file=sys.stderr)
        return 1
    if rc != 0:
        return rc

    if not parsed.skip_per_file:
        files = (
            [p.relative_to(REPO_ROOT).as_posix() for p in sorted((REPO_ROOT / "tests").glob("test_*.py"))]
            if parsed.all_files
            else list(REPRESENTATIVE_FILES)
        )
        for test_file in files:
            per_rc = _run_pytest([test_file, "-q"])
            if per_rc != 0:
                print(f"ERROR: per-file isolation run failed for {test_file}", file=sys.stderr)
                return per_rc
            after_file = _snapshot_data_tree()
            diff_file = _diff_snapshots(before, after_file)
            if diff_file:
                print(f"ERROR: {test_file} modified repository data/:", file=sys.stderr)
                for item in diff_file:
                    print(f"  {item}", file=sys.stderr)
                return 1

    print("Isolation check passed: full suite + per-file isolation + zero writes to data/.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
