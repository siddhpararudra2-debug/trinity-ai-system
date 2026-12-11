"""G10: verification reads actual datasheet contents from the parts database."""

from __future__ import annotations

import pytest

from src.core.errors import RequestValidationError
from src.engines.verification import VerificationEngine


def _datasheet() -> dict:
    return {
        "voltage_range_v": [3.0, 3.6],
        "pin_count": 32,
        "package": "QFN32",
    }


def _component(**overrides):
    component = {
        "ref": "U1",
        "value": "TestMCU",
        "part_type": "TestMCU",
        "package": "QFN32",
        "voltage_v": 3.3,
        "pin_count": 32,
    }
    component.update(overrides)
    return component


def _run(component: dict, *, parts_database: dict | None = None, part_definitions: dict | None = None):
    engine = VerificationEngine()
    if parts_database is not None:
        import src.engines.verification as verification

        original = verification._parts_database
        verification._parts_database = lambda: parts_database
        try:
            return engine.execute(
                "verify",
                {"components": [component], "part_definitions": part_definitions or {}},
            )
        finally:
            verification._parts_database = original
    return engine.execute(
        "verify", {"components": [component], "part_definitions": part_definitions or {}}
    )


def test_empty_component_list_is_a_clear_error() -> None:
    engine = VerificationEngine()
    with pytest.raises(RequestValidationError, match="non-empty list"):
        engine.execute("verify", {"components": [], "part_definitions": {}})
    with pytest.raises(RequestValidationError, match="non-empty list"):
        engine.execute("verify", {"components": None, "part_definitions": {}})


def test_wrong_voltage_fails_even_when_datasheet_field_exists() -> None:
    result = _run(
        _component(voltage_v=5.0),
        part_definitions={"TestMCU": {"datasheet": _datasheet()}},
    )
    assert result.success is False
    assert result.validation is not None and result.validation.status == "FAILED"
    reason = result.result["unverified"][0]["reason"]
    assert "voltage" in reason.lower()
    assert "3-3.6" in reason


def test_matching_part_with_datasheet_contents_passes() -> None:
    result = _run(
        _component(),
        part_definitions={"TestMCU": {"datasheet": _datasheet()}},
    )
    assert result.success is True, result.result
    assert result.validation is not None and result.validation.status == "VERIFIED"
    assert result.result["verified_count"] == 1


def test_datasheet_must_contain_voltage_pin_count_and_package_not_just_a_field() -> None:
    result = _run(
        _component(voltage_v=3.3),
        part_definitions={"TestMCU": {"datasheet": "https://example.invalid/datasheet.pdf"}},
    )
    assert result.success is False
    reason = result.result["unverified"][0]["reason"]
    assert "contents" in reason.lower()

    incomplete = _run(
        _component(),
        part_definitions={"TestMCU": {"datasheet": {"voltage_range_v": [3.0, 3.6]}}},
    )
    assert incomplete.success is False
    reason = incomplete.result["unverified"][0]["reason"]
    assert "pin count" in reason
    assert "package" in reason


def test_package_and_pin_count_mismatches_fail() -> None:
    result = _run(
        _component(package="QFN48", pin_count=48),
        part_definitions={"TestMCU": {"datasheet": _datasheet()}},
    )
    assert result.success is False
    reason = result.result["unverified"][0]["reason"]
    assert "package" in reason
    assert "pin count" in reason


def test_parts_database_is_the_fallback_source() -> None:
    result = _run(
        _component(),
        parts_database={"testmcu": {"datasheet": _datasheet()}},
    )
    assert result.success is True, result.result
