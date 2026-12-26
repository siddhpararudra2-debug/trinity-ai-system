"""Docs-status guard: prevent feature-claim contradictions between GAPS.md and docs."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_STALE_FIX_UI_CLAIMS = (
    "fix ui is not shipped",
    "fix ui not shipped",
    "explain/propose-fix ui is not shipped",
    "not in the current frontend",
    "absent from the current frontend",
    "no dedicated report/fix ui shipped",
    "only the api endpoints exist",
)


def _done_gaps() -> set[str]:
    gaps_text = (ROOT / "GAPS.md").read_text(encoding="utf-8")
    return set(re.findall(r"^- (G\d+)\s+DONE\b", gaps_text, flags=re.MULTILINE))


def test_readme_matches_shipped_gaps() -> None:
    done = _done_gaps()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    readme_lower = readme.lower()

    if "G21" in done:
        assert "/designs/view" in readme
        assert "there is no dedicated design-record page" not in readme_lower

    if "G22" in done:
        assert "FixInspectExplain" in readme
        assert "/designs/view" in readme
        assert 'ui is **not** shipped' not in readme_lower
        for phrase in _STALE_FIX_UI_CLAIMS:
            assert phrase not in readme_lower, f"stale claim {phrase!r} in README.md"

    if "G23" in done:
        assert "/parts-and-fabs" in readme

    if "G24" in done:
        assert "/app/projects" in readme


def test_explain_fix_ui_status_consistent_across_docs() -> None:
    done = _done_gaps()
    assert "G22" in done

    docs_to_check = (
        ROOT / "README.md",
        ROOT / "GO_LIVE.md",
        ROOT / "decided.md",
        ROOT / "docs" / "ROADMAP.md",
        ROOT / "docs" / "llm-seams.md",
        ROOT / "docs" / "ARCHITECTURE.md",
        ROOT / "docs" / "MILESTONES.md",
        ROOT / "opencodeworks.md",
        ROOT / "work.md",
    )
    for path in docs_to_check:
        text = path.read_text(encoding="utf-8")
        lowered = text.lower()
        assert "/designs/view" in text, f"{path.name} missing /designs/view reference"
        for phrase in _STALE_FIX_UI_CLAIMS:
            assert phrase not in lowered, f"stale claim {phrase!r} in {path.name}"
