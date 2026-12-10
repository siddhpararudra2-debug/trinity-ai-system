"""G2: Python PCB output must match the shape BridgedEngines.tsx reads."""

from __future__ import annotations

from src.engines.pcb import PcbEngine


def test_generated_design_matches_panel_contract_without_native() -> None:
    engine = PcbEngine()
    generated = engine.execute(
        "generate",
        {"width_mm": 50.0, "height_mm": 40.0, "components": [{"part": "esp32"}]},
    )

    assert generated.success, generated.errors
    result = generated.result
    design = result["design"]
    assert isinstance(design, dict)
    assert isinstance(design["components"], list)
    assert result["component_count"] == len(design["components"])
    assert isinstance(design.get("nets"), list)
    component = design["components"][0]
    assert component["ref"]
    assert isinstance(component["pins"], list)
    assert component.get("part") or component.get("footprint")

    checked = engine.execute("validate", {"design": design})
    checked_result = checked.result
    assert checked_result["component_count"] == len(design["components"])
    assert isinstance(checked_result["rules"], list)
    assert isinstance(checked_result["passed"], bool)
    assert checked_result["passed"] == checked.success
    for rule in checked_result["rules"]:
        assert isinstance(rule["rule"], str)
        assert isinstance(rule["passed"], bool)
        assert isinstance(rule.get("severity", ""), str)
        assert isinstance(rule.get("message", ""), str)

    capabilities = engine.describe()["capabilities"]
    assert "generate" in capabilities
    assert "validate" in capabilities
    # Unsupported ops are not advertised; BridgedEngines hides anything absent.
    assert all(op in capabilities for op in ("generate", "validate"))
