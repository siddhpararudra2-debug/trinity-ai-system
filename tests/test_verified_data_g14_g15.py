"""G14/G15 verified-source loader, status surfacing, and data-only flip."""

from __future__ import annotations

import csv
import dataclasses
import io
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.verified_data as verified_data
from src.engines.crosscheck import record as record_module
from src.engines.crosscheck.record import build_record, save_record
from src.engines.crosscheck.report import assemble_report, render_html
from src.main import app
from src.verified_data import DATA_DIR, DataStatus, DatasetError, load_dataset

REPO = Path(__file__).resolve().parents[1]
TEST_DATA = REPO / "tests" / "fixtures" / "verified-data"
PARTS_PAGE = REPO / "frontend" / "app" / "parts-and-fabs" / "page.tsx"
BADGE = REPO / "frontend" / "components" / "trinity" / "DataStatusBadge.tsx"


def _copy_placeholders(root: Path) -> None:
    for name in ("g14", "g15"):
        shutil.copy(
            DATA_DIR / f"{name}.placeholder.json",
            root / f"{name}.placeholder.json",
        )


def test_verified_record_without_source_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "g14.json").write_text(
        json.dumps(
            {
                "status": "VERIFIED",
                "records": [
                    {
                        "id": "PLACEHOLDER-1",
                        "price_inr": 999,
                        "currency": "INR",
                        "verified": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(DatasetError) as excinfo:
        load_dataset("g14", root=tmp_path)

    message = str(excinfo.value)
    assert "g14.json" in message
    assert "records[0]" in message
    assert "PLACEHOLDER-1" in message
    for field in ("source_name", "source_url", "retrieved_on"):
        assert field in message


def test_placeholder_fallback_is_labelled_in_api_and_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_placeholders(tmp_path)
    monkeypatch.setattr(verified_data, "DATA_DIR", tmp_path)

    records, status = load_dataset("g14")
    assert status is DataStatus.UNVERIFIED_PLACEHOLDER
    assert len(records) >= 3
    assert all(record["verified"] is False for record in records)
    assert records[0]["id"].startswith("PLACEHOLDER")

    with TestClient(app) as client:
        parts = client.get("/api/parts")
        fabs = client.get("/api/fabs")
        search = client.get("/api/fabs/search", params={"city": "Pune"})

    assert parts.status_code == 200, parts.text
    assert parts.headers["X-Data-Status"] == "UNVERIFIED_PLACEHOLDER"
    assert parts.json()
    assert all(row["data_status"] == "UNVERIFIED_PLACEHOLDER" for row in parts.json())

    assert fabs.status_code == 200, fabs.text
    assert fabs.headers["X-Data-Status"] == "UNVERIFIED_PLACEHOLDER"
    assert fabs.json()
    assert all(row["data_status"] == "UNVERIFIED_PLACEHOLDER" for row in fabs.json())

    assert search.status_code == 200, search.text
    assert search.headers["X-Data-Status"] == "UNVERIFIED_PLACEHOLDER"
    assert all(row["data_status"] == "UNVERIFIED_PLACEHOLDER" for row in search.json())

    page_source = PARTS_PAGE.read_text(encoding="utf-8")
    badge_source = BADGE.read_text(encoding="utf-8")
    assert "DataStatusBadge" in page_source
    assert "data_status" in page_source
    assert "Unverified data" in badge_source


def test_priced_bom_export_carries_data_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_placeholders(tmp_path)
    monkeypatch.setattr(verified_data, "DATA_DIR", tmp_path)
    monkeypatch.setattr(
        record_module,
        "settings",
        dataclasses.replace(
            record_module.settings,
            storage_root=tmp_path / "records",
        ),
    )
    record = build_record(
        "g14_g15_status_bom",
        bom={
            "lines": [
                {
                    "ref": "R1",
                    "part": "",
                    "value": "10k",
                    "quantity": 1,
                    "package": "R_0805",
                }
            ]
        },
    )
    save_record(record, snapshot=False)

    with TestClient(app) as client:
        response = client.get("/api/projects/g14_g15_status_bom/bom-priced.csv")

    assert response.status_code == 200, response.text
    assert response.headers["X-Data-Status"] == "UNVERIFIED_PLACEHOLDER"
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0][-1] == "data_status"
    assert rows[1][-1] == "UNVERIFIED_PLACEHOLDER"


def test_report_exposes_unverified_data_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_placeholders(tmp_path)
    monkeypatch.setattr(verified_data, "DATA_DIR", tmp_path)

    report = assemble_report(build_record("g14_g15_report_status"))

    assert report["data_status"] == "UNVERIFIED_PLACEHOLDER"
    html = render_html(report)
    assert "Unverified data" in html
    assert "UNVERIFIED_PLACEHOLDER" in html


def test_verified_sample_flips_status_without_code_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records, status = load_dataset("g14", root=TEST_DATA)
    assert status is DataStatus.VERIFIED
    assert records[0]["verified"] is True

    _, fabs_status = load_dataset("g15", root=TEST_DATA)
    assert fabs_status is DataStatus.VERIFIED

    monkeypatch.setattr(verified_data, "DATA_DIR", TEST_DATA)
    with TestClient(app) as client:
        parts = client.get("/api/parts")
        fabs = client.get("/api/fabs")

    assert parts.status_code == 200, parts.text
    assert parts.headers["X-Data-Status"] == "VERIFIED"
    part_rows = {row["id"]: row for row in parts.json()}
    assert part_rows["p-mcu-001"]["price_inr"] == 123.45
    assert part_rows["p-mcu-001"]["data_status"] == "VERIFIED"

    # The G15 sample verifies one of the 15 base fabs, so the shown list is
    # honestly PARTIAL and only the backed row is marked VERIFIED.
    assert fabs.status_code == 200, fabs.text
    assert fabs.headers["X-Data-Status"] == "PARTIAL"
    fab_rows = {row["id"]: row for row in fabs.json()}
    assert fab_rows["fab-001"]["layers"] == 6
    assert fab_rows["fab-001"]["data_status"] == "VERIFIED"
    assert fab_rows["fab-002"]["data_status"] == "UNVERIFIED_PLACEHOLDER"
