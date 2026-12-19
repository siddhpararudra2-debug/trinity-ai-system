"""Parts catalog datasheet facts and aliases are validated strictly."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.engines.parts.catalog import CatalogError, _load_parts_catalog


def _entry(**overrides):
    entry = {
        "id": "p-test-001",
        "name": "Test MCU",
        "category": "mcu",
        "price_inr": None,
        "last_updated_on": "2026-12-19",
        "bom_value": "TEST-MCU",
        "bom_package": "QFN32",
        "source": "test",
        "price_note": "Unpriced",
    }
    entry.update(overrides)
    return entry


def _write(tmp_path: Path, entry: dict) -> Path:
    path = tmp_path / "parts.json"
    path.write_text(
        json.dumps({"provenance": "test", "updated_on": "2026-12-19", "parts": [entry]}),
        encoding="utf-8",
    )
    return path


def test_catalog_loads_datasheet_facts_and_aliases(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        _entry(
            aliases=["esp32", "ESP32-WROOM-32"],
            datasheet={
                "voltage_range_v": [3.0, 3.6],
                "pin_count": 38,
                "package": "ESP32-WROOM-32",
            },
        ),
    )
    catalog = _load_parts_catalog(path)
    entry = catalog.get("p-test-001")
    assert entry is not None
    assert entry["aliases"] == ["esp32", "ESP32-WROOM-32"]
    assert entry["datasheet"] == {
        "voltage_range_v": [3.0, 3.6],
        "pin_count": 38,
        "package": "ESP32-WROOM-32",
    }


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("datasheet", {}, "non-empty object"),
        ("datasheet", {"voltage_range_v": [3.6, 3.0]}, "min <= max"),
        ("datasheet", {"pin_count": 0}, "positive integer"),
        ("datasheet", {"package": " "}, "non-empty string"),
        ("datasheet", {"unknown": 1}, "unknown datasheet keys"),
        ("aliases", [], "non-empty list"),
        ("aliases", ["esp32", "ESP32"], "duplicate alias"),
    ],
)
def test_catalog_rejects_malformed_datasheet_or_aliases(
    tmp_path: Path, field: str, value: object, match: str
) -> None:
    path = _write(tmp_path, _entry(**{field: value}))
    with pytest.raises(CatalogError, match=match):
        _load_parts_catalog(path)
