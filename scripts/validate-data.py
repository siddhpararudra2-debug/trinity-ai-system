#!/usr/bin/env python
"""Validate the G14 (parts prices) and G15 (fabs) verified datasets.

Run before committing real data:

    python scripts/validate-data.py
    python scripts/validate-data.py g14 --require-real

A missing real file falls back to the clearly fake placeholder and the
command says so. An invalid real file fails with the record and field
that broke the contract.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.verified_data import DATA_DIR, DataStatus, DatasetError, load_dataset  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate data/g14.json and data/g15.json against the schema"
    )
    parser.add_argument(
        "dataset",
        nargs="?",
        choices=("g14", "g15"),
        help="validate one dataset (default: both)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DATA_DIR,
        help=f"directory holding <dataset>.json (default: {DATA_DIR})",
    )
    parser.add_argument(
        "--require-real",
        action="store_true",
        help="fail when <dataset>.json is absent instead of validating the placeholder",
    )
    args = parser.parse_args(argv)

    names = [args.dataset] if args.dataset else ["g14", "g15"]
    failures = 0
    for name in names:
        real = args.data_dir / f"{name}.json"
        placeholder = args.data_dir / f"{name}.placeholder.json"
        if args.require_real and not real.exists():
            print(f"{name}: FAIL missing real data file {real}")
            failures += 1
            continue
        try:
            records, status = load_dataset(name, root=args.data_dir)
        except (DatasetError, ValueError) as exc:
            print(f"{name}: FAIL {exc}")
            failures += 1
            continue

        source = real if real.exists() else placeholder
        print(f"{name}: {status.value} ({len(records)} records) <- {source}")
        if status is not DataStatus.VERIFIED:
            print(
                "  WARNING: this is not verified supplier data; placeholders are "
                "obviously fake and must not be used as real prices or capabilities."
            )
        if not real.exists():
            print(f"  drop verified data at: {real}")

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
