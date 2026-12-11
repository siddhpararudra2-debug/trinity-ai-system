"""G25: no unverified quantum/collaboration claims; decision required first."""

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
    docs = [repo / "README.md", repo / "work.md", repo / "LLM_INTEGRATION.md", repo / "GO_LIVE.md", *list((repo / "docs").glob("*.md"))]
    claims = "\n".join(path.read_text(encoding="utf-8") for path in docs if path.exists())
    lowered = claims.lower()
    assert "quantum circuit simulator" not in lowered
    assert "shared project comments" not in lowered
    assert "quantum engine" not in lowered
    assert "collaboration engine" not in lowered


def test_quantum_plan_is_rejected_until_user_chooses_and_real_version_exists(monkeypatch) -> None:
    import src.engines.registry as registry_module

    monkeypatch.setattr(registry_module.registry, "_engines", {})
    with pytest.raises(PlanError, match="unknown engine 'quantum'"):
        validate_plan({"nodes": [{"id": "q", "engine": "quantum", "operation": "solve", "parameters": {}, "dependencies": []}]})

    # Unknown infrastructure errors are not silently converted to success.
    assert issubclass(PlanError, ValueError)
    assert issubclass(TrinityError, Exception)
