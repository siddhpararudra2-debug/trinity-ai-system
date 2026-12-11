"""G11: stale shadow status code removed; stored status + fresh checks agree."""

from __future__ import annotations

from src.engines.crosscheck.fixtures import _record
from src.engines.crosscheck.record import DesignRecord, load_record, save_record
from src.engines.crosscheck.report import assemble_report


def test_dead_status_helpers_are_gone() -> None:
    assert not hasattr(DesignRecord, "_compute_overall_status")
    routes_source = open("src/api/routes.py", encoding="utf-8").read()
    record_source = open("src/engines/crosscheck/record.py", encoding="utf-8").read()
    assert "def _compute_record_status" not in routes_source
    assert "def _compute_overall_status" not in record_source


def test_from_dict_keeps_stored_status_verbatim() -> None:
    record = _record("g11_from_dict")
    record.overall_status = "WARNING"
    restored = DesignRecord.from_dict(record.to_dict())
    assert restored.overall_status == "WARNING"  # from_dict keeps stored; reports recompute fresh


def test_save_load_status_matches_fresh_check(tmp_path) -> None:
    record = _record("g11_save_load")
    record.overall_status = "stale-not-a-status"
    save_record(record, records_root_param=tmp_path, snapshot=False)
    loaded = load_record(record.record_id, records_root_param=tmp_path)
    fresh = assemble_report(loaded)
    assert loaded.overall_status == fresh["overall_status"]
    assert loaded.overall_status == record.overall_status
    assert loaded.overall_status in {"VERIFIED", "WARNING", "FAILED"}
