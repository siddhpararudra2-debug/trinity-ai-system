"""G1: priced BOM XLSX export must match the CSV contract."""

from __future__ import annotations

import csv
import dataclasses
import io
import json
from typing import Any

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from src.engines.crosscheck import record as record_module
from src.engines.crosscheck.bom import PRICED_BOM_COLUMNS
from src.engines.crosscheck.record import build_record, save_record
from src.main import app


def _norm(value: Any) -> str:
    return "" if value is None else str(value)


def test_bom_xlsx_matches_csv_headers_and_rows(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        record_module,
        "settings",
        dataclasses.replace(record_module.settings, storage_root=tmp_path),
    )
    lines = [
        {
            "ref": "U1",
            "part": "ESP32-WROOM-32",
            "value": "ESP32",
            "quantity": 1,
            "package": "ESP32-WROOM-32",
        },
        {
            "ref": "R1",
            "part": "",
            "value": "10k",
            "quantity": 2,
            "package": "R_0805",
        },
    ]
    record = build_record(
        "g1_xlsx_bom",
        pcb={"components": [{"ref": "U1", "value": "ESP32"}, {"ref": "R1", "value": "10k"}]},
        bom={"lines": lines},
    )
    save_record(record, snapshot=False)

    with TestClient(app) as client:
        csv_response = client.get("/api/projects/g1_xlsx_bom/bom.csv")
        xlsx_response = client.get("/api/projects/g1_xlsx_bom/bom.xlsx")

    assert csv_response.status_code == 200, csv_response.text
    assert xlsx_response.status_code == 200, xlsx_response.text
    assert xlsx_response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

    csv_rows = [list(row) for row in csv.reader(io.StringIO(csv_response.text))]
    workbook = load_workbook(io.BytesIO(xlsx_response.content), data_only=True)
    sheet = workbook["BOM"]
    xlsx_rows = [[_norm(cell) for cell in row] for row in sheet.iter_rows(values_only=True)]
    csv_rows_normalized = [[_norm(cell) for cell in row] for row in csv_rows]

    assert list(PRICED_BOM_COLUMNS) == csv_rows[0] == xlsx_rows[0] == [c for c in PRICED_BOM_COLUMNS]
    assert len(csv_rows) == len(xlsx_rows) == len(lines) + 1
    assert xlsx_rows == csv_rows_normalized
    assert {row[0] for row in csv_rows[1:]} == {"U1", "R1"}
    assert {row[0] for row in xlsx_rows[1:]} == {"U1", "R1"}


def test_bom_xlsx_clear_error_when_openpyxl_missing(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        record_module,
        "settings",
        dataclasses.replace(record_module.settings, storage_root=tmp_path),
    )
    record = build_record(
        "g1_xlsx_missing_dep",
        bom={"lines": [{"ref": "U1", "part": "", "value": "", "quantity": 1, "package": ""}]},
    )
    save_record(record, snapshot=False)

    real_import = __import__

    def refuse_openpyxl(name, *args, **kwargs):
        if name == "openpyxl":
            raise ImportError("No module named 'openpyxl'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", refuse_openpyxl)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/projects/g1_xlsx_missing_dep/bom.xlsx")

    assert response.status_code == 503
    payload = response.json()
    detail = payload.get("detail") or payload.get("message") or json.dumps(payload)
    assert "openpyxl" in detail
    assert "pip install" in detail
    assert "XLSX" in detail
