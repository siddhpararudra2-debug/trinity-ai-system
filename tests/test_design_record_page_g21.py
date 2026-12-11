"""G21: design-record page wiring for checks, report, edit, build-from-engines."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PAGE = REPO / "frontend" / "app" / "designs" / "view" / "page.tsx"


def test_design_record_page_exists_and_exposes_required_workflows() -> None:
    source = PAGE.read_text(encoding="utf-8")
    for token in (
        "PASS",
        "FAIL",
        "WARN",
        "Evidence",
        "VERIFIED report",
        "overall_status === 'VERIFIED'",
        "Save edited fields",
        "EDIT RECORD FIELDS",
        "edit record fields",
        "PUT /api/projects",
        "BUILD FROM ENGINES",
        "buildFromEngines",
        "from-engine-results",
        "executeEngine('cad', 'generate'",
        "executeEngine('pcb', 'generate'",
        "executeEngine('firmware', 'create'",
        "executeEngine('firmware', 'generate'",
        "hint",
        "location",
        "reason",
    ):
        assert token.lower() in source.lower(), token


def test_design_record_page_reads_real_api_and_validates_edits() -> None:
    source = PAGE.read_text(encoding="utf-8")
    assert "/projects/${encoded}" in source
    assert "/projects/${encoded}/inspect" in source
    assert "/projects/${encoded}/report" in source
    assert "method: 'PUT'" in source
    assert "JSON.parse(recordDraft)" in source
    assert "edited.record_id = recordId.trim()" in source
    assert "No checks loaded." in source
