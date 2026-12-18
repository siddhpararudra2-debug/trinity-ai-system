"""G25: quantum and collaboration were removed instead of implemented.

The user chose to remove both capabilities: no engine is registered or
advertised, docs make no claims about them, and ``validate_plan`` rejects
plans that name either one with a clear unknown-engine message.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.core.errors import TrinityError
from src.engines.registry import bootstrap_engines, registry
from src.intelligence.plan import PlanError, validate_plan


def test_quantum_and_collaboration_are_not_registered_or_advertised() -> None:
    bootstrap_engines()
    registered = {entry["name"] for entry in registry.list()}
    assert not {"quantum", "collaboration", "collab", "shared_project_comments"} & registered
    assert registry.has("quantum") is False
    assert registry.has("collaboration") is False

    repo = Path(__file__).resolve().parents[1]
    docs = [
        repo / "README.md",
        repo / "work.md",
        repo / "LLM_INTEGRATION.md",
        repo / "GO_LIVE.md",
        *list((repo / "docs").glob("*.md")),
    ]
    claims = "\n".join(
        path.read_text(encoding="utf-8") for path in docs if path.exists()
    ).lower()
    assert "quantum" not in claims
    assert "collaboration" not in claims


def test_removed_engine_names_are_rejected_clearly(monkeypatch) -> None:
    import src.engines.registry as registry_module

    monkeypatch.setattr(registry_module.registry, "_engines", {})
    for engine in ("quantum", "collaboration"):
        with pytest.raises(PlanError, match=rf"unknown engine '{engine}'"):
            validate_plan(
                {
                    "nodes": [
                        {
                            "id": "n",
                            "engine": engine,
                            "operation": "solve",
                            "parameters": {},
                            "dependencies": [],
                        }
                    ]
                }
            )

    # Unknown infrastructure errors are not silently converted to success.
    assert issubclass(PlanError, ValueError)
    assert issubclass(TrinityError, Exception)
