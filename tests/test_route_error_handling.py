"""Tests for narrowed exception handling and sanitized error responses in routes.py."""

from __future__ import annotations

import json
import logging
import urllib.error

import pytest
from fastapi.testclient import TestClient

import src.api.routes as routes_module
from src.core.updater import UpdateInfo
from src.engines.crosscheck.fixtures import build_fixture
from src.engines.crosscheck.record import DesignRecordError, build_record, save_record
from src.main import app


def test_stream_plan_sanitizes_non_trinity_errors(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("TRINITY_MODEL_ENDPOINT", raising=False)

    def _boom(_text: str):
        raise RuntimeError("C:/secret/internal/path/boom.py failed with secret_token")

    monkeypatch.setattr(routes_module, "parse_requirement", _boom)
    with caplog.at_level(logging.ERROR, logger="trinity.routes"):
        with TestClient(app) as client:
            resp = client.post(
                "/api/intelligence/stream-plan",
                json={"text": "Create a 50 mm box"},
            )
    assert resp.status_code == 200
    events = [
        json.loads(line[len("data: ") :])
        for line in resp.text.splitlines()
        if line.startswith("data: ")
    ]
    final = events[-1]
    assert final["type"] == "error"
    assert final["message"]["code"] == "routing_error"
    assert "secret_token" not in final["message"]["message"]
    assert "C:/secret/internal/path" not in final["message"]["message"]
    assert any("stream_plan" in rec.message for rec in caplog.records)


def test_update_apply_sanitizes_internal_error_details(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_info = UpdateInfo(
        version="9.9.9",
        published_at="",
        url="https://internal.example/private.zip",
        sha256="0" * 64,
        size_bytes=123,
    )
    monkeypatch.setattr(routes_module, "check_updates", lambda: fake_info)

    def _io_fail(_info: UpdateInfo):
        raise OSError("C:\\Users\\admin\\AppData\\Local\\secret_stage denied")

    monkeypatch.setattr(routes_module, "apply_update", _io_fail)
    with caplog.at_level(logging.ERROR, logger="trinity.routes"):
        with TestClient(app) as client:
            resp = client.post("/api/update/apply", json={"confirm": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["errors"][0]["code"] == "update_failed"
    assert "secret_stage" not in body["errors"][0]["message"]
    assert "AppData" not in body["errors"][0]["message"]
    assert any("update" in rec.message.lower() for rec in caplog.records)


def test_feedback_logs_transport_failure_and_does_not_swallow_unexpected(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        routes_module, "TRINITY_FEEDBACK_ENDPOINT", "https://example.invalid/fb"
    )

    def _url_fail(*_args, **_kwargs):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(routes_module.urllib.request, "urlopen", _url_fail)
    with caplog.at_level(logging.WARNING, logger="trinity.feedback"):
        out = routes_module.submit_feedback({"message": "hi", "rating": "5"})
    assert out["status"] == "stored"
    assert any("feedback forwarding failed" in rec.message for rec in caplog.records)

    def _bug(*_args, **_kwargs):
        raise RuntimeError("unexpected serializer bug")

    monkeypatch.setattr(routes_module.urllib.request, "urlopen", _bug)
    with pytest.raises(RuntimeError, match="unexpected serializer bug"):
        routes_module.submit_feedback({"message": "hi"})


def test_fix_apply_does_not_swallow_snapshot_list_or_rollback_errors(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import src.engines.crosscheck.fix as fix_module
    import src.engines.crosscheck.snapshots as snap_module

    src = build_fixture("break_c03_unknown_pin")
    rec = build_record(
        "fix-err-1",
        pcb=src.pcb,
        firmware=src.firmware,
        holes=src.holes,
        connectors=src.connectors,
        enclosure=src.enclosure,
        bom=src.bom,
        power=src.power,
        engine_checks=src.engine_checks,
    )
    save_record(rec, snapshot=False)

    monkeypatch.setattr(
        snap_module,
        "list_snapshots",
        lambda _rid: (_ for _ in ()).throw(DesignRecordError("corrupt snapshots")),
    )
    with TestClient(app) as client:
        r_list = client.post("/api/fix/apply/fix-err-1", json={})
    assert r_list.status_code == 409

    monkeypatch.setattr(snap_module, "list_snapshots", lambda _rid: [])
    monkeypatch.setattr(fix_module, "apply_patch", lambda _rec, _patch: None)
    monkeypatch.setattr(
        routes_module,
        "restore_snapshot",
        lambda _rid, _sid: (_ for _ in ()).throw(DesignRecordError("disk readonly")),
    )
    with caplog.at_level(logging.ERROR, logger="trinity.routes"):
        with TestClient(app) as client:
            r_rb = client.post("/api/fix/apply/fix-err-1", json={})
    assert r_rb.status_code == 500
    assert "rollback" in r_rb.json()["errors"][0]["message"].lower()
    assert "degraded" in r_rb.json()["errors"][0]["message"].lower()
    assert any("rollback restore failed" in rec.message for rec in caplog.records)
