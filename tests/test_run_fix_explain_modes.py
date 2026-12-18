"""Fix and Explain modes through POST /api/run.

Covers the stored-record workflow: read-only explain with repo hints,
propose-only fix previews, explicit confirm application through fix_apply
with a restore snapshot, restore back to the original record, and the
required record_id error contract.
"""

from __future__ import annotations

import hashlib
import shutil
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.core.config import settings
from src.core.errors import RequestValidationError
from src.engines.crosscheck.fixtures import build_fixture
from src.engines.crosscheck.fix import generate_patch
from src.engines.crosscheck.record import build_record, load_record, save_record
from src.engines.crosscheck.report import FIX_HINTS
from src.engines.crosscheck.snapshots import list_snapshots
from src.intelligence.router import route_prompt
from src.main import app

RUN_KEYS = {
    "success",
    "prompt",
    "mode",
    "engine",
    "operation",
    "template",
    "answer",
    "steps",
    "files",
    "calculations",
    "docs",
    "errors",
}


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _save_fixture(name: str, record_id: str):
    src = build_fixture(name)
    rec = build_record(
        record_id,
        pcb=src.pcb,
        firmware=src.firmware,
        holes=src.holes,
        connectors=src.connectors,
        enclosure=src.enclosure,
        bom=src.bom,
        power=src.power,
        engine_checks=src.engine_checks,
    )
    path = save_record(rec, snapshot=False)
    return rec, path


def _cleanup(path: Path) -> None:
    shutil.rmtree(path.parent, ignore_errors=True)
    shutil.rmtree(settings.storage_root / "snapshots" / path.parent.name, ignore_errors=True)


def _checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture()
def c03_record():
    record_id = _unique_id("run-c03")
    rec, path = _save_fixture("break_c03_unknown_pin", record_id)
    yield record_id, rec, path
    _cleanup(path)


def _post_run(client: TestClient, payload: dict) -> dict:
    resp = client.post("/api/run", json=payload)
    assert resp.status_code == 200, f"{payload}: {resp.status_code} {resp.text}"
    body = resp.json()
    assert set(body) == RUN_KEYS, body
    return body


# ---------------------------------------------------------------------------
# Explain: read-only FAIL report with repo hints
# ---------------------------------------------------------------------------


def test_explain_returns_fail_checks_with_hints_and_does_not_mutate(c03_record):
    record_id, _, path = c03_record
    before = _checksum(path)

    with TestClient(app) as client:
        body = _post_run(
            client,
            {"prompt": "Explain the failing checks", "mode": "explain", "record_id": record_id},
        )

    assert body["success"] is True
    assert body["mode"] == "explain"
    assert body["engine"] == "crosscheck"
    assert body["operation"] == "explain"
    step = body["steps"][0]
    assert step["id"] == "crosscheck_explain"
    assert step["status"] == "completed"
    assert step["parameters"] == {"record_id": record_id}

    result = step["result"]
    assert body["calculations"][step["id"]] == result
    assert result["record_id"] == record_id
    assert result["overall_status"] == "FAILED"
    checks = result["checks"]
    assert checks
    assert all(row["status"] == "FAIL" for row in checks)
    c03 = next(row for row in checks if row["check_id"] == "C03")
    for key in ("check_id", "name", "reason", "location", "hint"):
        assert key in c03, c03
    assert c03["name"]
    assert c03["reason"]
    assert c03["location"]
    assert c03["hint"] == FIX_HINTS["C03"]
    assert "C03" in body["answer"]

    assert _checksum(path) == before
    assert load_record(record_id).overall_status == "FAILED"
    assert not (settings.storage_root / "snapshots" / record_id).exists()


def test_explain_reports_explicit_no_hint_available(c03_record, monkeypatch):
    import src.engines.crosscheck.report as report_module

    record_id, _, path = c03_record
    before = _checksum(path)
    monkeypatch.setattr(report_module, "FIX_HINTS", {})

    with TestClient(app) as client:
        body = _post_run(
            client,
            {"prompt": "Explain", "mode": "explain", "record_id": record_id},
        )

    result = body["steps"][0]["result"]
    assert result["checks"]
    assert all(row["hint"] == "no hint available" for row in result["checks"])
    assert "C03" in result["unresolved"]
    assert result["valid"] is False
    assert _checksum(path) == before


# ---------------------------------------------------------------------------
# Fix propose: never applies or snapshots in the proposal call
# ---------------------------------------------------------------------------


def test_fix_mode_proposes_only_and_does_not_mutate(c03_record):
    record_id, _, path = c03_record
    before = _checksum(path)

    with TestClient(app) as client:
        body = _post_run(
            client,
            {"prompt": "Fix the failing pins", "mode": "fix", "record_id": record_id},
        )

    assert body["success"] is True
    assert body["mode"] == "fix"
    assert body["engine"] == "crosscheck"
    assert body["operation"] == "fix"
    step = body["steps"][0]
    assert step["id"] == "crosscheck_fix"
    assert step["status"] == "completed"
    result = step["result"]
    assert body["calculations"][step["id"]] == result

    assert result["status"] == "proposed"
    assert result["record_id"] == record_id
    assert result["snapshot_id"] is None
    assert result["can_apply"] is True
    assert any(patch["check_id"] == "C03" for patch in result["patches"])
    assert isinstance(result["needs_manual_change"], list)
    assert isinstance(result["unfixed_ids"], list)
    assert result["before"]["overall_status"] == "FAILED"
    assert result["before"]["fail_count"] >= 1
    assert result["after"]["overall_status"] == "VERIFIED"
    assert result["after"]["fail_count"] == 0
    assert result["made_worse"] is False
    assert result["diff"]
    assert result["preview"]["before"] == result["before"]
    assert result["preview"]["after"] == result["after"]
    assert result["preview"]["diff"] == result["diff"]
    assert "confirm=true" in body["answer"]

    assert _checksum(path) == before
    assert load_record(record_id).overall_status == "FAILED"
    assert not (settings.storage_root / "snapshots" / record_id).exists()


def test_fix_mode_reports_unfixable_check_as_needs_manual_change():
    record_id = _unique_id("run-c06")
    _, path = _save_fixture("break_c06_two_classes_one_net", record_id)
    try:
        before = _checksum(path)
        with TestClient(app) as client:
            body = _post_run(
                client,
                {"prompt": "Propose fix", "mode": "fix", "record_id": record_id},
            )
        result = body["steps"][0]["result"]
        assert result["status"] == "proposed"
        assert result["patches"] == []
        assert result["can_apply"] is False
        assert "C06" in result["unfixed_ids"]
        manual = result["needs_manual_change"]
        assert any(
            item["check_id"] == "C06" and item["status"] == "needs manual change"
            for item in manual
        )
        assert _checksum(path) == before
        assert not (settings.storage_root / "snapshots" / record_id).exists()
    finally:
        _cleanup(path)


# ---------------------------------------------------------------------------
# Fix confirm: applies through fix_apply, snapshots first, restore reverts
# ---------------------------------------------------------------------------


def test_fix_confirm_applies_snapshots_and_restore_returns_original(c03_record):
    record_id, _, path = c03_record
    original_checksum = _checksum(path)

    with TestClient(app) as client:
        body = _post_run(
            client,
            {
                "prompt": "Apply the proposed fix",
                "mode": "fix",
                "record_id": record_id,
                "confirm": True,
            },
        )
        result = body["steps"][0]["result"]
        assert result["status"] == "applied"
        assert result["record_id"] == record_id
        assert result["before"]["overall_status"] == "FAILED"
        assert result["after"]["overall_status"] == "VERIFIED"
        assert result["after"]["fail_count"] == 0
        assert result["made_worse"] is False
        assert result["patch"]["check_id"] == "C03"
        assert result["attempt"] == 1
        snapshot_id = result["restore_snapshot_id"]
        assert isinstance(snapshot_id, int)
        assert result["snapshot_id"] == snapshot_id
        assert body["calculations"][body["steps"][0]["id"]] == result

        assert _checksum(path) != original_checksum
        assert load_record(record_id).overall_status == "VERIFIED"
        snaps = list_snapshots(record_id)
        assert snaps
        assert any(snap.get("reason") == "fix:attempt-1" for snap in snaps)
        assert all(snap.get("error") is None for snap in snaps)

        restore = client.post(f"/api/fix/restore/{record_id}?snapshot_id={snapshot_id}")
        assert restore.status_code == 200, restore.text
        restored = restore.json()
        assert restored["status"] == "restored"
        assert restored["restored_overall_status"] == "FAILED"
        assert _checksum(path) == original_checksum


def test_fix_confirm_accepts_explicit_patch(c03_record):
    record_id, rec, path = c03_record
    patch = generate_patch(rec, "C03")
    assert patch is not None

    with TestClient(app) as client:
        body = _post_run(
            client,
            {
                "prompt": "Apply this patch",
                "mode": "fix",
                "record_id": record_id,
                "confirm": True,
                "patch": patch,
            },
        )
    result = body["steps"][0]["result"]
    assert result["status"] == "applied"
    assert result["patch"] == patch
    assert load_record(record_id).overall_status == "VERIFIED"
    assert result["diff"]


# ---------------------------------------------------------------------------
# record_id is required and never guessed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["fix", "explain"])
@pytest.mark.parametrize("payload_extra", [{}, {"record_id": ""}, {"record_id": "   "}])
def test_fix_and_explain_require_record_id(mode, payload_extra):
    with TestClient(app) as client:
        resp = client.post("/api/run", json={"prompt": "Look at the design", "mode": mode, **payload_extra})
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["success"] is False
    error = body["errors"][0]
    assert error["code"] == "request_validation_error"
    assert "record_id" in error["message"]
    assert "required" in error["message"].lower()


@pytest.mark.parametrize("mode", ["fix", "explain"])
def test_fix_and_explain_reject_unknown_record_id(mode):
    missing = _unique_id("run-missing")
    with TestClient(app) as client:
        resp = client.post(
            "/api/run",
            json={"prompt": "Look at the design", "mode": mode, "record_id": missing},
        )
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["success"] is False
    error = body["errors"][0]
    assert error["code"] == "request_validation_error"
    assert "Unknown design record" in error["message"]
    assert missing in error["message"]


# ---------------------------------------------------------------------------
# Router accepts fix/explain modes; UI exposes the controls
# ---------------------------------------------------------------------------


def test_route_prompt_accepts_fix_and_explain_modes():
    for mode in ("fix", "explain"):
        routed = route_prompt("anything", mode=mode)
        assert routed == {
            "engine": "crosscheck",
            "params": {"operation": mode, "parameters": {}},
        }
    with pytest.raises(RequestValidationError):
        route_prompt("anything", mode="build")


def test_chat_ui_exposes_fix_explain_controls_and_request_fields():
    root = Path(__file__).resolve().parents[1]
    html = (root / "chat-ui" / "chatbot.ui.html").read_text(encoding="utf-8")
    source = (root / "chat-ui" / "chatbot.ui.ts").read_text(encoding="utf-8")
    compiled = (root / "chat-ui" / "chatbot.ui.js").read_text(encoding="utf-8")

    for token in (
        'value="inspect"',
        'value="fix"',
        'value="explain"',
        'id="run-record-id"',
        'id="run-confirm"',
    ):
        assert token in html, token
    for token in ("record_id", "confirm", "run-record-id", "run-confirm"):
        assert token in source, token
        assert token in compiled, token
