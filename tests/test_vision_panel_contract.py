"""G3: pure-Python Vision fallback advertises only implemented panel ops."""

from __future__ import annotations

from src.engines.vision.engine import VisionEngine


def test_vision_panel_ops_are_capability_gated_and_native_only_ops_are_labeled() -> None:
    capabilities = set(VisionEngine().capabilities)
    assert capabilities == {"image_inspect", "document_parse"}
    assert capabilities.isdisjoint(
        {
            "image_resize",
            "image_grayscale",
            "image_edges",
            "image_stats",
            "image_contours",
            "image_match_features",
        }
    )


def test_vision_panel_has_every_op_with_disabled_needs_native_state() -> None:
    # BridgedEngines renders these controls but disables anything absent from
    # GET /api/engines; unsupported options say "needs native engine".
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1]
        / "frontend"
        / "components"
        / "trinity"
        / "BridgedEngines.tsx"
    ).read_text(encoding="utf-8")
    for operation in (
        "image_inspect",
        "image_resize",
        "image_grayscale",
        "image_edges",
        "image_stats",
        "image_contours",
        "image_match_features",
    ):
        assert f'value="{operation}"' in source, operation
        assert f"hasCapability('{operation}')" in source, operation
    assert "needs native engine" in source
    assert "useEngineCapabilities('vision')" in source
