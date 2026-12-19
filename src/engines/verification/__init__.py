"""Verification Engine (PRD §24, §31).

Assesses whether a design has been properly verified against
datasheets, standards, and design rules. Parts without valid
datasheets receive "unverified" status with a reason.

This engine integrates with the PCB and CAD engines to provide
a verification report on generated designs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.engines.base import BaseEngine, EngineResult, ValidationResult
from src.core.errors import RequestValidationError


class VerificationError(RequestValidationError):
    """Verification-specific error for missing datasheets/rules."""


def _norm(value: Any) -> str:
    return str(value or "").strip().lower()


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _voltage_range(datasheet: dict[str, Any]) -> tuple[float, float] | None:
    raw = (
        datasheet.get("voltage_range_v")
        or datasheet.get("voltage_range")
        or datasheet.get("operating_voltage_v")
        or datasheet.get("operating_voltage")
    )
    if isinstance(raw, dict):
        raw_min = raw.get("min") if raw.get("min") is not None else raw.get("min_v", raw.get("minimum"))
        raw_max = raw.get("max") if raw.get("max") is not None else raw.get("max_v", raw.get("maximum"))
        low, high = _num(raw_min), _num(raw_max)
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        low, high = _num(raw[0]), _num(raw[1])
    elif isinstance(raw, str) and "-" in raw:
        left, right = raw.replace("V", "").replace("v", "").split("-", 1)
        low, high = _num(left.strip()), _num(right.strip())
    else:
        low = _num(datasheet.get("voltage_min") or datasheet.get("voltage_min_v"))
        high = _num(datasheet.get("voltage_max") or datasheet.get("voltage_max_v"))
    if low is None or high is None or low > high:
        return None
    return low, high


def _component_voltage(component: dict[str, Any]) -> float | None:
    for key in ("voltage_v", "voltage", "supply_voltage_v", "vcc", "vcc_v", "vin", "vin_v"):
        value = _num(component.get(key))
        if value is not None:
            return value
    return None


def _part_name(component: dict[str, Any]) -> str:
    return str(
        component.get("part_type")
        or component.get("part")
        or component.get("value")
        or component.get("footprint")
        or component.get("type")
        or ""
    ).strip()


def _parts_database() -> dict[str, Any]:
    """Raw parts-catalog entries, keyed by id/name/BOM value/alias when readable."""
    path = Path(__file__).resolve().parents[1] / "parts" / "parts.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    db: dict[str, Any] = {}
    for entry in raw.get("parts", []) if isinstance(raw, dict) else []:
        if not isinstance(entry, dict):
            continue
        keys: list[Any] = [entry.get("id"), entry.get("name"), entry.get("bom_value")]
        aliases = entry.get("aliases")
        if isinstance(aliases, list):
            keys.extend(aliases)
        for key in keys:
            if isinstance(key, str) and key.strip():
                db[key.strip().lower()] = entry
    return db


def _definition_for(
    component: dict[str, Any], supplied: dict[str, Any], parts_db: dict[str, Any]
) -> dict[str, Any]:
    name = _part_name(component)
    part_type = str(component.get("part_type") or component.get("type") or "").strip()
    candidates = (name, part_type, str(component.get("value") or "").strip(), str(component.get("footprint") or "").strip())
    for source in (supplied, parts_db):
        for key in candidates:
            if key and isinstance(source.get(key), dict):
                return source[key]
            if key and isinstance(source.get(key.lower()), dict):
                return source[key.lower()]
    return {}


def _datasheet_issues(component: dict[str, Any], part_def: dict[str, Any]) -> list[str]:
    """Check actual datasheet contents and, when supplied, component match."""
    part_type = _part_name(component) or "?part"
    datasheet_raw = part_def.get("datasheet")
    if not datasheet_raw:
        return [f"No datasheet found for part type '{part_type}'"]
    if not isinstance(datasheet_raw, dict):
        return [
            f"Datasheet for part type '{part_type}' names a source but its contents "
            "(voltage range, pin count, package) are not available to verify"
        ]
    datasheet = datasheet_raw
    # Some parts DBs keep datasheet facts beside, not inside, `datasheet`.
    merged = {**part_def, **datasheet}
    issues: list[str] = []

    voltage_range = _voltage_range(merged)
    if voltage_range is None:
        issues.append(f"Datasheet for '{part_type}' has no valid voltage range")
    else:
        voltage = _component_voltage(component)
        if voltage is not None:
            low, high = voltage_range
            if not low <= voltage <= high:
                issues.append(
                    f"Component voltage {voltage:g} V is outside datasheet range "
                    f"{low:g}-{high:g} V for '{part_type}'"
                )

    pin_count_raw = merged.get("pin_count") or merged.get("num_pins") or merged.get("pins_count")
    pin_count = _num(pin_count_raw)
    if pin_count is None or pin_count < 1 or int(pin_count) != pin_count:
        issues.append(f"Datasheet for '{part_type}' has no valid pin count")
    else:
        component_pin_count = _num(component.get("pin_count"))
        if (
            component_pin_count is None
            and isinstance(component.get("pins"), list)
            and component["pins"]
        ):
            component_pin_count = float(len(component["pins"]))
        if component_pin_count is not None and int(component_pin_count) != int(pin_count):
            issues.append(
                f"Component pin count {int(component_pin_count)} does not match "
                f"datasheet pin count {int(pin_count)} for '{part_type}'"
            )

    package = str(
        merged.get("package")
        or merged.get("bom_package")
        or merged.get("package_type")
        or merged.get("footprint")
        or ""
    ).strip()
    if not package:
        issues.append(f"Datasheet for '{part_type}' has no package")
    else:
        explicit_package = str(component.get("package") or "").strip()
        footprint = str(component.get("footprint") or "").strip()
        component_package = explicit_package or footprint
        if component_package and not explicit_package:
            # The fallback PCB generator copies the part token into `footprint`
            # (e.g. value/part/footprint == "esp32"). That is a placement
            # placeholder, not a package claim, so it is not compared.
            part_tokens = {
                _norm(component.get(key))
                for key in ("part_type", "part", "value", "type")
                if _norm(component.get(key))
            }
            if _norm(footprint) in part_tokens:
                component_package = ""
        if component_package and _norm(component_package) != _norm(package):
            issues.append(
                f"Component package '{component_package}' does not match datasheet package '{package}'"
            )
    return issues


class VerificationEngine(BaseEngine):
    name = "verification"
    version = "1.0"
    capabilities = ("verify",)

    def execute(self, operation: str, parameters: dict[str, Any]) -> EngineResult:
        if operation == "verify":
            return self.execute_verify(parameters)
        raise RequestValidationError(f"Verification engine has no operation '{operation}'")

    # -------------------------------------------------------- verify ---

    def execute_verify(self, parameters: dict[str, Any]) -> EngineResult:
        """Verify a design by checking component datasheets and design rules.

        Returns:
            EngineResult with:
            - success: True if all critical components are verified
            - engine_result: dict with ``verified`` (bool), ``unverified``
              (list of parts without datasheets), and ``report`` (human-readable
              summary).
            - pending_artifacts: empty (verification is read-only).
        """
        components = parameters.get("components", [])
        if not isinstance(components, list) or len(components) == 0:
            raise RequestValidationError(
                "components must be a non-empty list; verification cannot pass an empty design",
                details={"components": components if isinstance(components, list) else type(components).__name__},
            )
        if any(not isinstance(component, dict) for component in components):
            raise RequestValidationError("every component must be an object")
        part_defs = parameters.get("part_definitions", {}) or {}
        if not isinstance(part_defs, dict):
            raise RequestValidationError("part_definitions must be an object")
        parts_db = _parts_database()

        unverified: list[dict[str, Any]] = []
        verified_count = 0

        # Build a ref->component map for quick lookup
        ref_to_comp: dict[str, dict[str, Any]] = {}
        for comp in components:
            ref = comp.get("ref", "")
            if ref:
                ref_to_comp[str(ref)] = comp

        for comp in components:
            part_type = _part_name(comp)
            part_def = _definition_for(comp, part_defs, parts_db)
            if isinstance(comp.get("datasheet"), dict):
                part_def = {**part_def, "datasheet": comp["datasheet"]}
            issues = _datasheet_issues(comp, part_def)
            if issues:
                unverified.append(
                    {
                        "ref": comp.get("ref", ""),
                        "value": comp.get("value", ""),
                        "part_type": part_type,
                        "reason": "; ".join(issues),
                    }
                )
            else:
                verified_count += 1

        all_verified = len(unverified) == 0
        status = "VERIFIED" if all_verified else "FAILED"

        checks: dict[str, Any] = {}
        if unverified:
            checks["unverified_count"] = len(unverified)
            checks["unverified_parts"] = [
                {"ref": u["ref"], "reason": u["reason"]} for u in unverified
            ]

        # Build the unverified list with value lookup
        unverified_list: list[dict[str, Any]] = []
        for u in unverified:
            ref = u["ref"]
            comp = ref_to_comp.get(ref, {})
            val = comp.get("value", "unknown")
            unverified_list.append(
                {
                    "ref": ref,
                    "value": val,
                    "part_type": u["part_type"],
                    "reason": u["reason"],
                }
            )

        result = {
            "verified": all_verified,
            "verified_count": verified_count,
            "total_components": len(components),
            "unverified": unverified_list,
            "report": self._generate_report(unverified, verified_count, len(components)),
        }

        return EngineResult(
            success=all_verified,
            engine=self.name,
            operation="verify",
            result=result,
            validation=ValidationResult(status=status, checks=checks),
            pending_artifacts=[],
        )

    # ------------------------------------------------------------ helper ---

    @staticmethod
    def _generate_report(
        unverified: list[dict[str, Any]],
        verified_count: int,
        total: int,
    ) -> str:
        """Generate a human-readable verification report."""
        lines = [
            "Design Verification Report",
            "========================================",
            f"Total components: {total}",
            f"Verified: {verified_count}",
            f"Unverified: {len(unverified)}",
            "",
        ]

        if unverified:
            lines.append("Unverified parts:")
            for u in unverified:
                lines.append(f"  - {u['ref']} ({u['value']}): {u['reason']}")
        else:
            lines.append("All components verified.")

        lines.append("========================================")
        return "\n".join(lines)