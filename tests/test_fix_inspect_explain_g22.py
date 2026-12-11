"""G22: Fix / Inspect / Explain UI controls over existing Fix mode."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "frontend" / "components" / "trinity" / "FixInspectExplain.tsx"
PAGE = REPO / "frontend" / "app" / "designs" / "view" / "page.tsx"


def test_inspect_fix_explain_controls_and_contracts() -> None:
    source = COMPONENT.read_text(encoding="utf-8")
    for token in (
        "inspect",
        "fix",
        "explain",
        "INSPECT",
        "FIX",
        "EXPLAIN",
        "Read-only findings",
        "Inspecting never proposes, applies, restores, or mutates",
        "PASS",
        "FAIL",
        "Evidence",
        "reason",
        "location",
        "hint",
        "FIX_HINTS",
        "check_id",
        "Before",
        "After",
        "Diff",
        "made_worse",
        "PROPOSE FIXES",
        "APPLY",
        "RESTORE",
        "fix/propose/${id}",
        "fix/apply/${id}",
        "fix/restore/${id}?snapshot_id=${restoreSnapshotId}",
        "projects/${id}/inspect",
        "needs_manual_change",
        "needs manual change",
        "No safe automatic change",
        "Safe automatic change",
    ):
        assert token.lower() in source.lower(), token


def test_fix_inspect_explain_mounted_and_inspect_is_read_only() -> None:
    page = PAGE.read_text(encoding="utf-8")
    assert "FixInspectExplain" in page
    assert "<FixInspectExplain recordId={recordId} />" in page
    source = COMPONENT.read_text(encoding="utf-8")
    inspect_block = source[source.index("{mode === 'inspect'") : source.index("{mode === 'explain'")]
    assert "fix/apply" not in inspect_block
    assert "fix/propose" not in inspect_block
    assert "fix/restore" not in inspect_block
    assert "method: 'PUT'" not in inspect_block
    assert "method: 'POST'" not in inspect_block
