"""G23: Parts + fabs browser + priced BOM view."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PAGE = REPO / "frontend" / "app" / "parts-and-fabs" / "page.tsx"


def test_parts_and_fabs_browser_route_and_controls() -> None:
    source = PAGE.read_text(encoding="utf-8")
    for token in (
        "Searchable parts table",
        "partsQuery",
        "bom_value",
        "bom_package",
        "price_inr",
        "no price",
        "Priced BOM view",
        "bom-priced.csv",
        "X-Total-Price-Inr",
        "X-Unpriced-Count",
        "Total (INR)",
        "No-price lines",
        "Fabs search",
        "fabs/search",
        "city",
        "state",
        "lat",
        "lng",
        "distance_km",
        "layers",
        "min_trace_mm",
        "capabilities",
    ):
        assert token in source, token


def test_parts_page_does_not_invent_prices_or_capabilities() -> None:
    source = PAGE.read_text(encoding="utf-8")
    assert "part.price_inr == null ? 'no price'" in source
    assert "fab.layers ?? 'unknown'" in source
    assert "fab.min_trace_mm ?? 'unknown'" in source
    assert "price_inr ??" not in source
