"""G15: fab location + manufacturing-capability matching."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from src.engines.parts.catalog import load_fabs, search_fabs
from src.main import app


def _fab(fid: str, city: str, *, layers: int, min_trace: float, lat=18.52, lng=73.85):
    return {
        "id": fid,
        "name": fid,
        "city": city,
        "state": "Maharashtra",
        "lat": lat,
        "lng": lng,
        "capabilities": ["pcb_fabrication"],
        "layers": layers,
        "min_trace_mm": min_trace,
    }


def test_every_committed_fab_has_city_state_coordinates_and_capability_keys() -> None:
    raw = json.loads(Path("src/engines/parts/fabs.json").read_text(encoding="utf-8"))["fabs"]
    assert len(raw) == 15
    for entry in raw:
        assert entry["city"].strip()
        assert entry["state"].strip()
        assert isinstance(entry["lat"], (int, float))
        assert isinstance(entry["lng"], (int, float))
        assert entry["capabilities"]
        assert "layers" in entry
        assert "min_trace_mm" in entry
    loaded = load_fabs()
    assert len(loaded) == 15


def test_city_distance_and_board_requirements_filter_fabs() -> None:
    fabs = [
        _fab("pune-2", "Pune", layers=2, min_trace=0.2),
        _fab("pune-6", "Pune", layers=6, min_trace=0.1),
        _fab("mumbai-6", "Mumbai", layers=6, min_trace=0.1, lat=19.076, lng=72.877),
    ]
    assert {f["id"] for f in search_fabs(city="pune", fabs=fabs)} == {"pune-2", "pune-6"}
    assert {f["id"] for f in search_fabs(city="Pune", state="Maharashtra", fabs=fabs)} == {"pune-2", "pune-6"}
    assert search_fabs(city="Pune", state="Karnataka", fabs=fabs) == []

    nearby = search_fabs(lat=18.52, lng=73.85, distance_km=5.0, fabs=fabs)
    assert {f["id"] for f in nearby} == {"pune-2", "pune-6"}
    assert all(f["distance_km"] <= 5.0 for f in nearby)
    assert nearby[0]["distance_km"] == 0.0

    six_layer = search_fabs(city="Pune", layers=6, fabs=fabs)
    assert [f["id"] for f in six_layer] == ["pune-6"]
    six_layer_required = search_fabs(city="Pune", required_layers=6, fabs=fabs)
    assert [f["id"] for f in six_layer_required] == ["pune-6"]
    # A six-layer board excludes 2-layer-only fabs.
    assert "pune-2" not in {f["id"] for f in six_layer}

    fine_trace = search_fabs(city="Pune", min_trace_mm=0.1, fabs=fabs)
    assert [f["id"] for f in fine_trace] == ["pune-6"]
    assert search_fabs(city="Pune", min_trace_mm=0.1, layers=6, fabs=fabs)[0]["id"] == "pune-6"


def test_api_fabs_search_city_and_layers_and_distance() -> None:
    with TestClient(app) as client:
        city = client.get("/api/fabs/search", params={"city": "Pune"})
        assert city.status_code == 200, city.text
        assert city.json()
        assert {fab["city"] for fab in city.json()} == {"Pune"}

        # Real committed `layers` is unknown until verified, so no 6-layer
        # fab can honestly match yet; API wiring + filtering are exercised.
        six = client.get("/api/fabs/search", params={"layers": 6})
        assert six.status_code == 200
        assert all(fab.get("layers", 0) >= 6 for fab in six.json())

        pune = next(fab for fab in city.json() if fab["city"] == "Pune")
        nearby = client.get(
            "/api/fabs/search",
            params={"lat": pune["lat"], "lng": pune["lng"], "distance_km": 0.01},
        )
        assert nearby.status_code == 200
        assert pune["id"] in {fab["id"] for fab in nearby.json()}
