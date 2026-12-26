"""QA-011.2: fail when docs/API.md route index drifts from live OpenAPI."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _openapi_ops() -> set[tuple[str, str]]:
    from src.main import app

    ops = set()
    for path, methods in app.openapi()["paths"].items():
        if path.startswith("/api"):
            for method in methods:
                ops.add((method.upper(), path.removeprefix("/api")))
    return ops


def _documented_ops() -> set[tuple[str, str]]:
    text = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| (GET|POST|PUT|DELETE|PATCH) \| `([^`]+)` \|", text, re.MULTILINE)
    return {(m, p) for m, p in rows}


def test_api_docs_match_openapi() -> None:
    documented = _documented_ops()
    live = _openapi_ops()
    assert documented == live, (
        f"missing from docs: {sorted(live - documented)}; "
        f"documented but not live: {sorted(documented - live)}"
    )


def test_api_docs_headline_count_matches() -> None:
    text = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")
    match = re.search(r"Route index \((\d+) routes\)", text)
    assert match is not None
    assert int(match.group(1)) == len(_openapi_ops())
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"{len(_openapi_ops())} routes under `/api`" in readme
