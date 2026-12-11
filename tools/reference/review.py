#!/usr/bin/env python
"""Reference-library candidate review CLI.

Real on-disk layout::

    data/reference/library/<id>/record.json + meta.json
    data/reference/candidates/<id>/record.json + meta.json

Promotion always runs :func:`src.engines.crosscheck.library.qualify`; a
failing design is refused. Corrections are appended to ``user_corrections``
and matching reads corrected tags when present.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.engines.crosscheck import library  # noqa: E402
from src.engines.crosscheck.record import DesignRecordError  # noqa: E402


def _print_candidates(candidates_path: Path) -> None:
    print("Candidates waiting for review:")
    if not candidates_path.exists():
        print("  No candidates directory found")
        return
    found = False
    for directory in sorted(candidates_path.iterdir()):
        if not directory.is_dir() or not (directory / "record.json").exists():
            continue
        found = True
        qualified = library.qualify(directory.name)
        print(f"  {directory.name}: qualified={qualified}")
    if not found:
        print("  No candidates found")


def _print_library(library_path: Path) -> None:
    print("Library designs:")
    if not library_path.exists():
        print("  No library directory found")
        return
    designs = library.library_designs()
    if not designs:
        print("  No designs found")
    for design in designs:
        meta = design.get("meta", {})
        tags = meta.get("corrected_tags") or meta.get("tags", [])
        print(
            f"  {design['design_id']}: status={design['overall_status']}, "
            f"tags={tags}"
        )


def _search(library_path: Path, tag: str) -> None:
    if library_path.exists():
        library.LIBRARY_ROOT = library_path
    print(f"Designs matching tag '{tag}':")
    matches = library.matching_names([tag.strip().lower()], limit=100)
    if not matches:
        print("  No designs found with that tag")
    for design_id in matches:
        print(f"  {design_id}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Reference library review tool")
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_candidates = subparsers.add_parser("list-candidates", help="List candidates waiting for review")
    list_candidates.add_argument("--path", default=None, help="Candidates directory")

    promote = subparsers.add_parser("promote", help="Qualify + promote a candidate")
    promote.add_argument("candidate_id")
    promote.add_argument("--path", default=None, help="Reference directory containing candidates/ and library/")

    list_library = subparsers.add_parser("list", help="List library designs")
    list_library.add_argument("--path", default=None, help="Library directory")

    search = subparsers.add_parser("search", help="Search designs by tag")
    search.add_argument("tag")
    search.add_argument("--path", default=None, help="Library directory")

    correct = subparsers.add_parser("correct", help="Append a correction and replace matching tags")
    correct.add_argument("design_id")
    correct.add_argument("--tags", default="", help="Comma-separated corrected tags")
    correct.add_argument("--reason", default="", help="Correction reason")
    correct.add_argument("--by", default="human", help="Correction author")

    args = parser.parse_args(argv)

    if args.command == "list-candidates":
        candidates_path = Path(args.path) if args.path else library.CANDIDATES_ROOT
        if args.path:
            library.CANDIDATES_ROOT = candidates_path
            library.LIBRARY_ROOT = candidates_path.parent / "library"
        _print_candidates(candidates_path)
        return

    if args.command == "promote":
        reference_path = Path(args.path) if args.path else REPO_ROOT / "data" / "reference"
        if args.path:
            library.CANDIDATES_ROOT = reference_path / "candidates"
            library.LIBRARY_ROOT = reference_path / "library"
        candidate_id = args.candidate_id
        print(f"Promoting candidate: {candidate_id}")
        try:
            # promote_candidate calls qualify(); check first for a clear refusal.
            if not library.qualify(candidate_id):
                print(f"  Rejected {candidate_id}: qualify() did not return VERIFIED")
                raise SystemExit(1)
            if not library.promote_candidate(candidate_id):
                print(f"  Rejected {candidate_id}: qualify() did not return VERIFIED")
                raise SystemExit(1)
        except DesignRecordError as exc:
            print(f"  Error: {exc}")
            raise SystemExit(1) from exc
        print(f"  Promoted {candidate_id} to library")
        print(f"  Library now has {len(list(library.LIBRARY_ROOT.iterdir()))} designs")
        return

    if args.command == "list":
        library_path = Path(args.path) if args.path else library.LIBRARY_ROOT
        if args.path:
            library.LIBRARY_ROOT = library_path
        _print_library(library_path)
        return

    if args.command == "search":
        library_path = Path(args.path) if args.path else library.LIBRARY_ROOT
        _search(library_path, args.tag)
        return

    if args.command == "correct":
        correction = {
            "reason": args.reason,
            "corrected_by": args.by,
            **({"tags": [tag.strip() for tag in args.tags.split(",") if tag.strip()]} if args.tags else {}),
        }
        try:
            meta = library.add_correction(args.design_id, correction)
        except DesignRecordError as exc:
            print(f"Error: {exc}")
            raise SystemExit(1) from exc
        print(f"Recorded correction for {args.design_id}; matching tags={meta.get('corrected_tags', meta.get('tags', []))}")
        return


if __name__ == "__main__":
    main()
