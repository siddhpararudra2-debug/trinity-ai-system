"""G9: shared status vocabularies across backend, library, frontend."""

from __future__ import annotations

from typing import get_args

from src.core.status import (
    CROSSCHECK_OVERALL_STATUSES,
    CROSSCHECK_STATUSES,
    ENGINE_RESULT_STATUSES,
    LIBRARY_ENTRY_STATUSES,
    VALIDATION_PASSED_STATUSES,
    VERIFICATION_STATUSES,
)
from src.engines.crosscheck import CrossCheckEngine, Mismatch
from src.engines.crosscheck.check import run_checks
from src.engines.crosscheck.fixtures import build_fixture
from src.engines.crosscheck.library import candidate_designs, library_designs
from src.models.schemas import JobStatus, ValidationLevel


def test_validation_vocabulary_is_shared_with_pydantic_and_frontend_type() -> None:
    assert set(get_args(ValidationLevel)) == VERIFICATION_STATUSES
    assert VALIDATION_PASSED_STATUSES <= VERIFICATION_STATUSES
    frontend = open("frontend/lib/api/trinity.ts", encoding="utf-8").read()
    panel = open("frontend/components/trinity/ValidationPanel.tsx", encoding="utf-8").read()
    for status in VERIFICATION_STATUSES:
        assert status in frontend
    assert "VALIDATION_PASSED_STATUSES" in panel
    assert "'VALIDATED' || validation.status === 'VERIFIED'" not in panel
    assert "FAILED' : String(v)" not in panel


def test_engine_job_and_crosscheck_statuses_use_shared_sets() -> None:
    assert set(get_args(JobStatus)) <= ENGINE_RESULT_STATUSES
    assert CROSSCHECK_STATUSES == {"PASS", "WARN", "FAIL"}
    assert CROSSCHECK_OVERALL_STATUSES == {"VERIFIED", "WARNING", "FAILED"}
    checks = run_checks(build_fixture("good_esp32_i2c"))
    assert checks
    assert {check.status for check in checks} <= CROSSCHECK_STATUSES

    engine = CrossCheckEngine()
    engine._check_firmware_pins = lambda *_args: [Mismatch("firmware", "x", "x", "x", severity="warning")]  # type: ignore[method-assign]
    engine._check_board_enclosure_clearance = lambda *_args: []  # type: ignore[method-assign]
    engine._check_cad_vs_pcb = lambda *_args: []  # type: ignore[method-assign]
    engine._check_mounting_holes = lambda *_args: []  # type: ignore[method-assign]
    result = engine.execute("cross_check", {})
    assert result.validation is not None
    assert result.validation.status == "WARNING"
    assert result.validation.status in VERIFICATION_STATUSES
    assert "MISMATCHES_FOUND" not in open("src/engines/crosscheck/__init__.py", encoding="utf-8").read()


def test_library_entries_emit_only_shared_status_and_no_lowercase_verdicts() -> None:
    for design in [*library_designs(), *candidate_designs()]:
        assert design["overall_status"] in LIBRARY_ENTRY_STATUSES, design
        assert {check["status"] for check in design["checks"]} <= CROSSCHECK_STATUSES
        assert design["overall_status"] not in {"pass", "fail", "PARTIAL", "FAIL"}
    source = open("src/engines/crosscheck/library.py", encoding="utf-8").read()
    assert '"pass"' not in source
    assert '"fail"' not in source
    assert 'overall = "PARTIAL"' not in source
    assert 'overall = "FAIL"' not in source
