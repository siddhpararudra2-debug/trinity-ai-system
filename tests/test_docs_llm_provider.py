"""Docs/config guard: documented default LLM provider and LLM_BASE_URL behavior match runtime."""

from __future__ import annotations

from pathlib import Path

import pytest

import src.llm.adapters as adapters
from src.core.model_config import load_model_config

ROOT = Path(__file__).resolve().parents[1]


def test_documented_default_llm_provider_matches_runtime_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in adapters.PROVIDER_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(adapters, "_adapter", None, raising=False)

    cfg_default = str(load_model_config()["default_provider"]).strip().lower()
    adapter = adapters.get_adapter()
    assert adapter.provider == cfg_default == "openai"

    for rel in ("README.md", "GO_LIVE.md", "LLM_INTEGRATION.md", "docs/ARCHITECTURE.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert cfg_default in text.lower(), f"{rel} missing default provider {cfg_default!r}"
        assert "LLM_BASE_URL" in text, f"{rel} missing LLM_BASE_URL documentation"
        assert "are not read" not in text.lower(), f"{rel} contains stale LLM_BASE_URL claim"
