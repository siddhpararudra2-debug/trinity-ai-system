"""G5: add_net/add_track persist real, validated design changes."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from src.core.errors import RequestValidationError
from src.engines.pcb import BOTTOM_LAYER, TOP_LAYER, PcbEngine


def _design() -> dict[str, Any]:
    return {
        "board": {"width_mm": 50.0, "height_mm": 40.0, "thickness_mm": 1.6, "layers": [TOP_LAYER, BOTTOM_LAYER]},
        "components": [
            {
                "ref": "U1",
                "value": "part",
                "footprint": "TEST",
                "layer": TOP_LAYER,
                "pins": [
                    {"number": "1", "name": "VCC", "electrical": "power_in", "pos_mm": {"x": 0.0, "y": 0.0}, "net": ""},
                    {"number": "2", "name": "GND", "electrical": "power_in", "pos_mm": {"x": 1.0, "y": 0.0}, "net": ""},
                ],
            }
        ],
        "nets": [],
        "tracks": [],
        "footprints": {},
        "placements": [],
        "rules": [{"name": "default", "min_clearance_mm": 0.2, "min_track_mm": 0.2}],
        "metadata": {},
    }


def test_add_net_returns_design_with_net_pin_assignment_and_rejects_duplicate_or_bad_pin() -> None:
    engine = PcbEngine()
    original = _design()
    added = engine.execute("add_net", {"design": deepcopy(original), "name": "VCC", "pins": ["U1.1"]})
    assert added.success
    result = added.result
    net = next(net for net in result["design"]["nets"] if net["name"] == "VCC")
    assert net["pins"] == ["U1.1"]
    pin = next(pin for pin in result["design"]["components"][0]["pins"] if pin["number"] == "1")
    assert pin["net"] == "VCC"

    with pytest.raises(RequestValidationError, match="duplicate net"):
        engine.execute("add_net", {"design": result["design"], "name": "VCC", "pins": ["U1.2"]})
    with pytest.raises(RequestValidationError, match="unknown pin"):
        engine.execute("add_net", {"design": original, "name": "GND", "pins": ["U1.99"]})
    with pytest.raises(RequestValidationError, match="unknown component"):
        engine.execute("add_net", {"design": original, "name": "GND", "pins": ["U99.1"]})


def test_add_track_persists_valid_track_and_rejects_invalid_layer_and_unknown_net() -> None:
    engine = PcbEngine()
    design = _design()
    design["nets"] = [{"id": 1, "name": "VCC", "pins": ["U1.1"]}]
    added = engine.execute(
        "add_track",
        {
            "design": deepcopy(design),
            "net": "VCC",
            "from": {"x": 1.0, "y": 1.0},
            "to": {"x": 5.0, "y": 1.0},
            "width_mm": 0.2,
            "layer": BOTTOM_LAYER,
        },
    )
    assert added.success, added.errors
    updated = added.result["design"]
    assert len(updated["tracks"]) == 1
    track = updated["tracks"][0]
    assert track["net"] == "VCC"
    assert track["layer"] == BOTTOM_LAYER
    assert track["from_mm"] == {"x": 1.0, "y": 1.0}
    assert track["to_mm"] == {"x": 5.0, "y": 1.0}

    base = {"design": design, "net": "VCC", "from": {"x": 1, "y": 1}, "to": {"x": 2, "y": 2}, "width_mm": 0.2}
    with pytest.raises(RequestValidationError, match="layer"):
        engine.execute("add_track", {**base, "layer": "In1.Cu"})
    with pytest.raises(RequestValidationError, match="unknown net"):
        engine.execute("add_track", {**base, "net": "GHOST", "layer": TOP_LAYER})


def test_add_track_still_accepts_existing_start_end_xy_shape() -> None:
    engine = PcbEngine()
    design = _design()
    design["nets"] = [{"id": 1, "name": "VCC", "pins": ["U1.1"]}]
    added = engine.execute(
        "add_track",
        {
            "design": design,
            "net_name": "VCC",
            "start": {"x_mm": 1.0, "y_mm": 1.0},
            "end": {"x_mm": 3.0, "y_mm": 1.0},
            "layer": TOP_LAYER,
        },
    )
    assert added.success
    assert added.result["design"]["tracks"][0]["from_mm"] == {"x": 1.0, "y": 1.0}
