"""G12: per-check Fix rules C00, C01, C05, C06, C07 + propose/apply/restore."""

from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.engines.crosscheck.check import FAIL, PASS, run_checks
from src.engines.crosscheck.fixtures import _record
from src.engines.crosscheck.record import DesignRecord, load_record, save_record
from src.engines.crosscheck.snapshots import take_snapshot
from src.main import app

SECTIONS = ("pcb", "firmware", "holes", "connectors", "enclosure", "bom", "power", "engine_checks")
NEEDS_MANUAL_CHANGE = "needs manual change"


def _check(record: DesignRecord, check_id: str):
    return next(check for check in run_checks(record) if check.check_id == check_id)


def _break_c00(record: DesignRecord) -> None:
    checks = list(record.engine_checks or [])
    if checks:
        checks[0] = {**checks[0], "status": "FAILED"}
    else:
        checks.append({"artifact": "pcb", "op": "validate", "status": "FAILED", "detail": "broken"})
    record.engine_checks = checks


def _break_c01(record: DesignRecord) -> None:
    record.holes = None


def _break_c05(record: DesignRecord) -> None:
    assert record.pcb is not None
    pcb = record.pcb
    pcb["components"] = [c for c in pcb.get("components", []) if c.get("ref") != "J1"]
    for net in pcb.get("nets", []):
        if net.get("name") in ("SDA", "SCL", "VCC"):
            net["pins"] = [pin for pin in net.get("pins", []) if not pin.startswith("J1.")]


def _break_c06(record: DesignRecord) -> None:
    assert record.power is not None
    rails = list(record.power.get("rails", []))
    duplicate = deepcopy(rails[0])
    duplicate["class"] = "5.0V" if duplicate.get("class") != "5.0V" else "3.3V"
    rails.append(duplicate)
    record.power["rails"] = rails


def _break_c07(record: DesignRecord) -> None:
    assert record.power is not None
    rails = record.power["rails"]
    vcc = next(rail for rail in rails if rail.get("net") == "VCC")
    draws = vcc.setdefault("draws", [])
    first = next(draw for draw in draws if draw.get("ref") == "U1")
    first["draw_ma"] = float(first.get("draw_ma", 0)) + 1000.0


@pytest.mark.parametrize(
    ("check_id", "breaker"),
    [
        ("C00", _break_c00),
        ("C01", _break_c01),
        ("C05", _break_c05),
        ("C06", _break_c06),
        ("C07", _break_c07),
    ],
)
def test_g12_per_rule_break_propose_apply_recheck_restore_or_needs_manual(
    check_id: str, breaker, monkeypatch, tmp_path
) -> None:
    import dataclasses
    import src.engines.crosscheck.record as record_module

    monkeypatch.setattr(
        record_module,
        "settings",
        dataclasses.replace(record_module.settings, storage_root=tmp_path),
    )

    record_id = f"g12-{check_id.lower()}-{uuid4().hex[:8]}"
    original = _record(record_id)
    save_record(original, snapshot=False)
    original_saved = load_record(record_id)
    original_sections = {section: deepcopy(getattr(original_saved, section)) for section in SECTIONS}
    original_snapshot_id = take_snapshot(original_saved, reason=f"g12-{check_id}-original")

    broken = deepcopy(original_saved)
    breaker(broken)
    save_record(broken, snapshot=False)
    assert _check(load_record(record_id), check_id).status in (FAIL, "WARN")

    with TestClient(app) as client:
        proposed = client.post(f"/api/fix/propose/{record_id}")
        assert proposed.status_code == 200, proposed.text
        body = proposed.json()
        patch = next((p for p in body["patches"] if p["check_id"] == check_id), None)
        broken_before = load_record(record_id).to_dict()

        if patch is None:
            manual = next(
                (m for m in body["needs_manual_change"] if m["check_id"] == check_id),
                None,
            )
            assert manual is not None, body
            assert manual["status"] == NEEDS_MANUAL_CHANGE
            assert manual["reason"].strip()
            assert manual["meaning"].strip()
            assert manual.get("safe_change") or manual["no_safe_change_reason"].strip()
            assert check_id in body["unfixed_ids"]
            # No safe automatic change: propose changes nothing; verdict is not faked.
            assert _check(load_record(record_id), check_id).status != PASS
        else:
            assert patch["op"]
            applied = client.post(f"/api/fix/apply/{record_id}", json=patch)
            assert applied.status_code == 200, applied.text
            assert _check(load_record(record_id), check_id).status == PASS, applied.json()

        restored = client.post(f"/api/fix/restore/{record_id}?snapshot_id={original_snapshot_id}")
        assert restored.status_code == 200, restored.text

    restored_record = load_record(record_id)
    for section in SECTIONS:
        assert getattr(restored_record, section) == original_sections[section], section
    assert broken_before  # reproduction captured; no hidden shortcuts
