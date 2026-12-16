"""Step 3: rule-based router returns plain {engine, params}."""

from __future__ import annotations

import pytest

from src.core.errors import RequestValidationError
from src.intelligence.router import parse_requirement, route_prompt


def test_route_prompt_returns_plain_engine_params_for_math() -> None:
    routed = route_prompt("Solve x**2 - 4 = 0")
    assert routed == {
        "engine": "math",
        "params": {
            "operation": "solve",
            "parameters": {"expression": "x**2 - 4 = 0"},
        },
    }
    assert set(routed.keys()) == {"engine", "params"}


def test_route_prompt_returns_plain_engine_params_for_cad() -> None:
    routed = route_prompt("Create a 50 mm quadcopter frame")
    assert routed["engine"] == "cad"
    assert routed["params"]["operation"] == "generate"
    assert routed["params"]["parameters"]["type"] == "quadcopter_frame"
    assert routed["params"]["parameters"]["parameters"]["overall_size"] == 50.0
    assert set(routed.keys()) == {"engine", "params"}


def test_route_prompt_keyword_routes_research() -> None:
    routed = route_prompt("Search the documents for thermal runaway")
    assert routed["engine"] == "research"
    assert routed["params"]["operation"] == "search"
    assert routed["params"]["parameters"]["query"] == "thermal runaway"


def test_route_prompt_explicit_engine_override_wins() -> None:
    routed = route_prompt("Solve x**2 - 4 = 0", engine="research")
    assert routed["engine"] == "research"
    assert routed["params"]["operation"] == "search"
    assert routed["params"]["parameters"]["query"] == "Solve x**2 - 4 = 0"


def test_route_prompt_explicit_engine_uses_matching_parsed_params() -> None:
    routed = route_prompt("Solve x**2 - 4 = 0", engine="math")
    assert routed == {
        "engine": "math",
        "params": {
            "operation": "solve",
            "parameters": {"expression": "x**2 - 4 = 0"},
        },
    }


def test_route_prompt_mode_inspect_default_and_explicit() -> None:
    assert route_prompt("Solve x**2 - 4 = 0")["engine"] == "math"
    assert route_prompt("Solve x**2 - 4 = 0", mode="inspect")["engine"] == "math"
    assert route_prompt("Solve x**2 - 4 = 0", mode="Inspect")["engine"] == "math"


def test_route_prompt_rejects_unknown_mode() -> None:
    with pytest.raises(RequestValidationError) as excinfo:
        route_prompt("Solve x**2 - 4 = 0", mode="build")
    assert "Unsupported mode" in excinfo.value.message


def test_route_prompt_rejects_unknown_engine_override() -> None:
    with pytest.raises(RequestValidationError) as excinfo:
        route_prompt("hello", engine="not_a_real_engine")
    assert "Unsupported engine" in excinfo.value.message


def test_route_prompt_preserves_parse_requirement_behavior() -> None:
    # parse_requirement remains the source of truth and is unchanged.
    parsed = parse_requirement("Create a 50 mm quadcopter frame")
    routed = route_prompt("Create a 50 mm quadcopter frame")
    assert parsed["domain"] == "cad"
    assert routed["engine"] == parsed["domain"]
    assert routed["params"]["operation"] == parsed["operation"]
